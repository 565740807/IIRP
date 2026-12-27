"""Completion wakeups survive conflicts, rollback and stale leases (isolated DB)."""
import logging
from datetime import timedelta
from uuid import uuid4

import pytest
from iirp.db import label, session
from iirp.jobs import batches, handlers, planner, scope_locks
from iirp.jobs.queue import claim, fenced
from iirp.jobs.signals import signal_batch
from iirp.models import Batch, BatchJob, BatchPlanSignal, Job, RequestScope, now
from sqlalchemy import delete, select, text, update

from tests.jobs.test_lifecycle import (  # noqa: F401
    clean_lifecycle,
    collection,
    lifecycle_database,
    seed_security,
)


def pending_quote():
    seed_security("^VIX")
    result = batches.create_collection({"kind": "market_quotes", "request_id": str(uuid4()), "tickers": ["^VIX"]})
    planner.plan_tick()
    return result["batch_id"], claim({"market_quote"})


def test_completion_notification_survives_planner_lock_and_process_boundary():
    batch_id, job = pending_quote()
    assert fenced(job, status="SUCCEEDED", done=1)
    with session() as s:
        assert s.get(BatchPlanSignal, batch_id)
    with session() as blocker, blocker.begin():
        batches.advisory(blocker, ["planner_capacity"])
        planner.plan_job_scopes(job.id)
    with session() as s:
        assert s.get(BatchPlanSignal, batch_id)
        assert s.get(Batch, batch_id).status == "RUNNING"
    # A fresh planner, without the completing worker's in-memory context, converges.
    planner.plan_tick()
    with session() as s:
        assert s.get(Batch, batch_id).status == "SUCCEEDED"
        assert s.get(BatchPlanSignal, batch_id) is None


def test_wakeup_and_result_roll_back_together(monkeypatch):
    import iirp.jobs.signals as signals
    batch_id, job = pending_quote()
    def rejected(*_):
        raise RuntimeError("synthetic transaction interruption")
    monkeypatch.setattr(signals, "signal_job", rejected)
    with pytest.raises(RuntimeError, match="interruption"):
        fenced(job, status="SUCCEEDED", done=1)
    with session() as s:
        assert s.get(Job, job.id).status == "RUNNING"
        assert s.get(BatchPlanSignal, batch_id) is None


def test_obsolete_lease_cannot_publish_or_signal():
    batch_id, job = pending_quote()
    with session() as s, s.begin():
        s.get(Job, job.id).lease_token = str(uuid4())
    assert not fenced(job, status="SUCCEEDED")
    with session() as s:
        assert s.get(BatchPlanSignal, batch_id) is None
        assert s.get(Job, job.id).status == "RUNNING"


def test_new_notification_is_not_deleted_by_older_planning_pass(monkeypatch):
    batch_id, job = pending_quote()
    assert fenced(job, status="SUCCEEDED")
    original = planner._plan_scope
    def newer(s, scope, batch, *args):
        with session() as concurrent, concurrent.begin():
            signal_batch(concurrent, batch.id)
        return original(s, scope, batch, *args)
    monkeypatch.setattr(planner, "_plan_scope", newer)
    planner.plan_job_scopes(job.id)
    with session() as s:
        assert s.get(BatchPlanSignal, batch_id) is not None
        assert s.get(Batch, batch_id).status == "SUCCEEDED"


def test_fresh_completion_not_stuck_behind_large_old_rotation():
    batch_id, job = pending_quote()
    with session() as s, s.begin():
        for index in range(300):
            s.add(Batch(id=str(uuid4()), request_id=f"older-{index}", scope_key=f"older-{index}",
                        kind="market_quotes", title="synthetic old demand", params={},
                        status="RUNNING", trigger="automatic", created_at=now()-timedelta(days=2)))
        # Remove creation signals; simulate an already deployed legacy backlog.
        s.execute(delete(BatchPlanSignal))
    assert fenced(job, status="SUCCEEDED")
    planner.plan_tick(time_budget_seconds=0)
    with session() as s:
        assert s.get(Batch, batch_id).status == "SUCCEEDED"
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch_id))
        assert scope.status == "READY"


def test_planner_parent_lock_does_not_block_transactional_completion_signal():
    batch_id, job = pending_quote()
    with session() as planning, planning.begin():
        planning.scalar(select(Batch).where(Batch.id == batch_id)
                        .with_for_update(key_share=True))
        assert fenced(job, status="SUCCEEDED", done=1)
    with session() as s:
        assert s.get(BatchPlanSignal, batch_id)
        assert s.get(Job, job.id).status == "SUCCEEDED"


