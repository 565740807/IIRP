"""Page read-ahead: cache isolation, cold-read avoidance, prices and lease ownership."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier

import pytest
from fastapi import Response
from fastapi.testclient import TestClient
from iirp import page_snapshots as snapshots
from iirp import watchlist
from iirp.api import overview as overview_api
from iirp.api.app import app
from iirp.api.watchlist import WatchlistBoard
from iirp.db import session
from iirp.insider import overview as overview_module
from iirp.insider import views
from iirp.jobs import queue
from iirp.jobs.queue import claim
from iirp.models import ACTIVE, Job, MarketQuote, PageSnapshot, PriceCache, WatchlistItem, now
from sqlalchemy import func, select

from tests.insider.test_overview import seed
from tests.insider.test_overview_prices import bar, quote
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    snapshots._last_check = 0
    monkeypatch.setattr(snapshots.company, "_busy", lambda s: None)
    at = now()
    with session() as s, s.begin():
        event = seed(s, day=at.date() - timedelta(days=2), accepted=at - timedelta(days=1),
                     shares="1234567890123.123456789123", price="10.123456789123")
        views._refresh_groups(s, {(event.issuer_id, event.transaction_date)})
        quote(s, "TEST", "10")
        s.add(WatchlistItem(ticker="TEST", added_at=at - timedelta(days=10)))


def compute(kind="overview", query=None):
    query = snapshots.normalized(kind, query or {})
    with session() as s, s.begin():
        snapshots.register(s, kind, query, now())
    job = claim({snapshots.KIND})
    assert job is not None
    assert snapshots.run(job, lambda: False)
    with session() as s:
        return s.get(PageSnapshot, snapshots.key_for(kind, query))


def get(kind="overview", **query):
    path = "/api/v1/insider/overview" if kind == "overview" else "/api/v1/watchlist/board"
    with TestClient(app) as client:
        return client.get(path, params=query)


def expire(kind="overview", *, hard=False):
    with session() as s, s.begin():
        row = s.get(PageSnapshot, snapshots.key_for(kind, {}))
        row.stale_at = now()
        if hard:
            row.read_at = now() - timedelta(hours=24)


def test_current_snapshot_matches_the_same_read_and_normalizes_defaults():
    row = compute()
    with session() as s:
        expected = overview_module.overview(s, at=row.read_at)
    # Index marks are applied by the API projection; none of the synthetic companies is a member.
    for name in ("cluster_buys", "cluster_sales", "large_buys", "large_sales",
                 "executive_buys", "holding_increases", "companies"):
        for item in expected[name]["items"]:
            item["indexes"] = []
    assert row.data == overview_api.InsiderOverview.model_validate(expected).model_dump(mode="json")
    response = get(days=30, min_amount="0.00", company_sort="net_buy")
    assert response.status_code == 200 and response.headers[snapshots.company.HEADER] == "current"
    assert response.json() == row.data
    assert snapshots.normalized("overview", {"min_amount": "1.00"}) == {"min_amount": "1"}
    assert snapshots.normalized("overview", {"min_amount": "1000"}) == {"min_amount": "1000"}


@pytest.mark.parametrize("query", [
    {"days": 7}, {"days": 90}, {"company_sort": "net_sell", "min_amount": Decimal(50)},
    {"role": "executive", "exclude_plans": True, "cluster_days": 14, "cluster_people": 3},
])
def test_daily_chunks_keep_the_live_windows_filters_and_rankings(query):
    from iirp.market.classification import Memberships

    with session() as s, s.begin():
        for offset in (0, 6, 7, 29, 30, 89, 90):
            seed(s, issuer="0000000101", ticker="OTHER", day=now().date() - timedelta(days=offset),
                 accepted=now(), shares=str(offset + 1), code="P" if offset % 2 else "S",
                 plan=offset % 3 == 0, roles={"is_officer": "1", "officer_title": "CEO"},
                 owners=(f"{300 + offset:010}",))
    saved = compute(query=query)
    with session() as s:
        live = overview_module.overview(s, **query, at=saved.read_at)
        members = Memberships(s)
        for name in ("cluster_buys", "cluster_sales", "large_buys", "large_sales",
                     "executive_buys", "holding_increases", "companies"):
            members.mark(live[name]["items"])
    assert saved.data == overview_api.InsiderOverview.model_validate(live).model_dump(mode="json")


@pytest.mark.parametrize("cause", ["marked", "expired", "age", "midnight", "settings"])
def test_stale_read_does_not_compute_or_check_fact_inputs(monkeypatch, cause):
    row = compute()
    with session() as s, s.begin():
        saved = s.get(PageSnapshot, row.key)
        if cause == "marked":
            saved.stale_at = now()
        elif cause == "expired":
            saved.expires_at = now() - timedelta(seconds=1)
        elif cause == "age":
            saved.read_at = now() - snapshots.RECHECK
        elif cause == "midnight":
            saved.inputs = {**saved.inputs, "day": "2000-01-01"}
        else:
            saved.inputs = {**saved.inputs, "settings": {}}

    def forbidden(*args, **kwargs):
        raise AssertionError("a snapshot request touched the cold calculation")

    monkeypatch.setattr(snapshots, "inputs", forbidden)
    monkeypatch.setattr(overview_api, "overview", forbidden)
    monkeypatch.setattr(snapshots, "register", forbidden)
    response = get()
    assert response.status_code == 200 and response.json() == row.data
    assert response.headers[snapshots.company.HEADER] == "stale"


def test_missing_and_hard_expired_reads_use_live_data_and_arrange_refresh():
    first = get()
    assert first.status_code == 200 and snapshots.company.HEADER not in first.headers
    job = claim({snapshots.KIND})
    assert snapshots.run(job, lambda: False)
    expire(hard=True)
    second = get()
    assert second.status_code == 200 and snapshots.company.HEADER not in second.headers
    with session() as s:
        assert s.scalar(select(func.count()).select_from(Job).where(
            Job.kind == snapshots.KIND, Job.status.in_(ACTIVE))) == 1


def test_filters_never_share_a_snapshot():
    default = compute()
    filtered = compute(query={"min_amount": Decimal("999999999999999")})
    assert default.data["large_buys"]["total"] == 1
    assert filtered.data["large_buys"]["total"] == 0
    assert get(min_amount="999999999999999.00").json() == filtered.data
    assert get().json() == default.data


def test_precise_threshold_is_not_rounded_to_a_trade_amount():
    threshold = Decimal("10000000000000.000000000000001")
    with session() as s, s.begin():
        event = seed(s, issuer="0000000102", ticker="EDGE", shares="1000000000000", price="10",
                     day=now().date() - timedelta(days=1), accepted=now())
        excluded = event.id
    saved = compute(query={"min_amount": threshold})
    assert saved.query["min_amount"] == str(threshold)
    assert saved.data["large_buys"]["total"] == 1
    assert all(row["id"] != excluded for row in saved.data["large_buys"]["items"])
    assert get(min_amount=str(threshold)).json() == saved.data


def test_expired_daily_prices_mark_the_response_stale_without_a_cold_recomputation():
    with session() as s, s.begin():
        bar(s, "TEST", "10", day=now().date() - timedelta(days=2))
        expiry = s.scalar(select(PriceCache.expires_at))
    row = compute()
    assert row.expires_at == expiry
    response = Response()
    saved = snapshots.lookup("overview", {}, response, at=expiry + timedelta(seconds=1))
    assert saved == row.data and response.headers[snapshots.company.HEADER] == "stale"


def test_changed_inputs_queue_one_refresh_and_new_filings_appear_afterward():
    before = compute()
    with session() as s, s.begin():
        event = seed(s, day=now().date() - timedelta(days=1), accepted=now(), shares="200",
                     owners=("0000000201",))
        views._refresh_groups(s, {(event.issuer_id, event.transaction_date)})
        snapshots.schedule(s)
    assert get().headers[snapshots.company.HEADER] == "stale"
    job = claim({snapshots.KIND})
    # Scheduling primes the board too; finish it before the changed overview.
    if job.target["key"] != before.key:
        assert snapshots.run(job, lambda: False)
        snapshots._last_check = 0
        with session() as s, s.begin():
            snapshots.schedule(s)
        job = claim({snapshots.KIND})
    assert snapshots.run(job, lambda: False)
    after = get()
    assert after.headers[snapshots.company.HEADER] == "current"
    assert after.json()["large_buys"]["total"] == 2


def test_concurrent_registration_has_one_placeholder_and_one_job():
    ready = Barrier(4)

    def request():
        ready.wait()
        return snapshots.lookup("overview", {}, Response())

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(lambda _: request(), range(4))) == [None] * 4
    with session() as s:
        assert s.scalar(select(func.count()).select_from(PageSnapshot)) == 1
        jobs = select(func.count()).select_from(Job).where(Job.kind == snapshots.KIND)
        assert s.scalar(jobs) == 1


def test_lost_lease_cannot_replace_the_last_good_read(monkeypatch):
    before = compute()
    expire()
    with session() as s, s.begin():
        snapshots.register(s, "overview", {}, now())
    job = claim({snapshots.KIND})
    original = snapshots.inputs
    reads = 0

    def lose_lease(*args):
        nonlocal reads
        reads += 1
        data = original(*args)
        # The post-read input check is the last operation before the publishing fence.
        if reads == 2:
            with session() as s, s.begin():
                s.get(Job, job.id).lease_token = "replacement"
        return data

    monkeypatch.setattr(snapshots, "inputs", lose_lease)
    assert not snapshots.run(job, lambda: False)
    with session() as s:
        assert s.get(PageSnapshot, before.key).read_at == before.read_at


def test_failed_refresh_preserves_data_and_backs_off(monkeypatch):
    from sqlalchemy.exc import OperationalError

    before = compute()
    expire()
    with session() as s, s.begin():
        snapshots.register(s, "overview", {}, now())
    job = claim({snapshots.KIND})

    def fail(*args):
        raise OperationalError("synthetic cold read", {}, RuntimeError("timeout"))

    monkeypatch.setattr(snapshots, "_compute", fail)
    assert snapshots.run(job, lambda: False)
    assert get().json() == before.data
    with session() as s, s.begin():
        snapshots.register(s, "overview", {}, now())
        assert s.scalar(select(Job.status).where(Job.id == job.id)) == "FAILED"
        assert not s.scalar(select(Job.id).where(Job.kind == snapshots.KIND,
                                                 Job.status.in_(ACTIVE)))


def test_a_change_during_computation_is_saved_stale(monkeypatch):
    original = snapshots._compute

    def change(*args):
        data = original(*args)
        with session() as s, s.begin():
            saved = s.get(MarketQuote, "TEST")
            saved.fetched_at = now()
        return data

    monkeypatch.setattr(snapshots, "_compute", change)
    row = compute()
    assert row.stale_at is not None and get().headers[snapshots.company.HEADER] == "stale"


def test_only_quotes_of_its_own_codes_refresh_the_overview():
    """An hour of the minute schedule on a trading day while a code the overview does not
    show is quoted every minute: the overview is read again only at its five-minute
    recheck and once when its own code's quote changes (12 reads, not 60)."""
    row = compute()
    assert row.inputs["quote_symbols"] == ["TEST"] and row.stale_at is None
    start = datetime(2026, 10, 14, 16, tzinfo=timezone.utc)
    with session() as s, s.begin():
        quote(s, "OTHER", "5")
        s.flush()
        row = s.get(PageSnapshot, row.key)

        def saved(at):
            # As a refresh at ``at`` saves the snapshot.
            row.inputs = snapshots._signature(s, snapshots.inputs(s, at), row)
            row.read_at, row.expires_at, row.stale_at = at, at + timedelta(hours=24), None

        saved(start)
        refreshed = []
        for minute in range(1, 61):
            at = start + timedelta(minutes=minute)
            s.get(MarketQuote, "OTHER").fetched_at = at
            if minute == 32:
                s.get(MarketQuote, "TEST").fetched_at = at
            s.flush()
            snapshots._schedule(s, at, snapshots.inputs(s, at))
            if row.stale_at is not None:
                refreshed.append(minute)
                saved(at)
    assert refreshed == [5, 10, 15, 20, 25, 30, 32, 37, 42, 47, 52, 57]


