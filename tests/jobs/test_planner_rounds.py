"""Batch planning in short per-scope transactions (isolated DB, no provider requests)."""
import ast
import json
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from iirp.analysis import calendar
from iirp.analysis.shared_compute import work_key
from iirp.db import session
from iirp.events import collection
from iirp.jobs import batches, planner
from iirp.jobs.batches import _create
from iirp.jobs.queue import claim, ensure_defaults, fenced
from iirp.jobs.signals import signal_batch
from iirp.market import long_prices
from iirp.market.yahoo import digest
from iirp.models import (
    Batch,
    BatchJob,
    BatchPlanSignal,
    EarningsSource,
    Issuer,
    Job,
    LongPriceSeries,
    RequestScope,
    Security,
)
from sqlalchemy import func, select, text

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401
from tests.jobs.test_lifecycle import collection as collection_input
from tests.truncate import truncate_all

LAST = date(2026, 10, 9)
STAMP = datetime(2026, 10, 10, 22, tzinfo=timezone.utc)
# More series than the 32 market queue places, so capacity decides who waits.
LONG_SYMBOLS = [f"L{index:02}" for index in range(36)]
EARNINGS_SYMBOLS = ["EA", "EB", "EC"]


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(long_prices, "now", lambda: STAMP)
    monkeypatch.setattr(long_prices, "last_completed_session", lambda **_: LAST)
    monkeypatch.setattr(collection, "now", lambda: STAMP)
    completed = calendar.last_completed_session
    monkeypatch.setattr(calendar, "last_completed_session",
                        lambda as_of=None, calendar="XNYS": completed(as_of or STAMP, calendar))


def security(s, symbol, status="VERIFIED", issuer=None):
    row = Security(symbol=symbol, name=symbol, instrument="EQUITY", currency="USD", exchange="NYQ",
                   calendar="XNYS", status=status, issuer_id=issuer, metadata_json={"sector": None})
    s.add(row)
    s.flush()
    return row


def filing(index):
    accession = f"0000000001-24-{index:06}"
    day = str(date(2024, 5, 2) + timedelta(days=index * 10))
    folder = accession.replace("-", "")
    return {"accessionNumber": accession, "form": "8-K", "items": "2.02,9.01", "filingDate": day,
            "acceptanceDateTime": f"{day}T20:05:00.000Z",
            "url": f"https://www.sec.gov/Archives/edgar/data/1/{folder}/{accession}.txt"}


def seed(long=True):
    """A long-term daily batch and an earnings batch, as the 17:30 round and a backfill make."""
    with session() as s, s.begin():
        long_batch = seed_long(s) if long else None
        earnings = seed_earnings(s)
        # Scopes are planned in id order; fixed ids make that the symbol order.
        scopes = s.scalars(select(RequestScope).order_by(RequestScope.symbol))
        for position, scope in enumerate(scopes):
            scope.id = f"00000000-0000-4000-8000-{position:012}"
        return (long_batch, earnings) if long else (earnings,)


def seed_long(s):
    """36 series: one stopped, one awaiting identity, one unverified, one with a queued fetch."""
    rows = {}
    for index, symbol in enumerate(LONG_SYMBOLS):
        status = "PENDING" if index == 1 else "NEEDS_REVIEW" if index == 2 else "VERIFIED"
        row = security(s, symbol, status)
        rows[symbol] = LongPriceSeries(symbol=symbol, security_id=row.id, active=index != 0,
                                       retain_from=date(2016, 1, 1), needs_full=True)
        s.add(rows[symbol])
    s.flush()
    # A fetch already queued for one series is joined, not repeated.
    queued = long_prices.series_target(rows["L03"], True, "earlier")
    s.add(Job(kind="market_long_history", title="queued", target=queued, priority=60,
              progress_total=1, idempotency_key=work_key("market_long_history", queued)))
    long_batch, _ = _create(s, {"kind": "market_history", "request_id": "long:round",
        "purpose": "long", "tickers": LONG_SYMBOLS, "start_date": "2016-01-01",
        "end_date": str(LAST), "long_prices": True}, trigger="automatic", policy_key="market")
    return long_batch.id


