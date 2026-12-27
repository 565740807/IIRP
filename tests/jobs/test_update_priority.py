"""Fresh Linux evidence for newest-first collection and durable update intent."""
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from freezegun import freeze_time
from iirp.api.schemas import CollectionInput
from iirp.db import session
from iirp.jobs import batch_views, batches, preferences
from iirp.jobs.queue import claim
from iirp.models import Batch, CollectionStrategy, Job, RequestScope, SourceBudget, now
from iirp.sec.planning import _quarter_ranges, plan_sec_scope
from sqlalchemy import select

from tests.jobs.test_lifecycle import (  # noqa: F401
    clean_lifecycle,
    lifecycle_client,
    lifecycle_database,
)

TUESDAY = datetime(2026, 10, 20, 12, tzinfo=batches.ET)


@pytest.fixture(autouse=True)
def sec_contact_configured(monkeypatch):
    """Scheduling needs a real SEC contact; fetch_sec keeps its own check (CI has none)."""
    monkeypatch.setattr("iirp.jobs.auto_update.sec_configured", lambda: True)
    monkeypatch.setattr("iirp.jobs.schedule.sec_configured", lambda: True)


@pytest.fixture
def frozen():
    """Freeze wall time so model defaults such as Batch.created_at share the test clock."""
    with freeze_time(TUESDAY) as clock:
        yield clock


def request(kind, **changes):
    return CollectionInput.model_validate(
        {"request_id": str(uuid4()), "kind": kind, **changes}
    ).model_dump(mode="json")


def test_latest_target_is_today_and_recent_filing_overlap_not_the_history_default():
    start, end = batches.scope_range(request("sec_latest", history_months=12))
    assert end == now().astimezone(batches.ET).date()
    assert 1 <= (end - start).days <= 7


def test_quarter_scans_do_not_expand_before_selected_boundary():
    from datetime import date

    ranges = _quarter_ranges(date(2026, 6, 8), date(2026, 9, 8))
    assert min(start for start, _ in ranges) == date(2026, 6, 8)


def test_saved_defaults_reach_collection_and_remain_frozen():
    preferences.update_preferences({"historical_years": 8, "history_months": 6, "comparison": "same_progress"})
    values = request("sec_history")
    result = batches.create_collection(values)
    assert result["batch"]["params"]["history_months"] == 6
    preferences.update_preferences({"historical_years": 8, "history_months": 3, "comparison": "same_progress"})
    replay = batches.create_collection(values)
    assert replay["batch_id"] == result["batch_id"]
    assert replay["batch"]["params"]["history_months"] == 6


def test_latest_scope_has_no_discovery_jobs_and_finishes_after_a_complete_poll():
    from iirp.models import SourcePoll

    result = batches.create_collection(request("sec_latest"))
    with session() as s, s.begin():
        batch = s.get(Batch, result["batch_id"])
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        plan_sec_scope(s, scope, batch, [32], latest_capacity=[8])
        assert batch_views.linked_jobs(s, scope.id) == []
        assert scope.status != "READY"
        # A poll that closed continuity after this request was made settles it.
        s.add(SourcePoll(source="sec_latest", next_poll_at=now(), last_complete_at=now(), updated_at=now()))
        s.flush()
        plan_sec_scope(s, scope, batch, [32], latest_capacity=[8])
        assert scope.status == "READY"


def test_latest_document_is_promoted_ahead_of_old_history():
    old = batches.create_collection(request("sec_history"))
    latest = batches.create_collection(request("sec_latest"))
    with session() as s, s.begin():
        old_scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == old["batch_id"]))
        latest_scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == latest["batch_id"]))
        historical = batches.add_job(s, old_scope, "sec_document", {"accession": "history"}, 1)
        historical.created_at = now() - timedelta(days=5)
        shared = batches.add_job(s, old_scope, "sec_document", {"accession": "latest"}, 20)
        promoted = batches.add_job(s, latest_scope, "sec_document", shared.target, 0)
        assert promoted.id == shared.id
        assert promoted.priority == 0
        promoted_id = promoted.id
    assert claim({"sec_document"}, prefer_latest=True).id == promoted_id