def held_scope(batch_id, index=0):
    """A transaction that holds one scope row, as a committing job completion does."""
    holder = session()
    holder.begin()
    scope_id = holder.scalars(select(RequestScope.id).where(RequestScope.batch_id == batch_id)
                              .order_by(RequestScope.id)).all()[index]
    holder.execute(select(RequestScope.id).where(RequestScope.id == scope_id).with_for_update())
    return holder, scope_id


def test_planner_skips_scope_held_by_completion_without_failing(caplog):
    batch_id, job = pending_quote()
    assert fenced(job, status="SUCCEEDED", done=1)
    holder, _ = held_scope(batch_id)
    try:
        planner.plan_tick()
        with session() as s:
            batch = s.get(Batch, batch_id)
            assert batch.status == "RUNNING"  # Settled only once every scope is seen.
            assert batch.planning_failures == 0 and batch.planning_error is None
            assert batch.planning_retry_at is None
            assert s.get(BatchPlanSignal, batch_id)  # Kept for the next pass.
    finally:
        holder.rollback()
        holder.close()
    assert "batch planning failed" not in caplog.text
    planner.plan_tick()
    with session() as s:
        assert s.get(Batch, batch_id).status == "SUCCEEDED"
        assert s.get(BatchPlanSignal, batch_id) is None


def test_planner_plans_free_scopes_while_another_scope_is_held(monkeypatch):
    ids = {symbol: seed_security(symbol) for symbol in ("AAPL", "MSFT")}
    batch_id = batches.create_collection(collection(tickers=["AAPL", "MSFT"]))["batch_id"]
    with session() as s, s.begin():
        for scope in s.scalars(select(RequestScope).where(RequestScope.batch_id == batch_id)):
            scope.security_id = ids[scope.symbol]
    planned = []

    def plan(s, scope, batch, capacity):
        planned.append(scope.id)
        scope.status = "READY"

    monkeypatch.setattr(planner, "_plan_market", plan)
    holder, held = held_scope(batch_id)
    try:
        planner.plan_tick()
        assert len(planned) == 1 and held not in planned
        with session() as s:
            assert s.get(RequestScope, planned[0]).status == "READY"
            assert s.get(Batch, batch_id).status != "SUCCEEDED"
            assert s.get(Batch, batch_id).planning_failures == 0
    finally:
        holder.rollback()
        holder.close()
    planner.plan_tick()
    with session() as s:
        assert s.get(Batch, batch_id).status == "SUCCEEDED"


def test_pause_waits_for_every_scope_before_settling():
    batch_id, job = pending_quote()
    batches.control_batch(batch_id, "pause")
    assert not fenced(job)  # The worker acknowledges the pause and stops.
    with session() as s:
        assert s.get(Job, job.id).status == "PAUSED"
    holder, _ = held_scope(batch_id)
    try:
        planner.plan_tick()
        with session() as s:
            assert s.get(Batch, batch_id).status == "PAUSE_REQUESTED"
            assert s.get(Batch, batch_id).planning_failures == 0
    finally:
        holder.rollback()
        holder.close()
    planner.plan_tick()
    with session() as s:
        assert s.get(Batch, batch_id).status == "PAUSED"


def test_retry_after_scope_timeout_returns_the_job_without_scope_locks():
    from iirp.db import busy_statement
    from sqlalchemy.exc import OperationalError

    batch_id, job = pending_quote()
    holder, _ = held_scope(batch_id)
    try:
        with pytest.raises(OperationalError) as timeout:
            fenced(job, business_write=lambda s, current: None)
        assert busy_statement(timeout.value) == "55P03 SELECT request_scope"
        assert handlers.return_attempt(job, status="RETRY_WAIT", retry_seconds=5)
    finally:
        holder.rollback()
        holder.close()
    with session() as s:
        current = s.get(Job, job.id)
        assert current.status == "RETRY_WAIT" and current.lease_token is None
        assert s.get(BatchPlanSignal, batch_id)


def test_planning_timeout_logs_one_line_and_backs_off(monkeypatch, caplog):
    batch_id, job = pending_quote()
    assert fenced(job, status="SUCCEEDED", done=1)
    original = planner._plan_scope

    def blocked(s, scope, batch, *args):
        s.get(Job, job.id, with_for_update=True)
        return original(s, scope, batch, *args)

    monkeypatch.setattr(planner, "_plan_scope", blocked)
    with session() as holder, holder.begin():
        holder.get(Job, job.id, with_for_update=True)
        planner.plan_tick()
    failures = [record for record in caplog.records
                if "batch planning failed" in record.getMessage()]
    assert len(failures) == 1 and failures[0].exc_info is None
    assert "statement=55P03 SELECT job" in failures[0].getMessage()
    with session() as s:
        batch = s.get(Batch, batch_id)
        assert batch.planning_failures == 1 and batch.planning_retry_at > now()


