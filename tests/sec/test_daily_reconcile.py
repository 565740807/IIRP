"""Missing SEC business dates use the ordinary fenced, bounded collection chain."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from freezegun import freeze_time
from iirp.analysis.calendar import ET
from iirp.db import session
from iirp.jobs import batches
from iirp.jobs.handlers import execute_business
from iirp.jobs.queue import claim
from iirp.jobs.schedule import _sec_schedule
from iirp.models import (
    Batch,
    CollectionStrategy,
    CoverageSegment,
    Filing,
    Job,
    Preferences,
    RequestScope,
)
from iirp.sec.fetch import run_sec_operation
from iirp.sec.planning import plan_sec_scope
from iirp.sec.reconcile import missing_days
from sqlalchemy import func, select

from tests.clock import set_clock
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

CLOCK = datetime(2026, 10, 21, 12, tzinfo=ET)
ACCESSION = "0001493152-26-041638"


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    with freeze_time(CLOCK):
        set_clock(monkeypatch, lambda: CLOCK)
        monkeypatch.setattr("iirp.jobs.schedule.now", lambda: CLOCK)
        monkeypatch.setattr("iirp.jobs.queue.now", lambda: CLOCK)
        monkeypatch.setattr("iirp.jobs.handlers.now", lambda: CLOCK)
        monkeypatch.setattr("iirp.jobs.auto_update.sec_configured", lambda: True)
        monkeypatch.setattr("iirp.jobs.schedule.sec_configured", lambda: True)
        yield


def covered(s, start, end):
    s.add(CoverageSegment(provider="sec", kind="ownership_index", status="COMPLETE",
                          start_date=date.fromisoformat(start), end_date=date.fromisoformat(end), details={}))
    s.flush()


def seed(s):
    batches.defaults(s)
    covered(s, "2026-10-13", "2026-10-14")
    covered(s, "2026-10-16", "2026-10-20")
    return s.get(CollectionStrategy, "sec")


def daily(s, policy):
    return s.get(Batch, policy.options["sec_daily_pending_batch"])


def test_scheduler_reconciles_only_missing_days_and_keeps_one_pending_chain():
    with session() as s, s.begin():
        policy = seed(s)
        _sec_schedule(s, policy, CLOCK, "missing-day")
        assert "sec_daily_pending_batch" in policy.options
        batch = daily(s, policy)
        assert batch.params["index_dates"] == ["2026-10-15"]
        assert batch.params["daily_indexes"]
        _sec_schedule(s, policy, CLOCK, "same-gap")
        assert daily(s, policy).id == batch.id
        assert s.scalar(select(func.count()).select_from(Batch).where(
            Batch.params["daily_indexes"].astext == "true")) == 1
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        plan_sec_scope(s, scope, batch, [1])
        job = s.scalar(select(Job).where(Job.kind == "sec_discover"))
        assert job.target["mode"] == "daily"
        assert job.target["index_dates"] == ["2026-10-15"]
        assert job.target["max_pages"] == 1


def test_index_completion_publishes_missing_documents_and_is_not_fetched_again():
    visited = []

    def fetch(url):
        visited.append(url)
        return ("Description: Master Index of EDGAR Dissemination Feed\n"
                "Last Data Received: October 15, 2026\n"
                "CIK|Company Name|Form Type|Date Filed|Filename\n" + "-" * 80 + "\n"
                f"1702924|SYNTHETIC ONLY|4|2026-10-15|edgar/data/1702924/{ACCESSION}.txt\n").encode()

    with session() as s, s.begin():
        policy = seed(s)
        _sec_schedule(s, policy, CLOCK, "discover")
        batch = daily(s, policy)
        identifier = batch.id
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        plan_sec_scope(s, scope, batch, [1])
    job = claim({"sec_discover"})
    execute_business(job, runner=SimpleNamespace(run=lambda kind, target, checkpoint:
        {"ok": True, "data": run_sec_operation(kind, target, fetch=fetch)}))
    with session() as s, s.begin():
        assert s.get(Job, job.id).status == "SUCCEEDED"
        assert s.get(Filing, ACCESSION).current_version is None
        batch = s.get(Batch, identifier)
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        plan_sec_scope(s, scope, batch, [1])
        document = s.scalar(select(Job).where(Job.kind == "sec_document"))
        assert document.target["accession"] == ACCESSION
        assert missing_days(s, dict(s.get(CollectionStrategy, "sec").options),
                            {"history_months": 6}, CLOCK) == []
        document.status = "FAILED"
        document.attempts = 3
        batch.status = "PARTIAL"
        policy = s.get(CollectionStrategy, "sec")
        _sec_schedule(s, policy, CLOCK, "finished-index")
        assert "sec_daily_pending_batch" not in policy.options
        assert "history_pending_batch" in policy.options
        # The next healthy day does not introduce a new daily-index request.
        assert missing_days(s, policy.options, {"history_months": 6}, CLOCK + timedelta(days=1)) == []
    assert len(visited) == 1 and "master.20261015.idx" in visited[0]


def test_missing_index_retries_same_fenced_job_three_times_then_releases_history():
    class NotReady(Exception):
        status_code = 404

    visited = []

    def fetch(url):
        visited.append(url)
        raise NotReady()

    with session() as s, s.begin():
        policy = seed(s)
        _sec_schedule(s, policy, CLOCK, "not-ready")
        batch = daily(s, policy)
        batch.created_at = CLOCK
        identifier = batch.id
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        plan_sec_scope(s, scope, batch, [1])
    for attempt in range(1, 4):
        job = claim({"sec_discover"})
        assert job and job.attempts == attempt
        execute_business(job, runner=SimpleNamespace(run=lambda kind, target, checkpoint:
            {"ok": True, "data": run_sec_operation(kind, target, fetch=fetch)}))
        with session() as s, s.begin():
            saved = s.get(Job, job.id)
            assert saved.status == "PARTIAL" and saved.finished_at is not None
            batch = s.get(Batch, identifier)
            batch.status = "PARTIAL"
            policy = s.get(CollectionStrategy, "sec")
            _sec_schedule(s, policy, CLOCK, f"retry-index:{attempt}")
            if attempt < 3:
                assert "history_attempted_end" not in policy.options
            assert saved.status == ("RETRY_WAIT" if attempt < 3 else "PARTIAL")
            if attempt < 3:
                assert saved.available_at >= CLOCK + timedelta(hours=2 ** (attempt - 1))
        assert claim({"sec_discover"}) is None
        if attempt < 3:
            with session() as s, s.begin():
                s.get(Job, job.id).available_at = CLOCK - timedelta(seconds=1)
    assert claim({"sec_discover"}) is None
    with session() as s, s.begin():
        batch = s.get(Batch, identifier)
        batch.status = "PARTIAL"
        policy = s.get(CollectionStrategy, "sec")
        _sec_schedule(s, policy, CLOCK, "terminal-index")
        assert "sec_daily_pending_batch" not in policy.options
        assert s.scalar(select(func.count()).select_from(CoverageSegment).where(
            CoverageSegment.start_date == date(2026, 10, 15),
            CoverageSegment.status == "COMPLETE")) == 0
        assert date(2026, 10, 15) in missing_days(s, dict(policy.options), {"history_months": 6}, CLOCK)
    assert len(visited) == 3


def test_daily_dates_use_sec_holidays_and_ignore_current_unclosed_date():
    from iirp.models import SourcePoll

    with session() as s, s.begin():
        s.add(SourcePoll(source="sec_latest", next_poll_at=CLOCK,
                         last_result={"missed_index_windows": [["2026-10-09", "2026-10-21"]]}))
        # Columbus Day is a SEC holiday even though the stock exchange trades.
        assert missing_days(s, {}, {"history_months": 6}, CLOCK) == [
            date(2026, 10, 20), date(2026, 10, 19), date(2026, 10, 16),
            date(2026, 10, 15), date(2026, 10, 14), date(2026, 10, 13), date(2026, 10, 9)]


def test_paused_daily_chain_is_respected():
    with session() as s, s.begin():
        policy = seed(s)
        _sec_schedule(s, policy, CLOCK, "pause")
        pending = daily(s, policy)
        pending.status = "PAUSED"
        _sec_schedule(s, policy, CLOCK, "still-paused")
        assert daily(s, policy).id == pending.id
        assert "history_pending_batch" not in policy.options


def test_disabled_history_does_not_schedule_daily_indexes():
    with session() as s, s.begin():
        policy = seed(s)
        saved = s.get(Preferences, 1)
        saved.values = {**saved.values, "automatic_history": False}
        _sec_schedule(s, policy, CLOCK, "disabled-history")
        assert "sec_daily_pending_batch" not in policy.options
        assert not s.scalar(select(Batch.id).where(Batch.params["daily_indexes"].astext == "true"))


def test_stale_single_day_index_is_published_after_backoff_on_the_same_job(monkeypatch):
    stamp = [CLOCK]
    set_clock(monkeypatch, lambda: stamp[0])
    for module in ("schedule", "queue", "handlers"):
        monkeypatch.setattr(f"iirp.jobs.{module}.now", lambda: stamp[0])
    visited = []

    def fetch(url):
        visited.append(url)
        day = "14" if len(visited) == 1 else "15"
        return ("Description: Master Index of EDGAR Dissemination Feed\n"
                f"Last Data Received: October {day}, 2026\n"
                "CIK|Company Name|Form Type|Date Filed|Filename\n" + "-" * 80 + "\n"
                f"1702924|SYNTHETIC ONLY|4|2026-10-15|edgar/data/1702924/{ACCESSION}.txt\n").encode()

    runner = SimpleNamespace(run=lambda kind, target, checkpoint:
        {"ok": True, "data": run_sec_operation(kind, target, fetch=fetch)})
    with session() as s, s.begin():
        policy = seed(s)
        _sec_schedule(s, policy, stamp[0], "stale-day")
        batch = daily(s, policy)
        identifier = batch.id
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        plan_sec_scope(s, scope, batch, [1])
    first = claim({"sec_discover"})
    execute_business(first, runner=runner)
    with session() as s, s.begin():
        saved = s.get(Job, first.id)
        assert saved.status == "PARTIAL"
        assert saved.checkpoint["sec_scan"]["reason"] == "index_not_current_to_end"
        s.get(Batch, identifier).status = "PARTIAL"
        policy = s.get(CollectionStrategy, "sec")
        _sec_schedule(s, policy, stamp[0], "wait-for-day")
        assert policy.options["sec_daily_pending_batch"] == identifier
        assert "history_attempted_end" not in policy.options
        assert saved.available_at >= stamp[0] + timedelta(hours=1)
        assert date(2026, 10, 15) in missing_days(s, dict(policy.options), {"history_months": 6}, stamp[0])
    assert claim({"sec_discover"}) is None
    stamp[0] += timedelta(hours=1, seconds=1)
    second = claim({"sec_discover"})
    assert second.id == first.id and second.attempts == 2 and second.lease_token != first.lease_token
    execute_business(second, runner=runner)
    with session() as s, s.begin():
        assert s.get(Job, first.id).status == "SUCCEEDED"
        assert missing_days(s, dict(s.get(CollectionStrategy, "sec").options),
                            {"history_months": 6}, stamp[0]) == []
        batch = s.get(Batch, identifier)
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == identifier))
        plan_sec_scope(s, scope, batch, [10])
        assert s.scalar(select(Job).where(Job.kind == "sec_document")).target["accession"] == ACCESSION
    assert len(visited) == 2 and visited[0] == visited[1]


def test_noncontiguous_daily_dates_do_not_fetch_an_intervening_covered_day():
    with session() as s, s.begin():
        batches.defaults(s)
        batch, _ = batches._create(s, {"kind": "sec_history", "request_id": "noncontiguous",
            "start_date": "2026-10-13", "end_date": "2026-10-15", "daily_indexes": True,
            "index_dates": ["2026-10-13", "2026-10-15"]}, trigger="automatic", policy_key="sec")
        for offset, day in enumerate((13, 14, 15)):
            s.add(Filing(accession=f"0000000123-26-00000{offset}", form="4", status="DISCOVERED",
                         filing_date=date(2026, 10, day)))
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        plan_sec_scope(s, scope, batch, [10])
        documents = list(s.scalars(select(Job).where(Job.kind == "sec_document")))
        assert {job.target["accession"] for job in documents} == {"0000000123-26-000000", "0000000123-26-000002"}


def test_finished_daily_rounds_are_checked_once_but_pending_pointer_is_revisited(monkeypatch):
    import iirp.jobs.schedule as schedule

    inspected = []
    original = schedule._history_waiting

    def inspect(s, batch):
        inspected.append(batch.id)
        return original(s, batch)

    monkeypatch.setattr(schedule, "_history_waiting", inspect)
    with session() as s, s.begin():
        policy = seed(s)
        _sec_schedule(s, policy, CLOCK, "first-daily")
        batch = daily(s, policy)
        batch.status = "PARTIAL"
        identifier = batch.id
        _sec_schedule(s, policy, CLOCK, "finished-daily")
        assert "sec_daily_checked_through" in policy.options
        assert "sec_daily_pending_batch" not in policy.options
        inspected.clear()
        _sec_schedule(s, policy, CLOCK, "only-history-pending")
        assert identifier not in inspected
        assert inspected == [policy.options["history_pending_batch"]]
