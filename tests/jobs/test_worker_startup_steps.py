"""A startup step that times out is logged and retried; the worker still starts."""
import logging
import os
import subprocess
import sys
import time

import psycopg
from iirp.db import session
from iirp.jobs import startup_steps
from iirp.jobs.startup_steps import StartupSteps
from iirp.jobs.timing import StepTimes
from iirp.models import Job
from sqlalchemy.exc import OperationalError

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database
from tests.jobs.test_phase1_worker import wait_for_coordinator

__all__ = ["lifecycle_database", "clean_lifecycle"]


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def timed_out():
    return OperationalError("SELECT DISTINCT ON (group_key) id FROM feed_group_revision", {},
                            psycopg.errors.QueryCanceled("canceling statement due to statement timeout"))


def test_failed_step_waits_then_retries_until_it_succeeds_once(caplog):
    caplog.set_level(logging.INFO)
    clock, calls = Clock(), []
    unavailable = OperationalError("SELECT 1", {}, psycopg.OperationalError("connection refused"))
    outcomes = [timed_out(), unavailable, None]

    def step():
        calls.append(clock())
        if outcome := outcomes.pop(0):
            raise outcome

    steps = StartupSteps(StepTimes(), clock=clock)
    assert steps.run("feed_index", step) is False
    assert "feed_index" in steps.pending
    clock.now += startup_steps.FIRST - 1
    steps.retry()
    assert len(calls) == 1
    clock.now += 1
    steps.retry()
    assert len(calls) == 2
    # The wait doubles after a second failure in a row.
    clock.now += startup_steps.FIRST
    steps.retry()
    assert len(calls) == 2
    clock.now += startup_steps.FIRST
    steps.retry()
    assert len(calls) == 3 and steps.pending == {}
    clock.now += startup_steps.LIMIT
    steps.retry()
    assert len(calls) == 3
    failures = [r.getMessage() for r in caplog.records if "startup step failed" in r.getMessage()]
    assert len(failures) == 2
    assert "step=feed_index" in failures[0] and "sqlstate=57014" in failures[0]
    assert "retry_seconds=60" in failures[0] and "retry_seconds=120" in failures[1]
    # Database errors log one line, without a traceback.
    assert not any(r.exc_info for r in caplog.records if "startup step failed" in r.getMessage())
    assert "startup step done step=feed_index" in caplog.text and "attempt=3" in caplog.text


def test_step_without_retries_is_attempted_once(caplog):
    clock, calls = Clock(), []

    def step():
        calls.append(clock())
        raise timed_out()

    steps = StartupSteps(StepTimes(), clock=clock)
    assert steps.run("sec_lease", step, retries=False) is False
    clock.now += startup_steps.LIMIT
    steps.retry()
    assert len(calls) == 1 and steps.pending == {}
    assert "step=sec_lease" in caplog.text and "retry_seconds=None" in caplog.text


def test_successful_steps_log_nothing_and_leave_nothing_pending(caplog):
    caplog.set_level(logging.INFO)
    steps = StartupSteps(StepTimes())
    assert steps.run("extensions", lambda: None)
    assert steps.pending == {} and "startup step" not in caplog.text


def test_other_errors_keep_their_traceback(caplog):
    def step():
        raise ValueError("synthetic")

    steps = StartupSteps(StepTimes())
    assert steps.run("extensions", step) is False
    failed = [r for r in caplog.records if "startup step failed" in r.getMessage()]
    assert len(failed) == 1 and failed[0].exc_info is not None
    assert "type=ValueError" in failed[0].getMessage()


def test_waits_double_up_to_the_limit():
    assert [startup_steps.delay(count) for count in range(1, 7)] == [60, 120, 240, 480, 600, 600]


def test_real_coordinator_starts_past_a_timed_out_pointer_repair(tmp_path):
    from iirp.jobs.queue import create_job
    job, _ = create_job("fixture_check", {"test": "startup-step-timeout"})
    calls = tmp_path / "calls"
    # The real main loop, claim, fixture job and singleton monitor run; the first pointer
    # repair hits a real statement timeout, as from a cold disk.
    script = """
import sys
from pathlib import Path
from sqlalchemy import text
from iirp.insider import feed_index
from iirp.jobs import auto_update, planner, schedule, startup_steps, worker
from iirp.storage import maintenance
calls, repair = Path(sys.argv[1]), feed_index.reconcile
def cold_reconcile(s):
    with calls.open("a") as log:
        log.write("call\\n")
    if calls.read_text().count("call") == 1:
        s.execute(text("SET LOCAL statement_timeout = '20ms'"))
        s.execute(text("SELECT pg_sleep(1)"))
    return repair(s)
feed_index.reconcile = cold_reconcile
startup_steps.FIRST = 1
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

    def repairs():
        return calls.read_text().count("call") if calls.exists() else 0

    with output.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", script, str(calls)],
                                stdout=log, stderr=log,
                                env={**os.environ, "IIRP_RUNTIME_DIR": str(tmp_path)})
        try:
            wait_for_coordinator(proc, output,
                                 lambda: repairs() == 2 and status() in ("RUNNING", "SUCCEEDED"))
            # Succeeded once: no further repairs, and the worker keeps running.
            time.sleep(3)
            assert repairs() == 2, output.read_text()
            assert proc.poll() is None, output.read_text()
            events = (tmp_path / "logs" / "worker-events.log").read_text()
            assert events.count("startup step failed step=feed_index") == 1
            assert "sqlstate=57014" in events
            assert events.count("startup step done step=feed_index") == 1
            assert "coordinator started" in events
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)
