"""A late ownership check pauses the coordinator; a loss or a 20-second gap stops it."""
import logging
import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from iirp import incidents
from iirp.db import session
from iirp.jobs import ownership
from iirp.jobs.ownership import LOCK_KEY, OwnershipLost, OwnershipUnverified, WorkerOwnership
from iirp.models import Job, WorkerHeartbeat
from sqlalchemy import select, text

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database
from tests.jobs.test_phase1_worker import isolated_connection, wait_for_coordinator

__all__ = ["lifecycle_database", "clean_lifecycle"]


def wait_for(condition, seconds):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


def delay_next_check(owner, monkeypatch, seconds):
    """The next check waits on the owner's own session, as behind database I/O."""
    started, original = threading.Event(), owner._owns_lock
    def slow():
        if not started.is_set():
            started.set()
            owner.connection.execute(text("SELECT pg_sleep(:s)"), {"s": seconds})
        return original()
    monkeypatch.setattr(owner, "_owns_lock", slow)
    return started


def fail_checks(owner, monkeypatch, seconds=None):
    """Checks fail with a statement error, which leaves the session and its lock in place."""
    until = time.monotonic() + seconds if seconds else None
    original = owner._owns_lock
    def broken():
        if until is None or time.monotonic() < until:
            owner.connection.execute(text("SELECT 1/0"))
        return original()
    monkeypatch.setattr(owner, "_owns_lock", broken)


def retries(caplog):
    return caplog.text.count("worker ownership check failed; retrying")


def last_seen(observer, identifier):
    row = select(WorkerHeartbeat.last_seen).where(WorkerHeartbeat.id == identifier)
    value = observer.scalar(row)
    observer.commit()
    return value


def test_late_check_pauses_claims_without_stopping_work(monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    identifier = str(uuid.uuid4())
    with isolated_connection() as observer, WorkerOwnership(worker_id=identifier) as owner:
        started = delay_next_check(owner, monkeypatch, 3)
        assert started.wait(2)
        assert wait_for(lambda: not owner.verified(), 3)
        # Past the unchanged 2-second deadline: no new claims, but running work goes on.
        assert not owner.stopping()
        with pytest.raises(OwnershipUnverified):
            owner.require()
        owner.require(fresh=False)
        assert wait_for(owner.verified, 5)
        assert not owner.lost.is_set()
        owner.require()
        before = last_seen(observer, identifier)
        assert wait_for(lambda: last_seen(observer, identifier) > before, 3)
    assert "worker ownership check overdue" in caplog.text


def test_heartbeat_lock_timeout_retries_without_losing_ownership(caplog):
    caplog.set_level(logging.WARNING)
    identifier = str(uuid.uuid4())
    with isolated_connection() as observer, WorkerOwnership(worker_id=identifier) as owner:
        # The heartbeat upsert waits on this row lock until its lock timeout.
        observer.execute(text("SELECT 1 FROM worker_heartbeat WHERE id = :id FOR UPDATE"),
                         {"id": identifier})
        assert wait_for(lambda: "LockNotAvailable" in caplog.text, 5)
        # Checks still complete, so a failing heartbeat write alone never stops work.
        time.sleep(2.5)
        assert not owner.stopping()
        observer.commit()
        before = last_seen(observer, identifier)
        assert wait_for(lambda: last_seen(observer, identifier) > before, 3)
        assert not owner.lost.is_set()
        owner.require()
    # One line names the failing step; the repeated attempts are counted, not logged.
    assert retries(caplog) == 1
    assert "stage=heartbeat type=LockNotAvailable" in caplog.text
    assert "worker ownership check recovered" in caplog.text


def test_lock_loss_during_late_check_stops_at_once(monkeypatch):
    with isolated_connection() as killer, WorkerOwnership() as owner:
        started = delay_next_check(owner, monkeypatch, 3)
        assert started.wait(2)
        assert killer.scalar(text("SELECT pg_terminate_backend(:pid)"), {"pid": owner.pid})
        killer.commit()
        # The disconnect ends the late check before its deadline.
        assert owner.lost.wait(1.5)
        assert owner.stopping()
        with pytest.raises(OwnershipLost):
            owner.require(fresh=False)


def test_released_lock_on_a_live_session_is_a_loss(monkeypatch):
    with WorkerOwnership() as owner:
        original = owner._owns_lock
        def released():
            owner.connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})
            return original()
        monkeypatch.setattr(owner, "_owns_lock", released)
        assert owner.lost.wait(2)
        assert owner.stopping()
    # Counted once for the system health check.
    assert incidents.count("ownership_losses")["count"] == 1