class Answering:
    def run(self, kind, target, checkpoint):
        return {"ok": True, "data": {}}


def messages(caplog, prefix):
    return [record for record in caplog.records if record.getMessage().startswith(prefix)]


def test_business_commit_timeout_retries_and_names_the_scope_holder(caplog):
    batch_id, job = pending_quote()
    holder, _ = held_scope(batch_id)
    try:
        scope_locks.mark(holder, "commit", "sec_document")
        with caplog.at_level(logging.WARNING):
            handlers.execute_business(job, runner=Answering())
        with session() as s:  # Written while the scope is still held.
            current = s.get(Job, job.id)
            assert current.status == "RETRY_WAIT" and current.lease_token is None
            assert current.attempts == job.attempts - 1
    finally:
        holder.rollback()
        holder.close()
    [failed] = messages(caplog, "business unit failed")
    assert failed.exc_info is None
    assert "statement=55P03 SELECT request_scope" in failed.getMessage()
    [timeout] = messages(caplog, "scope lock timeout")
    assert f"job={job.id} kind=market_quote" in timeout.getMessage()
    assert "statement=55P03 SELECT request_scope" in timeout.getMessage()
    assert "holders=commit:sec_document/" in timeout.getMessage()
    assert timeout.getMessage().endswith("s×1")
    assert not messages(caplog, "completed lane failed")


def test_planning_and_commits_name_their_transactions(monkeypatch):
    batch_id, job = pending_quote()
    current_name = text("SELECT current_setting('application_name')")
    names = []
    original = planner._plan_scope

    def observe(s, scope, batch, *args):
        names.append(s.scalar(current_name))
        return original(s, scope, batch, *args)

    monkeypatch.setattr(planner, "_plan_scope", observe)
    assert fenced(job, business_write=lambda s, current: names.append(s.scalar(current_name)))
    planner.plan_tick()
    assert names == ["iirp:commit:market_quote", f"iirp:plan:{batch_id}"]
    with session() as s:  # The name ends with its transaction; the session's own remains.
        assert s.scalar(current_name) == label()


def test_slow_scope_hold_logs_one_line_and_attempt_writes_skip_it(monkeypatch, caplog):
    _, job = pending_quote()
    with caplog.at_level(logging.WARNING):
        assert fenced(job, business_write=lambda s, current: None)
        assert not messages(caplog, "scope lock")  # Below both thresholds.
        monkeypatch.setattr(scope_locks, "SLOW_HOLD_SECONDS", 0.0)
        assert fenced(job, business_write=lambda s, current: None)
        assert handlers.return_attempt(job, status="RETRY_WAIT", retry_seconds=5)
    [slow] = messages(caplog, "scope lock")
    assert slow.getMessage().startswith(f"scope lock slow job={job.id} kind=market_quote wait=")
    assert " hold=" in slow.getMessage()


def test_slow_write_without_scopes_is_not_a_scope_hold(monkeypatch, caplog):
    _, job = pending_quote()
    with session() as s, s.begin():
        s.execute(update(BatchJob).where(BatchJob.job_id == job.id).values(active=False))
    monkeypatch.setattr(scope_locks, "SLOW_HOLD_SECONDS", 0.0)
    monkeypatch.setattr(scope_locks, "SLOW_WAIT_SECONDS", 0.0)
    with caplog.at_level(logging.WARNING):
        assert fenced(job, business_write=lambda s, current: None)
    assert not messages(caplog, "scope lock")


def test_holder_lookup_has_its_own_short_timeout(monkeypatch):
    import time

    _, job = pending_quote()
    monkeypatch.setattr(scope_locks, "HOLDERS", text("SELECT 'iirp:plan:x', pg_sleep(3), 1"))
    started = time.monotonic()
    assert scope_locks.holders(job.id) == "unavailable"
    assert time.monotonic() - started < 2


def test_holders_show_the_oldest_five_and_count_the_rest():
    rows = [(f"iirp:commit:kind{index}", 9 - index, index + 1) for index in range(7)]
    assert scope_locks.describe(rows) == (
        "commit:kind0/9.00s×1,commit:kind1/8.00s×2,commit:kind2/7.00s×3,"
        "commit:kind3/6.00s×4,commit:kind4/5.00s×5,+2")
    assert scope_locks.describe([(None, None, 2)]) == "other/0.00s×2"
    assert scope_locks.describe([]) == "unknown"