def test_shared_sec_cooldown_does_not_consume_filing_attempts():
    result = batches.create_collection(request("sec_latest"))
    with session() as s, s.begin():
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == result["batch_id"]))
        job = batches.add_job(s, scope, "sec_document", {"accession": "waiting"}, 0)
        identifier = job.id
        s.add(SourceBudget(provider="sec", next_allowed_at=now() + timedelta(minutes=15), failures=1))
    assert claim({"sec_document"}) is None
    with session() as s:
        assert s.get(Job, identifier).attempts == 0


def test_frontend_freshness_is_coalesced_and_respects_explicit_pause():
    from iirp.jobs.auto_update import ensure_fresh

    first = ensure_fresh({"reason": "open", "sources": ["sec", "market"]})
    again = ensure_fresh({"reason": "open", "sources": ["sec", "market"]})
    assert first["batch_ids"] and first["batch_ids"] == again["batch_ids"]
    preferences.update_strategy("sec", False)
    third = ensure_fresh({"reason": "open", "sources": ["sec"]})
    assert not third["batch_ids"]
    assert third["sources"]["sec"]["status"] == "paused"
    with session() as s:
        assert not s.get(CollectionStrategy, "sec").enabled


def test_history_frontier_waits_for_commit_and_honors_pause():
    from iirp.jobs.schedule import _sec_schedule

    with session() as s, s.begin():
        batches.defaults(s)
        policy = s.get(CollectionStrategy, "sec")
        current = now().astimezone(batches.ET)
        _sec_schedule(s, policy, current, "round-one")
        pending = s.get(Batch, policy.options["history_pending_batch"])
        assert "history_end" not in policy.options
        pending.status = "PAUSED"
        identifier = pending.id
        _sec_schedule(s, policy, current, "round-two")
        assert policy.options["history_pending_batch"] == identifier
        assert "history_end" not in policy.options
        pending.status = "SUCCEEDED"
        _sec_schedule(s, policy, current, "round-three")
        assert policy.options["history_end"] == pending.params["end_date"]


def test_history_off_cancels_automatic_scope_but_preserves_latest_and_manual():
    with session() as s, s.begin():
        auto, _ = batches._create(s, request("sec_history"), trigger="automatic", policy_key="sec")
        auto_id = auto.id
    manual = batches.create_collection(request("sec_history"))
    latest = batches.create_collection(request("sec_latest"))
    preferences.update_preferences({"automatic_history": False})
    with session() as s:
        assert s.get(Batch, auto_id).status == "CANCELLED"
        assert s.get(Batch, manual["batch_id"]).status == "QUEUED"
        assert s.get(Batch, latest["batch_id"]).status == "QUEUED"


def test_sec_scope_never_turns_into_market_collection_from_a_stale_ticker():
    result = batches.create_collection(request("sec_history", tickers=["AAPL"]))
    with session() as s:
        scopes = list(s.scalars(select(RequestScope).where(RequestScope.batch_id == result["batch_id"])))
        assert len(scopes) == 1 and scopes[0].symbol == "SEC" and scopes[0].security_id is None


def test_freshness_http_open_and_read_are_distinct(lifecycle_client):  # noqa: F811
    before = lifecycle_client.get("/api/v1/freshness")
    assert before.status_code == 200 and not before.json()["batch_ids"]
    refreshed = lifecycle_client.post("/api/v1/freshness/ensure", json={"reason": "open"}, headers={"X-IIRP-Client": "web"})
    assert refreshed.status_code == 202
    assert len(refreshed.json()["batch_ids"]) == 2
    feed = lifecycle_client.get("/api/v1/feed")
    assert feed.status_code == 200
    assert "pending_filings" in feed.json()


def test_shared_document_links_have_a_global_per_tick_budget_without_losing_remainder():
    from iirp.models import Filing
    old = batches.create_collection(request("sec_history"))
    latest = [batches.create_collection(request("sec_latest")) for _ in range(2)]
    with session() as s, s.begin():
        old_scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == old["batch_id"]))
        for i in range(12):
            accession = f"0000000001-26-{i:06d}"
            s.add(Filing(accession=accession, form="4", filing_date=now().astimezone(batches.ET).date()))
            batches.add_job(s, old_scope, "sec_document", {"accession": accession})
        s.flush()
        link_budget = [5]
        counts = []
        for item in latest:
            batch = s.get(Batch, item["batch_id"])
            scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
            plan_sec_scope(s, scope, batch, [32], latest_capacity=[8], document_link_capacity=link_budget)
            counts.append(sum(j.kind == "sec_document" for j in batch_views.linked_jobs(s, scope.id)))
            assert scope.status != "READY"
        assert counts == [5, 0]
        # Next bounded turn adds every deferred subscription and preserves the demand.
        for item in latest:
            batch = s.get(Batch, item["batch_id"])
            scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
            plan_sec_scope(s, scope, batch, [32], latest_capacity=[8], document_link_capacity=[100])
            assert sum(j.kind == "sec_document" for j in batch_views.linked_jobs(s, scope.id)) == 12


