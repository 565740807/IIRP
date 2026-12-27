"""Core schedules fail alone, and a stuck or failing coordinator loop is reported."""
import logging
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta

import pytest
from freezegun import freeze_time
from iirp.analysis.calendar import ET
from iirp.api import health
from iirp.db import session
from iirp.jobs import batches, isolation, planner, queue, schedule
from iirp.jobs.batches import defaults
from iirp.jobs.ownership import progress_id
from iirp.jobs.queue import claim, heartbeat
from iirp.models import Batch, CollectionStrategy, Job, Policy, WorkerHeartbeat, now
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database, seed_security
from tests.jobs.test_phase1_worker import wait_for_coordinator

__all__ = ["lifecycle_database", "clean_lifecycle"]

TUESDAY = datetime(2026, 10, 20, 11, tzinfo=ET)


@pytest.fixture
def frozen():
    """Freeze wall time so model defaults and the history window share the test clock."""
    with freeze_time(TUESDAY) as clock:
        yield clock


def _due(instant):
    with session() as s, s.begin():
        defaults(s)
        s.get(CollectionStrategy, "market").enabled = False
        sec = s.get(CollectionStrategy, "sec")
        # A malformed saved cursor: the daily-index reconciliation cannot read it.
        sec.options = {**sec.options, "sec_daily_checked_through": "2026-10-20"}
        sec.next_run_at = instant - timedelta(minutes=1)
        backup = s.get(CollectionStrategy, "backup")
        backup.enabled, backup.next_run_at = True, instant - timedelta(days=8)


def _kinds():
    with session() as s:
        return dict(s.execute(select(Batch.kind, func.count()).group_by(Batch.kind)).all())


def test_failing_sec_schedule_backs_off_while_other_schedules_run(frozen, monkeypatch, caplog):
    instant = TUESDAY
    monkeypatch.setattr("iirp.jobs.auto_update.sec_configured", lambda: True)
    monkeypatch.setattr(schedule, "sec_configured", lambda: True)
    _due(instant)
    with caplog.at_level(logging.ERROR):
        schedule.schedule_tick()
    # The backup still runs; the SEC step rolled back as a unit (no latest round either).
    assert _kinds() == {"maintenance": 1}
    with session() as s:
        sec = s.get(CollectionStrategy, "sec")
        assert sec.options["sec_daily_checked_through"] == "2026-10-20"
        assert sec.last_run_at is None
        assert sec.next_run_at == instant + timedelta(seconds=30)
        assert s.get(CollectionStrategy, "backup").last_run_at == instant
    assert "step=policy:sec code=schedule.failed type=ValueError failures=1" in caplog.text
    caplog.clear()
    # Not due again within the backoff, then retried with a doubled delay.
    frozen.move_to(instant + timedelta(seconds=10))
    schedule.schedule_tick()
    assert isolation.FAILURES["policy:sec"].failures == 1 and not caplog.text
    retried = instant + timedelta(seconds=31)
    frozen.move_to(retried)
    isolation.FAILURES["policy:sec"].retry_at = 0  # Open the in-process gate directly.
    schedule.schedule_tick()
    assert isolation.FAILURES["policy:sec"].failures == 2
    with session() as s:
        assert s.get(CollectionStrategy, "sec").next_run_at == retried + timedelta(seconds=60)
    # Once the state is readable again the schedule resumes and the backoff clears.
    with session() as s, s.begin():
        sec = s.get(CollectionStrategy, "sec")
        sec.options = {key: value for key, value in sec.options.items()
                       if key != "sec_daily_checked_through"}
        sec.next_run_at = retried
    isolation.FAILURES["policy:sec"].retry_at = 0
    schedule.schedule_tick()
    assert "policy:sec" not in isolation.FAILURES
    with session() as s:
        assert s.get(CollectionStrategy, "sec").last_run_at == retried
    assert "sec_history" in _kinds()