def test_cache_budget_protects_both_default_pages():
    with session() as s, s.begin():
        for kind in ("board", "overview"):
            snapshots.register(s, kind, {}, now())
        for days in range(1, snapshots.MAX_SNAPSHOTS + 5):
            snapshots.register(s, "overview", {"min_amount": str(days)}, now())
        assert s.scalar(select(func.count()).select_from(PageSnapshot)) == snapshots.MAX_SNAPSHOTS
        for kind in ("board", "overview"):
            assert s.get(PageSnapshot, snapshots.key_for(kind, {})) is not None


def test_board_snapshot_keeps_precision_but_overlays_changed_quotes_and_seen(monkeypatch):
    row = compute("board")
    assert row.data["trades"][0]["trade_shares"] == "1234567890123.123456789123"
    assert not {"quote", "price", "marks", "extended"} & row.data.keys()
    with session() as s:
        live = WatchlistBoard.model_validate(watchlist.board(s, now())).model_dump(mode="json")
    current = get("board")
    assert current.json()["items"] == live["items"]
    # Reading saved candidates must not repeat the cold window query.
    from iirp.insider import activity

    monkeypatch.setattr(activity, "new_trade_rows", lambda *args: pytest.fail("cold fact query"))
    with session() as s, s.begin():
        saved = s.get(MarketQuote, "TEST")
        saved.data = {**saved.data, "value": "1000", "regular_value": "1000"}
        saved.fetched_at += timedelta(seconds=1)
        snapshots.schedule(s)
    changed = get("board")
    assert changed.status_code == 200
    assert changed.headers[snapshots.company.HEADER] == "current"
    # A new quote makes the reported price a mismatch, so its amount is no longer counted.
    assert changed.json()["items"][0]["marks"] != current.json()["items"][0]["marks"]
    with session() as s, s.begin():
        watchlist.seen(s, "TEST", now())
    assert all(mark["kind"] != "insider" for mark in get("board").json()["items"][0]["marks"])


