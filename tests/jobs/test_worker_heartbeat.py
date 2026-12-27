"""Coordinator liveness stays independent of blocking work and shared DB capacity."""
import contextlib
import os
import subprocess
import sys
import time
import uuid

import pytest
from iirp.db import session
from iirp.jobs import ownership
from iirp.jobs.job_views import worker_view
from iirp.jobs.ownership import OwnershipLost, WorkerOwnership
from iirp.models import WorkerHeartbeat, now
from sqlalchemy import select, text

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database
from tests.jobs.test_phase1_worker import isolated_connection, wait_for_coordinator

__all__ = ["lifecycle_database", "clean_lifecycle"]


def test_heartbeat_survives_pool_exhaustion_and_stops_after_ownership_loss():
    identifier = str(uuid.uuid4())
    with isolated_connection() as observer, WorkerOwnership(worker_id=identifier) as owner, contextlib.ExitStack() as held:
        # Owner and observer hold two of the pool's seven available connections.
        for _ in range(5):
            held.enter_context(isolated_connection())
        def last_seen():
            value = observer.scalar(select(WorkerHeartbeat.last_seen).where(WorkerHeartbeat.id == identifier))
            observer.commit()
            return value
        initial = last_seen()
        assert initial is not None
        deadline = time.monotonic() + 4
        while last_seen() <= initial and time.monotonic() < deadline:
            time.sleep(0.05)
        assert last_seen() > initial
        assert observer.scalar(text("SELECT pg_terminate_backend(:pid)"), {"pid": owner.pid})
        observer.commit()
        assert owner.lost.wait(5)
        stopped_at = last_seen()
        time.sleep(0.75)
        assert last_seen() == stopped_at
        with pytest.raises(OwnershipLost):
            owner.require()


def test_initial_heartbeat_failure_releases_singleton_connection(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("synthetic heartbeat failure")
    with monkeypatch.context() as patch:
        patch.setattr(ownership, "heartbeat", fail)
        with pytest.raises(RuntimeError, match="synthetic heartbeat failure"), WorkerOwnership(worker_id=str(uuid.uuid4())):
            pass
    with WorkerOwnership(worker_id=str(uuid.uuid4())) as replacement:
        replacement.require()


def test_duplicate_coordinator_cannot_publish_liveness():
    rejected = str(uuid.uuid4())
    with WorkerOwnership(worker_id=str(uuid.uuid4())):
        with pytest.raises(RuntimeError, match="already has an IIRP worker"), WorkerOwnership(worker_id=rejected):
            pass
        with session() as s:
            assert s.get(WorkerHeartbeat, rejected) is None


@pytest.mark.parametrize("phase", ["startup", "planner", "scheduler", "extension"])
def test_real_coordinator_heartbeats_while_callback_blocks(tmp_path, phase):
    marker, release = tmp_path / "blocked", tmp_path / "release"
    # No source, task or filesystem maintenance runs. Real main(), singleton
    # verification and heartbeat publication run against the disposable database.
    script = """
import sys,time
from pathlib import Path
from iirp import extensions
from iirp.jobs import auto_update,planner,schedule,worker
from iirp.storage import maintenance
phase,marker,release=sys.argv[1],Path(sys.argv[2]),Path(sys.argv[3])
def blocked(*args,**kwargs):
    marker.touch()
    while not release.exists():
        time.sleep(0.05)
extensions.startup = blocked if phase=='startup' else lambda: None
auto_update.ensure_fresh = lambda *a,**k: None
planner.plan_tick = blocked if phase=='planner' else lambda *a,**k: None
schedule.schedule_tick = blocked if phase=='scheduler' else lambda: None
extensions.WorkerTicks.run = blocked if phase=='extension' else lambda self: None
maintenance.operational_log_tick = lambda: None
worker.housekeeping = lambda: None
worker.main()
"""
    output = tmp_path / "worker.txt"
    with output.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", script, phase, str(marker), str(release)],
            stdout=log, stderr=log, env={**os.environ, "IIRP_RUNTIME_DIR": str(tmp_path)})
        try:
            wait_for_coordinator(proc, output, marker.exists)
            with session() as s:
                first = worker_view(s)
            assert first["online"]
            # The planner remains blocked longer than the unchanged 15-second
            # health cutoff. Other entry points must also publish repeatedly.
            duration = 16 if phase == "planner" else 1.5
            deadline = time.monotonic() + duration
            publications = set()
            while time.monotonic() < deadline or len(publications) < 2:
                assert proc.poll() is None, output.read_text()
                # Age is taken from before the query: a slow test process must
                # not count against the coordinator's publication interval.
                asked = now()
                with session() as s:
                    current = worker_view(s)
                assert current["online"]
                assert (asked - current["last_seen"]).total_seconds() < 2
                publications.add(current["last_seen"])
                time.sleep(0.1)
            assert len(publications) >= 2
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