@pytest.mark.parametrize("stall", ["check", "heartbeat"])
def test_real_coordinator_keeps_running_work_through_a_late_check(tmp_path, stall):
    from iirp.jobs.queue import create_job
    job, _ = create_job("fixture_check", {"test": "late-ownership-" + stall})
    marker = tmp_path / "slow"
    # The real main loop, claim, fixture job and singleton monitor run; only
    # planning and scheduling are disabled. One check or heartbeat write waits
    # on the owner's session past the deadline, as behind backup I/O.
    script = """
import sys
from pathlib import Path
from sqlalchemy import text
from iirp.jobs import auto_update, ownership, planner, schedule, worker
from iirp.storage import maintenance
stall, marker, slowed = sys.argv[1], Path(sys.argv[2]), []
def delay(connection):
    if marker.exists() and not slowed:
        slowed.append(True)
        connection.execute(text("SELECT pg_sleep(3)"))
check, publish = ownership.WorkerOwnership._owns_lock, ownership.heartbeat
def late_check(self):
    delay(self.connection)
    return check(self)
def late_heartbeat(worker_id, *, connection, seen=None):
    delay(connection)
    return publish(worker_id, connection=connection, seen=seen)
if stall == "check":
    ownership.WorkerOwnership._owns_lock = late_check
else:
    ownership.heartbeat = late_heartbeat
auto_update.ensure_fresh = lambda *a, **k: None
planner.plan_tick = lambda *a, **k: None
schedule.schedule_tick = lambda *a, **k: None
maintenance.operational_log_tick = lambda *a, **k: None
worker.housekeeping = lambda: None
worker.main()
"""
    output = tmp_path / "coordinator.txt"
    def status():
        with session() as s:
            return s.get(Job, job.id).status
    with output.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", script, stall, str(marker)],
                                stdout=log, stderr=log,
                                env={**os.environ, "IIRP_RUNTIME_DIR": str(tmp_path)})
        try:
            wait_for_coordinator(proc, output, lambda: status() == "RUNNING")
            marker.touch()
            # The fixture checks stopping() every 0.25 s for about 8 seconds.
            assert wait_for(lambda: status() != "RUNNING" or proc.poll() is not None, 20)
            assert status() == "SUCCEEDED", output.read_text()
            assert proc.poll() is None, output.read_text()
            events = (tmp_path / "logs" / "worker-events.log").read_text()
            assert "ownership lost" not in events
            # A late check is logged when it completes; a late heartbeat delays the next check.
            assert "worker ownership check overdue" in events
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)