# Keep the three-minute backdate on the current Eastern day.
def test_unplanned_latest_request_is_reused_after_throttle_period(frozen):
    from iirp.jobs.auto_update import ensure_fresh
    first = ensure_fresh({"reason": "open", "sources": ["sec"]})
    with session() as s, s.begin():
        batch = s.get(Batch, first["batch_ids"][0])
        batch.created_at = now() - timedelta(minutes=3)
        policy = s.get(CollectionStrategy, "sec")
        policy.options = {**policy.options, "latest_requested_at": batch.created_at.isoformat()}
    assert ensure_fresh({"reason": "resume", "sources": ["sec"]})["batch_ids"] == first["batch_ids"]


def test_newly_published_filing_overtakes_older_documents_in_the_latest_lane():
    from iirp.models import Filing
    result = batches.create_collection(request("sec_latest"))
    with session() as s, s.begin():
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == result["batch_id"]))
        for accession, age in [("0000000001-26-000001", 60), ("0000000001-26-000002", 0)]:
            s.add(Filing(accession=accession, form="4", accepted_at=now()-timedelta(minutes=age), filing_date=now().date()))
            job = batches.add_job(s, scope, "sec_document", {"accession": accession})
            job.created_at = now()-timedelta(minutes=age)
            if age == 0:
                newest = job.id
    assert claim({"sec_document"}, prefer_latest=True).id == newest


@pytest.mark.parametrize("remember_pending", [True, False])
@pytest.mark.parametrize("range_status", ["SUCCEEDED", "PARTIAL"])
def test_failed_history_releases_newer_days_earlier_extension_and_weekly(frozen, remember_pending, range_status):
    from iirp.jobs.schedule import _sec_schedule

    with session() as s, s.begin():
        batches.defaults(s)
        policy = s.get(CollectionStrategy, "sec")
        previous, _ = batches._create(s, request("sec_history", start_date="2026-06-09",
            end_date="2026-09-08", intent="refresh"), trigger="automatic", policy_key="sec")
        previous.created_at = datetime(2026, 9, 9, 12, tzinfo=batches.ET)
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == previous.id))
        job = batches.add_job(s, scope, "sec_document", {"accession": "failed"})
        job.status, job.attempts = "FAILED", 3
        previous.status, scope.status = "PARTIAL", "PARTIAL"
        scope.checkpoint = {"scan_done": True, "unscheduled_documents": 0}
        policy.options = {"history_start": "2026-06-09", "history_end": "2026-09-08",
                          "sec_weekly": "2026-W37"}
        if remember_pending:
            policy.options = {**policy.options, "history_pending_batch": previous.id}
        _sec_schedule(s, policy, batches.now().astimezone(batches.ET), "newer")
        newer = s.get(Batch, policy.options["history_pending_batch"])
        assert newer.id != previous.id
        assert newer.params["start_date"] == "2026-09-09"
        assert policy.options["sec_weekly"] == "2026-W37"
        newer.status = range_status
        _sec_schedule(s, policy, batches.now().astimezone(batches.ET), "earlier")
        earlier = s.get(Batch, policy.options["history_pending_batch"])
        assert (earlier.params["start_date"], earlier.params["end_date"]) == ("2026-04-20", "2026-06-08")
        earlier.status = range_status
        _sec_schedule(s, policy, batches.now().astimezone(batches.ET), "weekly")
        weekly = s.get(Batch, policy.options["history_pending_batch"])
        assert weekly.params["intent"] == "refresh"
        weekly.status = "PARTIAL"
        weekly_scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == weekly.id))
        weekly_scope.status = "PARTIAL"
        weekly_scope.checkpoint = {"scan_done": True, "unscheduled_documents": 0}
        _sec_schedule(s, policy, batches.now().astimezone(batches.ET), "same-week")
        assert "history_pending_batch" not in policy.options
        assert policy.options["sec_weekly"] == "2026-W37"
        assert policy.options["sec_weekly_attempted"] == "2026-W43"
        assert job.status == "FAILED" and job.attempts == 3