def seed_earnings(s):
    """Saved originals to check (EA), no SEC identity (EB) and a stale submissions page (EC)."""
    s.add(Issuer(id="0000000001", name="Synthetic issuer"))
    security(s, "EA", issuer="0000000001")
    security(s, "EB")
    security(s, "EC", issuer="0000000001")
    fresh = STAMP - timedelta(minutes=1)
    main = "https://data.sec.gov/submissions/CIK0000000001.json"
    s.add(EarningsSource(symbol="EA", provider="sec_page", key=main, fetched_at=fresh,
                         data={"rows": [filing(i) for i in range(3)], "files": []}))
    s.add(EarningsSource(symbol="EA", provider="yahoo", key="snapshot", fetched_at=fresh,
                         data={"start": "2023-01-01", "records": []}))
    s.add(EarningsSource(symbol="EC", provider="sec_page", key=main,
                         fetched_at=STAMP - timedelta(days=2), data={"rows": [], "files": []}))
    earnings, _ = _create(s, {"kind": "earnings_dates", "tickers": EARNINGS_SYMBOLS,
        "historical_years": 3, "start_date": "2023-01-01", "end_date": str(LAST),
        "request_id": "earnings:round", "fetch_round": 7}, trigger="automatic")
    return earnings.id


def snapshot(batch_ids):
    """Each batch's jobs in planning order, links, scopes and status, without generated ids.

    Rounds of different batches interleave, so jobs are numbered within their batch.
    """
    with session() as s:
        names = {}
        for row in s.scalars(select(Security)):
            names[row.id] = f"security:{row.symbol}"
        for row in s.scalars(select(LongPriceSeries)):
            names[row.id] = f"series:{row.symbol}"

        def plain(value):
            text = json.dumps(value, sort_keys=True, default=str)
            return re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                          lambda match: names.get(match.group(0), "id"), text)

        state = {}
        for batch_id in batch_ids:
            batch = s.get(Batch, batch_id)
            scopes = s.scalars(select(RequestScope).where(RequestScope.batch_id == batch_id)
                               .order_by(RequestScope.symbol)).all()
            linked = (select(BatchJob.job_id)
                      .join(RequestScope, RequestScope.id == BatchJob.scope_id)
                      .where(RequestScope.batch_id == batch_id))
            jobs = s.scalars(select(Job).where(Job.id.in_(linked))
                             .order_by(Job.created_at, Job.id)).all()
            names.update({job.id: f"job:{position}" for position, job in enumerate(jobs)})
            # Work keys digest generated ids; the first job holding each key names it.
            keys = {}
            for position, job in enumerate(jobs):
                keys.setdefault(job.idempotency_key, f"key:{position}")
            state[batch.kind] = {
                "status": [batch.status, batch.planning_failures, batch.planning_error,
                           s.get(BatchPlanSignal, batch_id) is not None],
                "jobs": [plain([job.kind, job.target, job.priority, job.status, job.attempts,
                                job.control_version, job.lease_token, job.requested_action,
                                keys[job.idempotency_key], job.title]) for job in jobs],
                "scopes": [plain([scope.symbol, scope.status, scope.wait_reason, scope.checkpoint,
                                  sorted([names[link.job_id], link.active] for link in s.scalars(
                                      select(BatchJob).where(BatchJob.scope_id == scope.id)))])
                           for scope in scopes],
            }
        return state


def planned_in_rounds(ids):
    """Plan until every pass has finished and acknowledged its notification."""
    for _ in range(100):
        planner.plan_tick()
        with session() as s:
            if not any(identifier in planner.SWEEPS or s.get(BatchPlanSignal, identifier)
                       for identifier in ids):
                return
    raise AssertionError("planning did not finish")


def test_planning_one_scope_per_round_writes_what_one_round_writes(monkeypatch):
    ids = seed()
    planner.plan_tick()
    whole = snapshot(ids)
    # The queued fetch, joined, and 31 new jobs fill the 32 market places; two series wait.
    assert [len(whole[kind]["jobs"]) for kind in ("market_history", "earnings_dates")] == [32, 5]
    assert sum('"QUEUED"' in scope for scope in whole["market_history"]["scopes"]) == 2
    truncate_all()
    ensure_defaults()
    monkeypatch.setattr(planner, "ROUND_SECONDS", 0.0)  # Each round plans a single scope.
    ids = seed()
    planner.plan_tick()
    with session() as s:  # The first round's scope is committed; the batch waits for the rest.
        # The queued fetch and the first earnings scope's group of originals.
        assert s.scalar(select(func.count()).select_from(Job)) == 2
        assert all(s.get(Batch, identifier).last_planned_at for identifier in ids)
        assert all(s.get(BatchPlanSignal, identifier) for identifier in ids)
    planned_in_rounds(ids)
    assert snapshot(ids) == whole
    planner.plan_tick()  # Planning again joins the same work.
    assert snapshot(ids) == whole