def test_stale_board_still_uses_current_list_order_and_removes_deleted_codes():
    compute("board")
    expire("board")
    with session() as s, s.begin():
        watchlist.add(s, "NEW")
        watchlist.reorder(s, ["NEW", "TEST"])
    assert [item["ticker"] for item in get("board").json()["items"]] == ["NEW", "TEST"]
    with session() as s, s.begin():
        watchlist.remove(s, "TEST")
    response = get("board")
    assert response.headers[snapshots.company.HEADER] == "stale"
    assert [item["ticker"] for item in response.json()["items"]] == ["NEW"]


def test_older_parameter_read_precedes_continuously_stale_defaults():
    at = now()
    query = {"days": 7}
    oldest = snapshots.key_for("overview", query)
    with session() as s, s.begin():
        current = snapshots.inputs(s, at)
        for kind in ("board", "overview"):
            signature = snapshots._signature(s, current, PageSnapshot(kind=kind, inputs={}))
            s.add(PageSnapshot(key=snapshots.key_for(kind, {}), kind=kind, query={},
                               inputs=signature, data={},
                               read_at=at - timedelta(seconds=1), expires_at=at + timedelta(hours=1),
                               stale_at=at))
        s.add(PageSnapshot(key=oldest, kind="overview", query=query, inputs={}, data=None,
                           read_at=at - timedelta(minutes=1), expires_at=at, stale_at=at))
        s.flush()
        snapshots._schedule(s, at, current)
    assert claim({snapshots.KIND}).target["key"] == oldest