def test_partial_history_keeps_pending_work_and_bounds_legacy_failure_retries(frozen):
    from iirp.jobs.schedule import _sec_schedule

    with session() as s, s.begin():
        batches.defaults(s)
        policy = s.get(CollectionStrategy, "sec")
        _sec_schedule(s, policy, batches.now().astimezone(batches.ET), "first")
        pending = s.get(Batch, policy.options["history_pending_batch"])
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == pending.id))
        job = batches.add_job(s, scope, "sec_document", {"accession": "legacy-failure"})
        job.status, job.attempts, job.finished_at = "FAILED", 1, now()
        pending.status, scope.status = "PARTIAL", "PARTIAL"
        scope.checkpoint = {"scan_done": True, "unscheduled_documents": 0}
        _sec_schedule(s, policy, batches.now().astimezone(batches.ET), "retry")
        assert policy.options["history_pending_batch"] == pending.id
        assert job.status == "RETRY_WAIT" and job.available_at > now()
        assert job.attempts == 1
        # A later tick must neither reset the backoff nor create another batch.
        available = job.available_at
        _sec_schedule(s, policy, batches.now().astimezone(batches.ET), "waiting")
        assert job.available_at == available
        job.status, job.attempts = "FAILED", 3
        _sec_schedule(s, policy, batches.now().astimezone(batches.ET), "exhausted")
        assert job.status == "FAILED" and job.attempts == 3
        assert "history_pending_batch" not in policy.options
        assert "history_start" not in policy.options



def test_failed_discovery_is_attempted_once_per_week_without_claiming_coverage(frozen):
    from iirp.jobs.schedule import _sec_schedule

    with session() as s, s.begin():
        batches.defaults(s)
        policy = s.get(CollectionStrategy, "sec")
        _sec_schedule(s, policy, batches.now(), "first")
        pending = s.get(Batch, policy.options["history_pending_batch"])
        pending.status = "FAILED"
        _sec_schedule(s, policy, batches.now(), "settle")
        _sec_schedule(s, policy, batches.now(), "no-loop")
        assert "history_pending_batch" not in policy.options
        assert "history_start" not in policy.options
        assert "sec_weekly" not in policy.options
        frozen.move_to(TUESDAY + timedelta(days=7))
        _sec_schedule(s, policy, batches.now(), "next-week")
        assert policy.options["history_pending_batch"] != pending.id



def test_filing_failures_stop_after_three_fenced_claims():
    from types import SimpleNamespace

    from iirp.jobs.handlers import execute_business
    from iirp.messages import msg

    result = batches.create_collection(request("sec_history"))
    with session() as s, s.begin():
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == result["batch_id"]))
        job = batches.add_job(s, scope, "sec_document", {"accession": "unavailable"})
        identifier = job.id
    runner = SimpleNamespace(run=lambda *_: {"ok": False, "error": msg("source.no_result")})
    delays = []
    for attempt in range(1, 4):
        claimed = claim({"sec_document"})
        assert claimed.id == identifier and claimed.attempts == attempt
        execute_business(claimed, runner=runner)
        with session() as s, s.begin():
            job = s.get(Job, identifier)
            assert job.status == ("FAILED" if attempt == 3 else "RETRY_WAIT")
            if attempt < 3:
                delays.append((job.available_at - job.started_at).total_seconds())
            job.available_at = now() - timedelta(seconds=1)
    assert delays[0] >= 60
    assert delays[1] >= 120
    assert claim({"sec_document"}) is None


@pytest.mark.parametrize("equivalent_status", ["PAUSE_REQUESTED", "CANCEL_REQUESTED"])
def test_legacy_retry_does_not_duplicate_an_active_work_key(equivalent_status):
    from iirp.jobs.schedule import _history_waiting

    result = batches.create_collection(request("sec_history"))
    with session() as s, s.begin():
        batch = s.get(Batch, result["batch_id"])
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        old = batches.add_job(s, scope, "sec_document", {"accession": "same-key"})
        old.status, old.attempts = "FAILED", 1
        s.flush()
        newer = Job(kind=old.kind, title=old.title, target=old.target, idempotency_key=old.idempotency_key,
                    status=equivalent_status)
        s.add(newer)
        s.flush()
        batch.status = "PARTIAL"
        _history_waiting(s, batch)
        assert old.status == "FAILED"
        s.flush()  # The partial unique index must still hold.