def test_a_completion_does_not_wait_for_planning_of_other_scopes(monkeypatch):
    batch_id = batches.create_collection(collection_input(tickers=["AAA", "BBB"]))["batch_id"]
    planner.plan_tick()
    job = claim({"market_identity"})
    with session() as s:
        owner = s.scalar(select(BatchJob.scope_id).where(BatchJob.job_id == job.id))
    entered, release = threading.Event(), threading.Event()
    original = planner._plan_market

    def slow(s, scope, batch, capacity):
        if scope.id != owner:
            entered.set()
            release.wait(10)
        return original(s, scope, batch, capacity)

    monkeypatch.setattr(planner, "_plan_market", slow)
    with session() as s, s.begin():  # A new notification makes the batch due now.
        signal_batch(s, batch_id)
    planning = threading.Thread(target=planner.plan_tick)
    planning.start()
    try:
        assert entered.wait(10)
        with session() as s, s.begin():  # The round holds the capacity reservation.
            assert not s.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"),
                                {"key": int(digest(["planner_capacity"])[:15], 16)})
        started = time.monotonic()
        # The completion locks its own scope under the 500 ms lock timeout.
        assert fenced(job, status="SUCCEEDED", business_write=lambda s, current: None)
        assert time.monotonic() - started < 0.5
    finally:
        release.set()
        planning.join(10)
    with session() as s:
        assert s.get(Job, job.id).status == "SUCCEEDED" and s.get(Job, job.id).lease_token is None


def test_a_held_advisory_lock_leaves_its_scope_to_the_next_round():
    (earnings,) = seed(long=False)
    with session() as holder, holder.begin():
        batches.advisory(holder, ["earnings", "EA"])
        planner.plan_tick()
        with session() as s:
            batch = s.get(Batch, earnings)
            assert batch.planning_failures == 0 and batch.planning_error is None
            assert s.get(BatchPlanSignal, earnings)  # Kept: the pass skipped a scope.
            kinds = {job.kind for job in s.scalars(select(Job))}
            assert "sec_earnings_document" not in kinds and "sec_identity" in kinds
    planner.plan_tick()
    with session() as s:
        assert s.scalar(select(Job).where(Job.kind == "sec_earnings_document"))
        assert s.get(BatchPlanSignal, earnings) is None


def test_a_batch_paused_mid_pass_plans_every_scope_once_resumed(monkeypatch):
    monkeypatch.setattr(planner, "ROUND_SECONDS", 0.0)
    long_batch, _ = seed()
    planner.plan_tick()
    assert planner.SWEEPS[long_batch].after
    batches.control_batch(long_batch, "pause")
    planner.plan_tick()
    with session() as s:
        assert s.get(Batch, long_batch).status == "PAUSED"
        assert {scope.status for scope in s.scalars(select(RequestScope).where(
            RequestScope.batch_id == long_batch))} <= {"PAUSED", "READY", "PARTIAL"}
    batches.control_batch(long_batch, "resume")
    planned_in_rounds([long_batch])
    with session() as s:
        statuses = [scope.status for scope in s.scalars(select(RequestScope).where(
            RequestScope.batch_id == long_batch))]
        assert statuses.count("RUNNING") == 32 and s.get(Batch, long_batch).status == "RUNNING"


def test_a_pause_settles_once_the_running_job_has_acknowledged_it():
    batch_id = batches.create_collection(collection_input(tickers=["AAA"]))["batch_id"]
    planner.plan_tick()
    job = claim({"market_identity"})
    batches.control_batch(batch_id, "pause")
    planner.plan_tick()
    with session() as s:
        assert s.get(Batch, batch_id).status == "PAUSE_REQUESTED"
    assert not fenced(job)  # The worker acknowledges the pause and stops.
    planner.plan_tick()
    with session() as s:
        assert s.get(Batch, batch_id).status == "PAUSED"


# Statements that lock every scope of a batch at once, by module and function. A job
# completion waits behind such a lock for its own scope with a 500 ms lock timeout, so
# planning, analysis reuse and failure marks lock one scope, or a few, per transaction.
# The market quote reconciliation settles the configured quote strip, a few scopes.
WHOLE_BATCH_LOCKS = {"jobs/auto_update.py:_reconcile_market"}


def test_only_listed_statements_lock_every_scope_of_a_batch():
    root = Path(__file__).parents[2] / "backend" / "iirp"
    found = set()

    def visit(node, path, source, function):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Call) and getattr(child.func, "attr", None) == "with_for_update":
                statement = ast.get_source_segment(source, child.func.value)
                if "select(RequestScope)" in statement and "RequestScope.batch_id ==" in statement:
                    found.add(f"{path.relative_to(root)}:{function}")
            inner = isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            visit(child, path, source, child.name if inner else function)

    for path in sorted(root.rglob("*.py")):
        source = path.read_text()
        visit(ast.parse(source), path, source, None)
    assert found == WHOLE_BATCH_LOCKS