def test_sustained_check_failure_stops_work_as_a_loss(monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    with WorkerOwnership(max_unverified=4) as owner:
        fail_checks(owner, monkeypatch)
        assert wait_for(lambda: not owner.verified(), 3)
        # Past the 2-second deadline only claims pause.
        assert not owner.stopping()
        assert owner.lost.wait(4)
        assert owner.stopping()
        with pytest.raises(OwnershipLost):
            owner.require(fresh=False)
    assert retries(caplog) == 1
    assert "worker ownership unverified" in caplog.text
    assert "stage=check last_failure=check" in caplog.text


def test_brief_check_failures_recover_without_stopping(monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    with WorkerOwnership(max_unverified=5) as owner:
        fail_checks(owner, monkeypatch, seconds=3)
        assert wait_for(lambda: not owner.verified(), 3)
        assert wait_for(owner.verified, 4)
        assert not owner.lost.is_set()
        owner.require()
    assert retries(caplog) == 1
    assert caplog.text.count("worker ownership check recovered") == 1
    assert "last_failure=check" in caplog.text
    assert "worker ownership unverified" not in caplog.text


def test_repeated_check_failure_logs_at_most_once_per_interval(monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    monkeypatch.setattr(ownership, "RETRY_LOG_SECONDS", 1.0)
    with WorkerOwnership(max_unverified=60) as owner:
        fail_checks(owner, monkeypatch)
        time.sleep(3.2)
        attempts = owner.failures
        assert not owner.lost.is_set()
    assert attempts >= 8
    assert 2 <= retries(caplog) <= 4


def test_check_that_never_returns_stops_work_from_other_threads(monkeypatch, caplog):
    # A half-open connection: the monitor waits forever and cannot notice anything.
    caplog.set_level(logging.WARNING)
    entered, release = threading.Event(), threading.Event()
    with WorkerOwnership(max_unverified=2.5) as owner:
        def hung():
            entered.set()
            release.wait(30)
            return True
        monkeypatch.setattr(owner, "_owns_lock", hung)
        try:
            assert entered.wait(2)
            assert not owner.lost.is_set()
            assert wait_for(owner.stopping, 4)
            with pytest.raises(OwnershipLost):
                owner.require(fresh=False)
        finally:
            release.set()
    assert "worker ownership unverified" in caplog.text
    # The late monitor raising afterwards does not count the same loss again.
    assert incidents.count("ownership_losses")["count"] == 1
    assert "stage=check last_failure=None" in caplog.text


def test_heartbeat_commits_asynchronously_only_inside_its_transaction():
    with WorkerOwnership(interval=60, worker_id=str(uuid.uuid4())) as owner:
        # The test server runs with synchronous_commit off; restore the default here.
        owner.connection.execute(text("SET synchronous_commit = on"))
        owner.connection.commit()
        owner.heartbeat_at = 0.0
        owner._heartbeat()
        inside = owner.connection.scalar(text("SHOW synchronous_commit"))
        owner.connection.commit()
        after = owner.connection.scalar(text("SHOW synchronous_commit"))
        owner.connection.commit()
        assert (inside, after) == ("off", "on")


def test_real_coordinator_exits_after_sustained_check_failure(tmp_path):
    from iirp.jobs.queue import create_job
    running, _ = create_job("fixture_check", {"test": "failing-ownership-running"})
    # The real main loop, claim, fixture job and singleton monitor run with a
    # shorter limit; every check fails once the marker exists.
    script = """
import functools, sys
from pathlib import Path
from sqlalchemy import text
from iirp.jobs import auto_update, ownership, planner, schedule, worker
from iirp.storage import maintenance
marker = Path(sys.argv[1])
check = ownership.WorkerOwnership._owns_lock
def failing_check(self):
    if marker.exists():
        self.connection.execute(text("SELECT 1/0"))
    return check(self)
ownership.WorkerOwnership._owns_lock = failing_check
worker.WorkerOwnership = functools.partial(ownership.WorkerOwnership, max_unverified=4)
auto_update.ensure_fresh = lambda *a, **k: None
planner.plan_tick = lambda *a, **k: None
schedule.schedule_tick = lambda *a, **k: None
maintenance.operational_log_tick = lambda *a, **k: None
worker.housekeeping = lambda: None
worker.main()
"""
    marker = tmp_path / "failing"
    output = tmp_path / "coordinator.txt"
    def status(job):
        with session() as s:
            return s.get(Job, job.id).status
    with output.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", script, str(marker)],
                                stdout=log, stderr=log,
                                env={**os.environ, "IIRP_RUNTIME_DIR": str(tmp_path)})
        try:
            wait_for_coordinator(proc, output, lambda: status(running) == "RUNNING")
            marker.touch()
            failing = time.monotonic()
            queued, _ = create_job("fixture_check", {"test": "failing-ownership-queued"})
            # Exits with an error, so Docker restarts it, after about 4 seconds.
            assert proc.wait(timeout=12) != 0, output.read_text()
            assert time.monotonic() - failing >= 3.5
            assert status(running) == "RUNNING"  # Its durable lease awaits recovery.
            assert status(queued) == "QUEUED"  # Nothing was claimed while unverified.
            events = (tmp_path / "logs" / "worker-events.log").read_text()
            assert events.count("worker ownership check failed; retrying") == 1
            assert "worker ownership unverified" in events
            assert "OwnershipLost" in output.read_text()
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)


def stall_records(caplog, kind):
    return [r.getMessage() for r in caplog.records
            if r.getMessage().startswith(f"worker {kind} stalled")]


def test_stalled_check_records_stacks_backend_and_pressure_once(monkeypatch, caplog, tmp_path):
    caplog.set_level(logging.WARNING)
    for name in ("io", "cpu"):
        (tmp_path / name).write_text(f"some avg10=1.{len(name)}0 avg60=0.00 total=7\n"
                                     "full avg10=0.00 avg60=0.00 total=3\n")
    monkeypatch.setattr(ownership, "PRESSURE", {name: tmp_path / name for name in ("io", "cpu")})
    monkeypatch.setattr(ownership, "cgroup_memory", lambda: "current=812M,swap=230M,max=6730")
    monkeypatch.setattr(ownership, "process_memory", lambda: "rss=905M,swap=155M")
    with WorkerOwnership(stall_evidence=1.0) as owner:
        started = delay_next_check(owner, monkeypatch, 4)
        assert started.wait(2)
        assert wait_for(lambda: stall_records(caplog, "check"), 4)
        # The watcher keeps waking during the same stall and after it ends.
        assert wait_for(lambda: owner.verified(), 5)
        time.sleep(2.5)
        assert not owner.lost.is_set()
    [record] = stall_records(caplog, "check")
    assert "ended=False stage=check" in record
    # The monitor's own backend, still inside the late check.
    assert "monitor_backend=state=active wait=Timeout:PgSleep blocked_by=[]" in record
    assert "query=SELECT pg_sleep" in record
    assert "pressure=io=avg10=1.20 avg60=0.00 total=7 cpu=avg10=1.30 avg60=0.00 total=7" in record
    assert "cgroup_memory=current=812M,swap=230M,max=6730 process_memory=rss=905M,swap=155M" in record
    # Every thread's stack, with the stalled monitor named.
    assert "=worker-ownership" in record and "in _monitor" in record
    assert "in _watch" in record and "in test_stalled_check_records" in record


def test_stall_evidence_records_each_stall_once_within_an_hourly_cap(monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    monkeypatch.setattr(ownership, "EVIDENCE_PER_HOUR", 2)
    monkeypatch.setattr(ownership, "PRESSURE", {"io": Path("/nonexistent/io")})
    with WorkerOwnership(round_evidence=timedelta(seconds=1)) as owner:
        # A main loop that stopped completing rounds is recorded the same way.
        owner.progress_at -= timedelta(seconds=5)
        assert wait_for(lambda: stall_records(caplog, "round"), 3)
        time.sleep(1.5)
        assert len(stall_records(caplog, "round")) == 1
        assert "pressure=io=unavailable" in stall_records(caplog, "round")[0]
        for since in (1.0, 1.0, 2.0, 3.0):
            owner._record("check", since, 12.0, 0.0, ended=True)
    assert len(stall_records(caplog, "check")) == 2
    assert "ended=True" in stall_records(caplog, "check")[0]


class WatcherWaits(threading.Event):
    """The ``closed`` event, counting how often the stall watcher has started a rest."""

    def __init__(self):
        super().__init__()
        self.watcher = 0

    def wait(self, timeout=None):
        if threading.current_thread().name == "worker-stall-watch":
            self.watcher += 1
        return super().wait(timeout)


def test_check_that_ended_while_the_watcher_was_held_is_recorded_after(monkeypatch, caplog):
    # Each step waits for the event it needs, not for a time: recording evidence opens a
    # connection and writes the stacks to a file, and on a loaded host either can take
    # seconds. The time limits below only end a test that would otherwise hang.
    caplog.set_level(logging.WARNING)
    held, release, original = threading.Event(), threading.Event(), ownership.backend_activity
    def slow_activity(pid):
        if not held.is_set():
            held.set()
            release.wait(60)
        return original(pid)
    monkeypatch.setattr(ownership, "backend_activity", slow_activity)
    owner = WorkerOwnership(stall_evidence=1.0, round_evidence=timedelta(seconds=1))
    owner.closed = waits = WatcherWaits()
    try:
        with owner:
            # The watcher is busy recording a round stall while the check stalls and ends.
            owner.progress_at -= timedelta(seconds=5)
            assert held.wait(30)
            started = delay_next_check(owner, monkeypatch, 2)
            assert started.wait(30)
            assert wait_for(lambda: owner.missed_stall is not None, 30)
            rests = waits.watcher
            release.set()
            # The watcher finishes the round record, rests, then records the missed check
            # stall in the next pass, before its next rest.
            assert wait_for(lambda: waits.watcher >= rests + 2, 60)
            assert stall_records(caplog, "check")
    finally:
        release.set()
    [record] = stall_records(caplog, "check")
    assert "ended=True" in record and "=worker-ownership" in record