def test_legacy_retries_obey_the_existing_history_queue_capacity():
    from iirp.jobs.schedule import _history_waiting

    result = batches.create_collection(request("sec_history"))
    with session() as s, s.begin():
        batch = s.get(Batch, result["batch_id"])
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        failed = []
        for index in range(35):
            job = batches.add_job(s, scope, "sec_document", {"accession": f"old-{index}"})
            job.status, job.attempts = "FAILED", 1
            failed.append(job)
        batch.status = "PARTIAL"
        assert _history_waiting(s, batch)
        assert sum(job.status == "RETRY_WAIT" for job in failed) == 32
        assert _history_waiting(s, batch)
        assert sum(job.status == "RETRY_WAIT" for job in failed) == 32


@pytest.mark.parametrize("reason", ["index_not_current_to_end", "index_not_ready", "exception"])
def test_discovery_waits_for_bounded_retries_before_recording_attempt(monkeypatch, reason):
    from types import SimpleNamespace

    from iirp.jobs.handlers import execute_business
    from iirp.jobs.schedule import _sec_schedule

    from tests.clock import set_clock

    clock = [datetime(2026, 10, 20, 12, tzinfo=batches.ET)]
    set_clock(monkeypatch, lambda: clock[0])
    for module in ("schedule", "queue", "handlers"):
        monkeypatch.setattr(f"iirp.jobs.{module}.now", lambda: clock[0])
    with session() as s, s.begin():
        batches.defaults(s)
        policy = s.get(CollectionStrategy, "sec")
        _sec_schedule(s, policy, clock[0], "initial")
        batch = s.get(Batch, policy.options["history_pending_batch"])
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        job = batches.add_job(s, scope, "sec_discover", {"mode": "quarterly",
            "start_date": batch.params["start_date"], "end_date": batch.params["end_date"]})
        job.available_at = clock[0]
        batch.created_at = clock[0]
        identifier, batch_id = job.id, batch.id

    def stale_index(*_):
        if reason == "exception":
            raise TimeoutError("synthetic timeout")
        return {"ok": True, "data": {"entries": [], "scan": {"complete": False, "reason": reason}}}

    for attempt in range(1, 4):
        claimed = claim({"sec_discover"})
        assert claimed and claimed.id == identifier and claimed.attempts == attempt
        execute_business(claimed, runner=SimpleNamespace(run=stale_index))
        with session() as s, s.begin():
            policy = s.get(CollectionStrategy, "sec")
            batch = s.get(Batch, batch_id)
            batch.status = "PARTIAL"
            _sec_schedule(s, policy, clock[0], f"settle-{attempt}")
            job = s.get(Job, identifier)
            if attempt < 3:
                assert "history_attempted_end" not in policy.options
                assert policy.options["history_pending_batch"] == batch_id
                assert job.status == "RETRY_WAIT"
                assert job.available_at >= clock[0] + timedelta(hours=attempt)
                available = job.available_at
                _sec_schedule(s, policy, clock[0], f"wait-{attempt}")
                assert job.available_at == available
            else:
                assert job.status in {"FAILED", "PARTIAL"}
                assert policy.options["history_attempted_end"] == batch.params["end_date"]
                assert "history_pending_batch" not in policy.options
        if attempt < 3:
            assert claim({"sec_discover"}) is None
            clock[0] = available + timedelta(seconds=1)
    assert claim({"sec_discover"}) is None


def test_finished_history_rounds_are_read_once_besides_the_pending_pointer(monkeypatch, frozen):
    from iirp.jobs.schedule import _sec_schedule

    with session() as s, s.begin():
        batches.defaults(s)
        policy = s.get(CollectionStrategy, "sec")
        for index in range(5):
            batch, _ = batches._create(s, request("sec_history", start_date="2026-04-20",
                end_date="2026-10-19", intent="refresh"), trigger="automatic", policy_key="sec")
            batch.status = "PARTIAL"
            batch.created_at = batches.now() - timedelta(days=index + 1)
        _sec_schedule(s, policy, batches.now(), "consume")
        checked = []
        monkeypatch.setattr("iirp.jobs.schedule._history_waiting",
                            lambda s, batch: checked.append(batch.id) or False)
        _sec_schedule(s, policy, batches.now(), "already-checked")
        assert checked == []
        monkeypatch.setattr("iirp.jobs.schedule._history_waiting",
                            lambda s, batch: checked.append(batch.id) or True)
        policy.options = {**policy.options, "history_pending_batch": batch.id}
        _sec_schedule(s, policy, batches.now(), "pointer-only")
        assert checked == [batch.id]