def assert_live_read_keeps_wait(job):
    response = get()
    assert response.status_code == 200 and snapshots.company.HEADER not in response.headers
    with session() as s:
        assert s.get(Job, job.id).available_at == job.available_at
    assert claim({snapshots.KIND}) is None


def test_timeout_keeps_the_last_page_and_allows_the_board_to_run(monkeypatch):
    from sqlalchemy import text

    before = compute()
    expire()
    with session() as s, s.begin():
        snapshots.register(s, "overview", {}, now())
    job = claim({snapshots.KIND})
    original = snapshots._compute

    def slow(s, kind, *args):
        if kind == "overview":
            s.execute(text("SET LOCAL statement_timeout = '1ms'"))
            s.execute(text("SELECT pg_sleep(0.2)"))
        return original(s, kind, *args)

    monkeypatch.setattr(snapshots, "_compute", slow)
    snapshots.run(job, lambda: False)
    assert get().json() == before.data
    for _ in range(2):
        snapshots._last_check = 0
        with session() as s, s.begin():
            snapshots.schedule(s)
    with session() as s:
        waiting = s.get(Job, job.id)
        assert waiting.status == "RETRY_WAIT" and waiting.available_at > now()
        assert s.scalar(select(func.count(Job.id)).where(Job.kind == snapshots.KIND)) == 3
    board = claim({snapshots.KIND})
    assert board.target["key"] == snapshots.key_for("board", {})
    assert snapshots.run(board, lambda: False)
    expire(hard=True)
    assert_live_read_keeps_wait(waiting)
    queue.control(job.id, "retry")
    retry = claim({snapshots.KIND})
    assert retry.id == job.id and retry.checkpoint[queue.DB_RETRY]["count"] == 1
    monkeypatch.setattr(snapshots, "_compute", original)
    assert snapshots.run(retry, lambda: False)
    with session() as s:
        assert s.get(PageSnapshot, before.key).read_at > before.read_at
        assert s.get(Job, job.id).status == "SUCCEEDED"


