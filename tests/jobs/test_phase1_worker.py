"""Real PostgreSQL fault injection; no real provider or live worker is touched."""
import os
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from iirp.db import engine, session
from iirp.jobs import batch_views, batches, handlers, planner
from iirp.jobs.operation_pool import OperationChild, OperationInterrupted
from iirp.jobs.ownership import (
    LOCK_KEY,
    OwnershipLost,
    OwnershipUnverified,
    WorkerOwnership,
    previous_leases_drained,
)
from iirp.jobs.queue import claim, fenced, recover
from iirp.models import Batch, Job, RequestScope, now
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError

from tests.jobs.test_lifecycle import (  # Reuse the independently named disposable DB fixture.
    clean_lifecycle,
    collection,
    lifecycle_database,
)
from tests.zh import zh

# pytest discovers imported fixtures; explicit aliases keep lint and intent clear.
__all__ = ["lifecycle_database", "clean_lifecycle"]


def isolated_connection():
    conn = engine().connect()
    assert conn.scalar(text("SELECT current_database()")).startswith("iirp_v1_test_")
    conn.commit()
    return conn


def singleton_pid():
    """Backend of the session that holds the coordinator singleton lock, if any."""
    with session() as s:
        return s.scalar(text(
            "SELECT pid FROM pg_locks WHERE locktype='advisory' AND classid=0 AND objid=:key"
            " AND granted AND database=(SELECT oid FROM pg_database"
            " WHERE datname=current_database())"
        ), {"key": LOCK_KEY})


def main_thread_cpu(proc):
    """A value that changes whenever the child's main thread has run on a CPU."""
    if sys.platform.startswith("linux"):
        # utime and stime of the main thread only: monitor checks do not count.
        stat = Path(f"/proc/{proc.pid}/task/{proc.pid}/stat").read_text()
        return stat.rsplit(")", 1)[1].split()[11:13]
    return subprocess.run(["ps", "-o", "time=", "-p", str(proc.pid)],
                          capture_output=True, text=True).stdout


def wait_for_coordinator(proc, output, reached, *, idle=10, started=12):
    """Wait until ``reached()`` in a real coordinator child process.

    Interpreter start and imports take several CPU seconds before the child owns
    the singleton, so their wall time follows host load: until then the child
    fails only by exiting or by its main thread not running for ``idle`` seconds.
    Once it owns the singleton, the rest must happen within ``started`` seconds.
    """
    active_at, used, owned_at = time.monotonic(), None, None
    while not reached():
        # An exited child keeps its /proc entry until poll() reaps it here.
        assert proc.poll() is None, output.read_text()
        current = time.monotonic()
        if owned_at is None and singleton_pid() is not None:
            owned_at = current
        if owned_at is None:
            if (cpu := main_thread_cpu(proc)) != used:
                active_at, used = current, cpu
            assert current - active_at < idle, f"coordinator start idle: {output.read_text()}"
        else:
            assert current - owned_at < started, output.read_text()
        time.sleep(0.05)


@pytest.mark.parametrize("failure", ["timeout", "data"])
def test_batch_failure_rolls_back_backs_off_and_other_job_publishes(monkeypatch, caplog, failure):
    bad = batches.create_collection(collection(tickers=["BAD"]))["batch_id"]
    good = batches.create_collection(collection(tickers=["GOOD"]))["batch_id"]
    original = planner._plan_scope
    attempted = []

    def inject(s, scope, batch, *args):
        if batch.id == bad:
            attempted.append(batch.id)
            scope.checkpoint = {"must_rollback": True}
            s.flush()
            if failure == "timeout":
                s.execute(text("SET LOCAL statement_timeout = '20ms'"))
                s.execute(text("SELECT pg_sleep(0.1)"))
            raise ValueError("synthetic invalid batch")
        return original(s, scope, batch, *args)

    monkeypatch.setattr(planner, "_plan_scope", inject)
    planner.plan_tick()
    planner.plan_tick()
    with session() as s:
        failed = s.get(Batch, bad)
        assert failed.planning_failures == 1
        assert failed.planning_retry_at > now()
        assert failed.planning_error["sqlstate"] == ("57014" if failure == "timeout" else None)
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == bad))
        assert "must_rollback" not in scope.checkpoint
        assert scope.checkpoint["planning_conflict"]["attempts"] == 1
        progress = batch_views.batch_view(s, failed)["items"][0]["progress"]
        assert progress["planning_error"]["attempts"] == 1
        assert progress["retry_at"] == failed.planning_retry_at.isoformat()
        assert ("执行期限" if failure == "timeout" else "数据或规则异常") in zh(progress["stage"])
        assert s.get(Batch, good).last_planned_at
    assert attempted == [bad]
    # A statement timeout keeps its traceback, which names the slow call site.
    [logged] = [record for record in caplog.records
                if record.getMessage().startswith("batch planning failed")]
    assert logged.exc_info is not None and "statement=" not in logged.getMessage()
    job = claim({"market_identity"})
    assert job is not None and job.target["symbol"] == "GOOD"
    assert fenced(job, status="SUCCEEDED", result={"verified": "independent queue advanced"})
    with session() as s, s.begin():
        s.get(Batch, bad).planning_retry_at = now() - timedelta(seconds=1)
    planner.plan_tick()
    with session() as s:
        assert s.get(Batch, bad).planning_failures == 2
        assert s.get(Job, job.id).status == "SUCCEEDED"
    # User controls are immediate even during backoff.
    batches.control_batch(bad, "cancel")
    with session() as s:
        assert s.get(Batch, bad).status == "CANCELLED"