def test_source_wait_preserves_delay_and_attempt_counter(monkeypatch):
    from types import SimpleNamespace

    from iirp.jobs.handlers import execute_business
    from iirp.messages import msg

    monkeypatch.setattr("iirp.jobs.handlers.random.uniform", lambda *_: 0)
    result = batches.create_collection(request("sec_history"))
    with session() as s, s.begin():
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == result["batch_id"]))
        job = batches.add_job(s, scope, "sec_document", {"accession": "source-wait"})
        identifier = job.id
    claimed = claim({"sec_document"})
    runner = SimpleNamespace(run=lambda *_: {"ok": False, "error": msg("source.no_result"),
                                             "source_wait": True, "retry_seconds": 30})
    before = now()
    execute_business(claimed, runner=runner)
    with session() as s:
        job = s.get(Job, identifier)
        assert job.status == "RETRY_WAIT" and job.attempts == 0
        assert before + timedelta(seconds=30) <= job.available_at <= now() + timedelta(seconds=30)


def test_weekly_completion_stamp_uses_completion_time_and_does_not_move_backwards():
    from types import SimpleNamespace

    from iirp.jobs.schedule import _record_history_round

    completed = now() - timedelta(days=9)
    batch = SimpleNamespace(status="SUCCEEDED", created_at=completed - timedelta(hours=1),
        updated_at=completed, params={"start_date": "2026-04-20", "end_date": "2026-10-19", "intent": "refresh"})
    options = {}
    _record_history_round(None, options, batch)
    assert options["sec_weekly_completed_at"] == completed.isoformat()
    batch.updated_at = completed - timedelta(days=1)
    _record_history_round(None, options, batch)
    assert options["sec_weekly_completed_at"] == completed.isoformat()


@pytest.mark.parametrize("left_unparsed", [False, True])
def test_partial_weekly_round_completes_when_its_window_has_no_unparsed_filing(frozen, left_unparsed):
    from datetime import date

    from iirp.jobs.schedule import _sec_schedule
    from iirp.models import Filing

    with session() as s, s.begin():
        batches.defaults(s)
        policy = s.get(CollectionStrategy, "sec")
        policy.options = {"history_start": "2026-04-20", "history_end": "2026-10-19",
                          "sec_weekly": "2026-W37"}
        _sec_schedule(s, policy, batches.now().astimezone(batches.ET), "weekly")
        weekly = s.get(Batch, policy.options["history_pending_batch"])
        assert weekly.params["intent"] == "refresh"
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == weekly.id))
        scan = batches.add_job(s, scope, "sec_discover", {"mode": "quarterly"})
        scan.status = "SUCCEEDED"
        # The re-check of a parsed filing failed; an unparsed one would still be missing.
        recheck = batches.add_job(s, scope, "sec_document", {"accession": "0000000001-26-000001"})
        recheck.status, recheck.attempts = "FAILED", 3
        s.add(Filing(accession="0000000001-26-000001", form="4", filing_date=date(2026, 10, 14),
                     current_version=None if left_unparsed else str(uuid4())))
        weekly.status, scope.status = "PARTIAL", "PARTIAL"
        scope.checkpoint = {"scan_done": True, "unscheduled_documents": 0}
        _sec_schedule(s, policy, batches.now().astimezone(batches.ET), "recorded")
        assert "history_pending_batch" not in policy.options
        assert policy.options["sec_weekly_attempted"] == "2026-W43"
        if left_unparsed:
            assert policy.options["sec_weekly"] == "2026-W37"
            assert "sec_weekly_completed_at" not in policy.options
        else:
            assert policy.options["sec_weekly"] == "2026-W43"
            assert policy.options["sec_weekly_completed_at"] == weekly.updated_at.isoformat()