def test_failing_core_step_does_not_stop_the_others(monkeypatch, caplog):
    instant = datetime(2026, 10, 20, 11, tzinfo=ET)
    monkeypatch.setattr(schedule, "now", lambda: instant)
    attempts = []

    def broken(s):
        attempts.append(1)
        raise RuntimeError("synthetic")

    monkeypatch.setattr(schedule, "_long_prices", broken)
    _due(instant)
    with session() as s, s.begin():
        s.get(CollectionStrategy, "sec").enabled = False
    with caplog.at_level(logging.ERROR):
        schedule.schedule_tick()
        schedule.schedule_tick()
    assert attempts == [1]
    assert caplog.text.count("schedule step failed step=long_prices") == 1
    assert _kinds() == {"maintenance": 1}


def _broken(attempts):
    def broken(*args, **kwargs):
        attempts.append(1)
        raise RuntimeError("synthetic")
    return broken


def test_failing_planning_defaults_back_off_while_planning_continues(monkeypatch, caplog):
    attempts = []
    monkeypatch.setattr(planner, "defaults", _broken(attempts))
    seed_security("^VIX")
    created = batches.create_collection(
        {"kind": "market_quotes", "request_id": str(uuid.uuid4()), "tickers": ["^VIX"]})
    with caplog.at_level(logging.ERROR):
        planner.plan_tick()
        planner.plan_tick()
    assert attempts == [1]
    assert caplog.text.count("schedule step failed step=planning_defaults") == 1
    # The batch was still planned in the same round.
    job = claim({"market_quote"})
    assert job and job.target["symbol"] == "^VIX"
    with session() as s:
        assert s.get(Batch, created["batch_id"]).status == "RUNNING"


def test_failing_probe_policy_backs_off_and_rolls_back_alone(monkeypatch, caplog):
    attempts = []
    with session() as s, s.begin():
        policy = s.get(Policy, 1)
        policy.sec_enabled, policy.next_run_at = True, None
    original = queue.enqueue

    def failing_enqueue(s, *args, **kwargs):
        original(s, *args, **kwargs)
        _broken(attempts)()

    monkeypatch.setattr(queue, "enqueue", failing_enqueue)
    with caplog.at_level(logging.ERROR):
        queue.tick()
        queue.tick()
    assert attempts == [1]
    assert caplog.text.count("schedule step failed step=probe_policy") == 1
    with session() as s:
        # The probe job written before the failure rolled back with the step.
        assert s.get(Policy, 1).next_run_at is None
        assert not s.scalar(select(func.count()).select_from(Job))
    isolation.reset()
    monkeypatch.setattr(queue, "enqueue", original)
    queue.tick()
    with session() as s:
        assert s.get(Policy, 1).next_run_at is not None
        assert s.scalar(select(func.count()).select_from(Job)) == 1


def test_an_earlier_pending_write_is_not_charged_to_the_next_step():
    calls = []
    with session() as s, s.begin():
        defaults(s)
    with pytest.raises(IntegrityError), session() as s, s.begin():
        # A pending write left by an earlier step of the same transaction.
        s.add(CollectionStrategy(key="sec", enabled=True, version=1, options={}))
        isolation.isolated(s, "next", lambda s: calls.append(1))
    assert calls == [] and "next" not in isolation.FAILURES


def _record(worker_id, seen, progress=None):
    with session() as s, s.begin():
        heartbeat(worker_id, connection=s.connection(), seen=seen)
        if progress is not None:
            heartbeat(progress_id(worker_id), connection=s.connection(), seen=progress)


def _keys():
    return {group["key"]: group for group in health.health()["groups"]}