def test_terminated_database_connection_is_not_misreported_as_batch_error(monkeypatch):
    bad = batches.create_collection(collection(tickers=["BAD"]))["batch_id"]

    def terminate(s, scope, batch, *args):
        pid = s.scalar(text("SELECT pg_backend_pid()"))
        with isolated_connection() as killer:
            assert killer.scalar(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
            killer.commit()
        s.execute(text("SELECT 1"))

    monkeypatch.setattr(planner, "_plan_scope", terminate)
    with pytest.raises(OperationalError):
        planner.plan_tick()
    with session() as s:
        assert s.get(Batch, bad).planning_error is None
        assert s.get(Batch, bad).planning_failures == 0


def test_singleton_loss_stops_real_child_and_successor_waits_for_old_lease(tmp_path):
    batches.create_collection(collection(tickers=["SYNTH"]))
    planner.plan_tick()
    job = claim({"market_identity"})
    assert job is not None
    child = OperationChild()
    started = threading.Event()
    with WorkerOwnership(interval=0.02) as old:
        # A real blocked child, no network, under the real OperationChild supervisor.
        child._start()
        os.killpg(child.proc.pid, signal.SIGSTOP)
        proc = child.proc
        def checkpoint():
            started.set()
            return not old.stopping()
        with ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(child.run, "market_identity", {}, checkpoint)
            assert started.wait(5)
            with isolated_connection() as killer:
                assert killer.scalar(text("SELECT pg_terminate_backend(:pid)"), {"pid": old.pid})
                killer.commit()
            assert old.lost.wait(5)
            with pytest.raises(OwnershipLost):
                old.require()
            with WorkerOwnership(interval=0.02) as successor:
                successor.require()
                assert not previous_leases_drained()
                with pytest.raises(OperationInterrupted):
                    running.result(timeout=6)
                assert proc.poll() is not None
                # Recovery runs only after lease expiration; no early capacity overlap.
                with session() as s, s.begin():
                    s.get(Job, job.id).lease_until = now() - timedelta(seconds=1)
                    s.flush()
                    recover(s)
                assert previous_leases_drained()
                replacement = claim({"market_identity"})
                assert replacement and replacement.id == job.id
                assert replacement.lease_token != job.lease_token
                assert not fenced(job, status="SUCCEEDED", result={"late": True})
                assert fenced(replacement, status="SUCCEEDED", result={"successor": True})


def test_stopping_prevents_completed_response_publication(monkeypatch):
    batches.create_collection(collection(tickers=["SYNTH"]))
    planner.plan_tick()
    job = claim({"market_identity"})
    stopped = threading.Event()
    class CompletedAtLoss:
        def run(self, *args):
            stopped.set()
            return {"ok": True, "data": {"symbol": "SYNTH", "currency": "USD"}}
    handlers.execute_business(job, stopped.is_set, runner=CompletedAtLoss())
    with session() as s:
        assert s.get(Job, job.id).status == "RUNNING"
        assert not s.get(Job, job.id).result


def test_overdue_check_pauses_but_loss_is_irreversible():
    # A long interval keeps the monitor from refreshing the check during the test.
    with WorkerOwnership(interval=60) as owner:
        owner.verified_at = time.monotonic() - 3
        assert not owner.stopping()
        with pytest.raises(OwnershipUnverified):
            owner.require()
        owner.require(fresh=False)
        owner.verified_at = time.monotonic()
        owner.require()
        owner.lost.set()
        assert owner.stopping()
        owner.verified_at = time.monotonic()
        with pytest.raises(OwnershipLost):
            owner.require()


def test_real_coordinator_exits_after_singleton_connection_loss(tmp_path):
    from iirp.jobs.queue import create_job
    first, _ = create_job("fixture_check", {"test": "owner-first"})
    second, _ = create_job("fixture_check", {"test": "owner-second"})
    # Only automatic scheduling/provider discovery is disabled. The real main
    # loop, executor, lease writes, singleton monitor and claim code all run.
    script = """
from iirp.jobs import auto_update
from iirp.jobs import batch_views
from iirp.jobs import batches
from iirp.jobs import planner
from iirp.jobs import schedule
from iirp.storage import maintenance
from iirp.jobs import worker
auto_update.ensure_fresh = lambda *a, **k: None
planner.plan_tick = lambda *a, **k: None
schedule.schedule_tick = lambda *a, **k: None
maintenance.operational_log_tick = lambda *a, **k: None
worker.main()
"""
    output = tmp_path / "coordinator.txt"
    with output.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", script], stdout=log, stderr=log,
                                env={**os.environ, "IIRP_RUNTIME_DIR": str(tmp_path)})
        try:
            def claimed():
                with session() as s:
                    return s.get(Job, first.id).status == "RUNNING"

            wait_for_coordinator(proc, output, claimed)
            pid = singleton_pid()
            assert pid is not None
            with isolated_connection() as killer:
                assert killer.scalar(text("SELECT datname=current_database() FROM pg_stat_activity WHERE pid=:pid"), {"pid": pid})
                assert killer.scalar(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
                killer.commit()
            assert proc.wait(timeout=8) != 0
            with session() as s:
                assert s.get(Job, first.id).status == "RUNNING"  # Durable lease awaits recovery.
                assert s.get(Job, second.id).status == "QUEUED"  # No additional claim.
            assert "OwnershipLost" in output.read_text()
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=8)