@pytest.mark.parametrize("module", [snapshots, snapshots.company])
def test_four_timeouts_during_preparation_fail_the_same_snapshot(monkeypatch, module):
    from iirp.jobs import transient
    from sqlalchemy import text

    def slow(s):
        s.execute(text("SET LOCAL statement_timeout = '1ms'"))
        s.execute(text("SELECT pg_sleep(0.2)"))

    with session() as s, s.begin():
        if module is snapshots:
            snapshots.register(s, "overview", {}, now())
        else:
            module.request("0000000100", "TEST", s)
    monkeypatch.setattr(snapshots.company, "_busy", slow)
    first = claim({module.KIND})
    for number, seconds in enumerate(transient.WAITS, 1):
        job = first if number == 1 else claim({module.KIND})
        assert job.id == first.id
        module.run(job, lambda: False)
        with session() as s:
            saved = s.get(Job, first.id)
            assert saved.status == "RETRY_WAIT"
            assert saved.checkpoint[queue.DB_RETRY]["count"] == number
            delay = (saved.available_at - saved.updated_at).total_seconds()
            assert seconds <= delay <= seconds * 1.2 + 1
        if module is snapshots:
            assert_live_read_keeps_wait(saved)
        else:
            module.request("0000000100", "TEST")
            assert claim({module.KIND}) is None
        queue.control(first.id, "retry")
    last = claim({module.KIND})
    assert last.id == first.id
    module.run(last, lambda: False)
    with session() as s:
        saved = s.get(Job, first.id)
        assert saved.status == "FAILED" and "job.interrupted" in saved.error


def disk(monkeypatch, tmp_path, full):
    """The database server's IO pressure as the read sees it: its tasks stalled ``full`` %."""
    monkeypatch.setattr("iirp.jobs.idle.io_pressure", lambda s: full)


def sec_work_runs(monkeypatch, tmp_path):
    """SEC work always running and a quiet disk; the default overview's job, first claim."""
    disk(monkeypatch, tmp_path, 1)
    monkeypatch.setattr(snapshots.company, "_busy",
                        lambda s: ("sec_busy", snapshots.company.SEC_WAIT))
    with session() as s, s.begin():
        snapshots.register(s, "overview", {}, now())
    return claim({snapshots.KIND})