def test_health_reports_a_stalled_loop_without_false_alarms():
    with session() as s, s.begin():
        s.execute(text("DELETE FROM worker_heartbeat"))
    worker = str(uuid.uuid4())
    _record(worker, now(), now() - timedelta(seconds=30))
    assert "coordinator_stalled" not in _keys()
    _record(worker, now(), now() - timedelta(seconds=61))
    stalled = _keys()["coordinator_stalled"]
    assert stalled["severity"] == "critical" and "worker_offline" not in _keys()
    # A newer worker that does not publish progress is not judged by an older row.
    _record(str(uuid.uuid4()), now() + timedelta(seconds=1))
    assert "coordinator_stalled" not in _keys()
    # An offline worker is reported as offline, not as stalled.
    with session() as s, s.begin():
        s.execute(text("DELETE FROM worker_heartbeat"))
    _record(worker, now() - timedelta(minutes=5), now() - timedelta(minutes=5))
    assert "worker_offline" in _keys() and "coordinator_stalled" not in _keys()


def _rows():
    with session() as s:
        rows = dict(s.execute(select(WorkerHeartbeat.id, WorkerHeartbeat.last_seen)).all())
    beat = max((key for key in rows if not key.endswith(":loop")), key=rows.get, default=None)
    return (rows[beat], rows.get(progress_id(beat))) if beat else (None, None)


@pytest.mark.parametrize("failure", ["block", "raise"])
def test_real_coordinator_publishes_progress_and_stops_when_its_loop_does(
        tmp_path, monkeypatch, failure):
    marker, gate, release = tmp_path / "blocked", tmp_path / "gate", tmp_path / "release"
    # No source, task or filesystem maintenance runs; the planner misbehaves on request.
    script = """
import sys,time
from pathlib import Path
from iirp import extensions
from iirp.jobs import auto_update,planner,schedule,worker
from iirp.storage import maintenance
failure,marker,gate,release=sys.argv[1],Path(sys.argv[2]),Path(sys.argv[3]),Path(sys.argv[4])
def plan(*args,**kwargs):
    if not gate.exists() or release.exists():
        return
    marker.touch()
    if failure=='raise':
        raise RuntimeError('synthetic planner failure')
    while not release.exists():
        time.sleep(0.05)
auto_update.ensure_fresh = lambda *a,**k: None
planner.plan_tick = plan
schedule.schedule_tick = lambda: None
extensions.WorkerTicks.run = lambda self: None
maintenance.operational_log_tick = lambda: None
worker.housekeeping = lambda: None
worker.main()
"""
    with session() as s, s.begin():
        s.execute(text("DELETE FROM worker_heartbeat"))
    monkeypatch.setattr(health, "LOOP_STALE", timedelta(seconds=1.5))
    output = tmp_path / "worker.txt"
    with output.open("w") as log:
        args = [sys.executable, "-c", script, failure, str(marker), str(gate), str(release)]
        proc = subprocess.Popen(args, stdout=log, stderr=log,
                                env={**os.environ, "IIRP_RUNTIME_DIR": str(tmp_path)})
        try:
            # Wait for conditions, with generous limits; nothing counts events in a time window.
            def wait(condition, seconds=20):
                deadline = time.monotonic() + seconds
                while not condition():
                    assert proc.poll() is None, output.read_text()
                    assert time.monotonic() < deadline, output.read_text()
                    time.sleep(0.05)

            def distinct(column, count):
                seen = set()
                return lambda: seen.add(_rows()[column]) or len(seen - {None}) >= count
            # Healthy loop: progress keeps advancing and is never reported.
            wait_for_coordinator(proc, output, distinct(1, 3))
            assert "coordinator_stalled" not in _keys()
            gate.touch()
            wait(marker.exists)
            # Two later heartbeats: the last completed round has been published.
            wait(distinct(0, 3))
            frozen = _rows()[1]
            # Liveness continues while the loop's progress stands still.
            wait(distinct(0, 4))
            assert _rows()[1] == frozen
            wait(lambda: "coordinator_stalled" in _keys())
            assert _keys()["coordinator_stalled"]["severity"] == "critical"
            assert _rows()[1] == frozen
            release.touch()
            wait(lambda: "coordinator_stalled" not in _keys())
        finally:
            release.touch()
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=8)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
    if failure == "raise":
        events = (tmp_path / "logs/worker-events.log").read_text()
        assert "worker loop failed type=RuntimeError" in events