def test_loss_at_publication_rolls_back_source_and_lease(monkeypatch):
    from iirp.models import SourceObject
    batches.create_collection(collection(tickers=["SYNTH"]))
    planner.plan_tick()
    job = claim({"market_identity"})
    stopped = threading.Event()
    original = handlers.fenced
    observed_lease = []
    def stop_at_write(job, **kwargs):
        if kwargs.get("business_write"):
            with session() as s:
                observed_lease.append(s.get(Job, job.id).lease_until)
            stopped.set()
        return original(job, **kwargs)
    monkeypatch.setattr(handlers, "fenced", stop_at_write)
    class Completed:
        def run(self, *args):
            return {"ok": True, "data": {"symbol": "SYNTH", "currency": "USD"}}
    handlers.execute_business(job, stopped.is_set, runner=Completed())
    with session() as s:
        current = s.get(Job, job.id)
        assert current.status == "RUNNING" and not current.result
        assert current.lease_until == observed_lease[0]
        assert not s.scalar(select(SourceObject.sha256).limit(1))


def test_batch_error_visible_when_scope_error_projection_is_locked(monkeypatch):
    created = batches.create_collection(collection(tickers=["FREE", "SCOPELOCK"]))["batch_id"]

    def blocked(s, scope, batch, *args):
        # Planning skips a held scope; a statement that waits for it times out.
        s.execute(select(RequestScope.id).where(RequestScope.batch_id == batch.id)
                  .with_for_update())

    monkeypatch.setattr(planner, "_plan_scope", blocked)
    with session() as holder, holder.begin():
        scope = holder.scalar(select(RequestScope).where(
            RequestScope.batch_id == created, RequestScope.symbol == "SCOPELOCK").with_for_update())
        planner.plan_tick()
        with session() as s:
            failed = s.get(Batch, created)
            assert failed.planning_error["sqlstate"] == "55P03"
            assert not s.get(RequestScope, scope.id).checkpoint.get("planning_conflict")
            # API projection falls back to durable batch metadata even when
            # another scope writer prevented its optional checkpoint copy.
            progress = batch_views.batch_view(s, failed)["items"][0]["progress"]
            assert progress["planning_error"]["sqlstate"] == "55P03"
            assert progress["retry_at"] == failed.planning_retry_at.isoformat()