def claim_again(job_id, waited=None):
    """Claim the job once due; ``waited``: seconds its last SEC wait has lasted by then."""
    key = snapshots.company.SEC_KEY
    with session() as s, s.begin():
        job = s.get(Job, job_id)
        job.available_at = now()
        if waited is not None:
            job.checkpoint = {**job.checkpoint, key: {**job.checkpoint[key], "since": (
                now() - timedelta(seconds=waited)).isoformat()}}
    job = claim({snapshots.KIND})
    assert job.id == job_id
    return job


def saved_job(job_id):
    with session() as s:
        return s.get(Job, job_id)


def test_a_read_gives_way_to_sec_work_twice_then_reads(monkeypatch, tmp_path):
    key = snapshots.company.SEC_KEY
    job = sec_work_runs(monkeypatch, tmp_path)
    assert snapshots.run(job, lambda: False)
    first = saved_job(job.id)
    assert (first.status, first.checkpoint["reason"], first.attempts) == ("QUEUED", "sec_busy", 1)
    assert first.checkpoint[key]["times"] == 1
    assert first.available_at > now() + timedelta(seconds=snapshots.company.SEC_WAIT - 10)
    assert snapshots.run(claim_again(job.id, waited=60), lambda: False)
    second = saved_job(job.id)
    assert (second.status, second.checkpoint["reason"], second.attempts) == (
        "QUEUED", "sec_busy", 2)
    assert second.checkpoint[key]["times"] == 2 and second.checkpoint[key]["seconds"] >= 60
    assert snapshots.run(claim_again(job.id, waited=1), lambda: False)
    done = saved_job(job.id)
    assert (done.status, done.attempts) == ("SUCCEEDED", 3)
    assert done.result[key]["times"] == 2 and done.result["kind"] == "overview"
    with session() as s:
        row = s.get(PageSnapshot, snapshots.key_for("overview", {}))
        assert row.data is not None and row.stale_at is None


def test_a_read_that_waited_over_the_limit_for_sec_work_reads(monkeypatch, tmp_path):
    key = snapshots.company.SEC_KEY
    job = sec_work_runs(monkeypatch, tmp_path)
    assert snapshots.run(job, lambda: False)
    limit = snapshots.company.SEC_SECONDS
    assert snapshots.run(claim_again(job.id, waited=limit + 5), lambda: False)
    done = saved_job(job.id)
    assert (done.status, done.attempts) == ("SUCCEEDED", 2)
    assert done.result[key]["times"] == 1 and done.result[key]["seconds"] > limit


def test_a_busy_disk_still_makes_a_read_wait_after_the_sec_limit(monkeypatch, tmp_path):
    key = snapshots.company.SEC_KEY
    job = sec_work_runs(monkeypatch, tmp_path)
    assert snapshots.run(job, lambda: False)
    assert snapshots.run(claim_again(job.id, waited=60), lambda: False)
    disk(monkeypatch, tmp_path, snapshots.company.PRESSURE_FULL_AVG10 + 2)
    for attempt in (3, 4, 5):
        assert snapshots.run(claim_again(job.id), lambda: False)
        waiting = saved_job(job.id)
        assert (waiting.status, waiting.checkpoint["reason"], waiting.attempts) == (
            "QUEUED", "io_pressure", attempt)
        assert waiting.available_at > now() + timedelta(
            seconds=snapshots.company.PRESSURE_WAIT - 10)
        assert waiting.checkpoint[key]["times"] == 2
    disk(monkeypatch, tmp_path, 1)
    assert snapshots.run(claim_again(job.id), lambda: False)
    done = saved_job(job.id)
    assert (done.status, done.attempts) == ("SUCCEEDED", 6)
    assert done.result[key]["times"] == 2


def test_a_read_without_sec_waits_records_none(monkeypatch, tmp_path):
    disk(monkeypatch, tmp_path, 1)
    row = compute()
    with session() as s:
        job = s.scalar(select(Job).where(Job.kind == snapshots.KIND))
    assert row.data is not None and job.attempts == 1
    assert snapshots.company.SEC_KEY not in job.result
