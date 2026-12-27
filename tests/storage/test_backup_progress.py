"""Advancing restore items survive the stall bound; quiet work and the total cap stop.

The parent's clock and child events are controlled independently of host load. Real
fences, journals, rollback and the job result still use an isolated PostgreSQL database.
"""

import json
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import psycopg
import pytest
from iirp.db import session
from iirp.messages import UserError, decode
from iirp.models import Job
from iirp.storage import maintenance

from tests.storage.test_maintenance_lifecycle import isolated, make_job  # noqa: F401


@pytest.fixture
def controlled_restore(isolated, monkeypatch):  # noqa: F811
    backup = isolated.backup
    stamp, elapsed = datetime.now(timezone.utc), [0.0]
    child = SimpleNamespace(pid=987654321, returncode=None)
    item = 'pg_restore:creating INDEX "public.controlled_0"'
    events, waits = [], []

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return stamp + timedelta(seconds=elapsed[0])

        @staticmethod
        def monotonic():
            return elapsed[0]

        @staticmethod
        def sleep(_seconds):
            elapsed[0] += 60
            waits.append(elapsed[0])
            if events:
                events.pop(0)()

    monkeypatch.setattr(backup, "time", Clock)
    monkeypatch.setattr(backup, "datetime", Clock)
    monkeypatch.setattr(maintenance, "time", Clock)
    monkeypatch.setattr(maintenance, "now", Clock.now)

    def start(command, *, stdout, **_kwargs):
        identifier = command[command.index("--operation") + 1]
        backup._OPERATION = {"id": identifier, "status": "RUNNING", "resources": [],
                             "source_database": isolated.database}
        backup.progress(item, force=True)
        child.stdout = stdout
        return child

    def wait(**_kwargs):
        child.returncode = -15

    def recover(*_args, **_kwargs):
        identifier = backup._OPERATION["id"]
        backup.cleanup_owned_operation(identifier)
        return SimpleNamespace(returncode=0)

    def finish():
        child.returncode = 0
        child.stdout.write(json.dumps({"restore_verified_at": Clock.now().isoformat(),
                                      "stage_seconds": backup.stage_seconds()}).encode())
        child.stdout.flush()

    def new_job():
        job = make_job()
        # These tests control the backup clock, not lease expiry under host load.
        with session() as s, s.begin():
            s.get(Job, job.id).lease_until = stamp + timedelta(days=1)
        return job

    child.poll, child.wait = lambda: child.returncode, wait
    monkeypatch.setattr(maintenance, "subprocess", SimpleNamespace(
        Popen=start, run=recover, TimeoutExpired=subprocess.TimeoutExpired))
    return SimpleNamespace(backup=backup, clock=Clock, item=item, events=events, finish=finish,
                           waits=waits, elapsed=elapsed, make_job=new_job)


def test_restore_longer_than_the_stall_bound_succeeds_while_its_items_advance(
        controlled_restore):
    run = controlled_restore
    for number in range(30):
        run.events.append(lambda n=number: run.backup.progress(
            f'pg_restore:creating INDEX "public.controlled_{n + 1}"', force=True))
    run.events.append(run.finish)
    job = run.make_job()
    assert maintenance.execute_maintenance(job) is True
    assert run.elapsed[0] > maintenance.BACKUP_STALL_SECONDS
    with session() as s:
        current = s.get(Job, job.id)
        assert current.status == "SUCCEEDED"
        assert current.result["restore_verified_at"]
        assert current.result["stage_seconds"]["pg_restore"] == 31 * 60


@pytest.mark.parametrize("bound", ["stalled", "time_limit"])
def test_a_restore_step_without_progress_fails_naming_the_step(controlled_restore, bound):
    run = controlled_restore
    if bound == "time_limit":
        # Even a continuously advancing child cannot extend the six-hour cap.
        run.events.extend([lambda: run.backup.progress(run.item, force=True)] * 400)
    job = run.make_job()
    with pytest.raises(UserError) as raised:
        maintenance.execute_maintenance(job)
    error = decode(str(raised.value))
    assert error["code"] == "maintenance.backup_" + bound
    assert error["params"]["stage"] == run.item
    limit = (maintenance.BACKUP_MAX_SECONDS if bound == "time_limit"
             else maintenance.BACKUP_STALL_SECONDS)
    assert run.elapsed[0] == limit + 60
    with session() as s:
        failure = s.get(Job, job.id).result["failure"]
    assert failure["stage"] == error["params"]["stage"]
    assert failure["operation"] == error["params"]["operation"]
    assert failure["stage_seconds"]["pg_restore"] == (limit + 60 if bound == "time_limit" else 0)
    journal = run.backup.settings().runtime_dir / "maintenance-operations"
    assert json.loads((journal / (failure["operation"] + ".json")).read_text())[
        "status"] == "ROLLED_BACK"


def test_server_progress_counts_a_running_copy(isolated):  # noqa: F811
    backup = isolated.backup
    done = threading.Event()

    def copy():
        with backup.connection() as conn, conn.cursor() as cursor:
            with cursor.copy("COPY (SELECT g, pg_sleep(0.002) FROM generate_series(1, 1500) g)"
                             " TO STDOUT") as rows:
                for _row in rows:
                    pass
        done.set()

    worker = threading.Thread(target=copy)
    worker.start()
    readings = []
    with backup.ServerProgress(isolated.database) as server:
        while not done.is_set():
            readings.append(server.read())
            time.sleep(0.3)
    worker.join()
    copied = [reading[0] for reading in readings if reading is not None]
    assert len(set(copied)) >= 3 and copied == sorted(copied)
    with backup.ServerProgress("iirp_v1_test_absent") as server:
        assert server.read() == (0, 0, 0, None)


@pytest.mark.parametrize("server_counts", [None, (5, 0, 0, "copy")])
def test_dump_bytes_advance_when_server_progress_is_unavailable(
        isolated, monkeypatch, server_counts):  # noqa: F811
    """No real timers or threads: a quiet item gets one additional output chunk, then stalls."""
    import io
    import queue
    from contextlib import nullcontext

    module, threads, records, turns = isolated.backup, [], [], [0]
    content = b"synthetic dump output"
    child = SimpleNamespace(stderr=io.BytesIO(b"pg_dump: dumping contents of table big\n"),
                            stdout=io.BytesIO(content), returncode=0,
                            poll=lambda: 0, wait=lambda: 0)

    class Thread:
        def __init__(self, target, **_kwargs):
            self.target = target
            threads.append(self)

        def start(self):
            if len(threads) == 1:
                self.target()

        def is_alive(self):
            return self is threads[0] and turns[0] < 4

        def join(self):
            pass

    class Lines(queue.Queue):
        def get(self, **_kwargs):
            turns[0] += 1
            if turns[0] == 2:
                # The copier reports actual bytes; it does not publish the journal itself.
                threads[1].target()
            if turns[0] > 1:
                raise queue.Empty
            return queue.Queue.get(self, block=False)

    monkeypatch.setattr(module, "threading", SimpleNamespace(Thread=Thread))
    monkeypatch.setattr(module, "queue", SimpleNamespace(Queue=Lines, Empty=queue.Empty))
    monkeypatch.setattr(module, "subprocess", SimpleNamespace(
        Popen=lambda *_a, **_k: child, PIPE=-1, DEVNULL=-3))
    monkeypatch.setattr(module, "ServerProgress", lambda _db, _restore=False: nullcontext(
        SimpleNamespace(read=lambda: None if turns[0] == 3 else server_counts)))
    monkeypatch.setattr(module, "progress", lambda stage, count=None, **kw: records.append(
        (stage, count)) or True)
    destination = isolated.runtime / "output.dump"
    module.pg_command("pg_dump", isolated.database, output=destination)
    assert destination.read_bytes() == content
    item = "pg_dump:dumping contents of table big"
    expected_count = len(content) + (server_counts[0] if server_counts else 0)
    assert records.count((item, expected_count)) == 1
    # An unavailable reading followed by the same counters is not new work.
    assert len(records) == 3


def test_server_wait_diagnostics_do_not_refresh_progress(isolated):  # noqa: F811
    module = isolated.backup
    with module.operation(), module.connection() as conn:
        conn.execute("SELECT 1")
        module.progress("pg_restore:waiting", force=True)
        progress = dict(module._OPERATION["progress"])
        with module.ServerProgress(isolated.database) as server:
            assert server.read() == (0, 0, 0, None)
        path = isolated.runtime / "maintenance-operations" / (module._OPERATION["id"] + ".json")
        record = json.loads(path.read_text())
        activity = record["database_activity"]
        assert activity["observed_at"]
        own = next(item for item in activity["sessions"] if item["pid"] == conn.info.backend_pid)
        assert set(own) == {"pid", "state", "wait_event_type", "wait_event"}
        assert record["progress"] == progress
        failure = maintenance.backup_failure(module._OPERATION["id"], time.monotonic())
        assert failure["database_activity"] == activity

        class Unavailable:
            def execute(self, *_args, **_kwargs):
                raise psycopg.OperationalError()

        unavailable = module.ServerProgress(isolated.database)
        unavailable.conn = Unavailable()
        assert unavailable.read() is None
        record = json.loads(path.read_text())
        assert record["database_activity"]["error"] == "OperationalError"
        assert record["progress"] == progress


@pytest.mark.parametrize("counter", ["blocks", "tuples", "phase"])
def test_quiet_restore_index_progress_prevents_stall_until_counters_stop(
        isolated, monkeypatch, counter):  # noqa: F811
    """Only server index progress advances; repeated counters and wait events cannot renew."""
    import io
    import queue
    from contextlib import nullcontext

    module, elapsed, turn = isolated.backup, [0], [0]
    stamp = datetime.now(timezone.utc)
    stage = 'pg_restore:creating CONSTRAINT "public.synthetic_pkey"'
    child = SimpleNamespace(stderr=io.BytesIO(), returncode=0, poll=lambda: 0, wait=lambda: 0)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return stamp + timedelta(seconds=elapsed[0])

        @staticmethod
        def monotonic():
            return elapsed[0]

    class Thread:
        def __init__(self, **_kwargs):
            pass

        def start(self):
            pass

        def is_alive(self):
            return turn[0] < 37

    class Lines(queue.Queue):
        def get(self, **_kwargs):
            turn[0] += 1
            elapsed[0] += 60
            if turn[0] == 1:
                return stage.replace("pg_restore:", "pg_restore: ") + "\n"
            if turn[0] <= 36:
                assert maintenance.maintenance_timeout(0, module._OPERATION["id"]) is None
            else:
                assert maintenance.maintenance_timeout(0, module._OPERATION["id"]) == "stalled"
            raise queue.Empty

    def reading():
        advanced = min(turn[0], 21)
        return (0, advanced if counter == "blocks" else 0,
                advanced if counter == "tuples" else 0,
                str(advanced) if counter == "phase" else "building index")

    monkeypatch.setattr(module, "time", Clock)
    monkeypatch.setattr(module, "datetime", Clock)
    monkeypatch.setattr(maintenance, "time", Clock)
    monkeypatch.setattr(maintenance, "now", Clock.now)
    monkeypatch.setattr(module, "threading", SimpleNamespace(Thread=Thread))
    monkeypatch.setattr(module, "queue", SimpleNamespace(Queue=Lines, Empty=queue.Empty))
    monkeypatch.setattr(module, "subprocess", SimpleNamespace(
        Popen=lambda *_a, **_kw: child, PIPE=-1, DEVNULL=-3))
    monkeypatch.setattr(module, "ServerProgress", lambda _db, _restore=False: nullcontext(
        SimpleNamespace(read=reading)))
    with module.operation():
        module.pg_command("pg_restore", isolated.database)
        assert module._OPERATION["progress"]["stage"] == stage
        assert module._OPERATION["progress"]["updated_at"] == (
            stamp + timedelta(minutes=21)).isoformat()
        assert elapsed[0] > maintenance.BACKUP_STALL_SECONDS


def test_quiet_restore_retries_skipped_report_with_unchanged_counters(
        isolated, monkeypatch):  # noqa: F811
    import io
    import queue
    from contextlib import nullcontext

    module, turn, records = isolated.backup, [0], []
    child = SimpleNamespace(stderr=io.BytesIO(), returncode=0, poll=lambda: 0, wait=lambda: 0)

    class Thread:
        def __init__(self, **_kwargs):
            pass

        def start(self):
            pass

        def is_alive(self):
            return turn[0] < 3

    class Lines(queue.Queue):
        def get(self, **_kwargs):
            turn[0] += 1
            raise queue.Empty

    def report(stage, count=None, **_kwargs):
        records.append((stage, count))
        return len(records) != 2  # The first server reading cannot reach the guard.

    monkeypatch.setattr(module, "threading", SimpleNamespace(Thread=Thread))
    monkeypatch.setattr(module, "queue", SimpleNamespace(Queue=Lines, Empty=queue.Empty))
    monkeypatch.setattr(module, "subprocess", SimpleNamespace(
        Popen=lambda *_a, **_kw: child, PIPE=-1, DEVNULL=-3))
    monkeypatch.setattr(module, "ServerProgress", lambda _db, _restore=False: nullcontext(
        SimpleNamespace(read=lambda: (0, 12, 34, "building index"))))
    monkeypatch.setattr(module, "progress", report)
    module.pg_command("pg_restore", isolated.database)
    assert records == [("pg_restore", None), ("pg_restore", 46), ("pg_restore", 46)]


def test_server_reads_index_build_blocks_from_postgresql(isolated):  # noqa: F811
    module, done, errors = isolated.backup, threading.Event(), []
    with module.connection() as conn:
        conn.execute("CREATE TABLE index_progress AS SELECT generate_series(1, 1200) AS value")
        conn.execute("CREATE FUNCTION slow_index_value(integer) RETURNS integer IMMUTABLE "
                     "LANGUAGE plpgsql AS $$ BEGIN PERFORM pg_sleep(0.002); RETURN $1; END $$")

    def build():
        try:
            with module.connection() as conn:
                conn.execute("CREATE INDEX synthetic_index ON index_progress "
                             "(slow_index_value(value))")
        except Exception as exc:
            errors.append(exc)
        finally:
            done.set()

    worker = threading.Thread(target=build)
    worker.start()
    readings = []
    try:
        with module.ServerProgress(isolated.database) as server:
            while not done.wait(0.1):
                readings.append(server.read())
    finally:
        worker.join()
    assert not errors
    index_readings = [row for row in readings if row is not None and row[3] is not None]
    assert len({row[1] for row in index_readings}) >= 2
    assert all(row[0] == 0 for row in index_readings)


def test_retrying_old_index_progress_does_not_postpone_stall(isolated, monkeypatch):  # noqa: F811
    """Successful delivery of an old observation cannot grant a new 15-minute window."""
    import io
    import queue
    from contextlib import contextmanager, nullcontext

    module, elapsed, turn = isolated.backup, [0], [0]
    stamp = datetime.now(timezone.utc)
    child = SimpleNamespace(stderr=io.BytesIO(), returncode=0, poll=lambda: 0, wait=lambda: 0)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return stamp + timedelta(seconds=elapsed[0])

        @staticmethod
        def monotonic():
            return elapsed[0]

    class Thread:
        def __init__(self, **_kwargs):
            pass

        def start(self):
            pass

        def is_alive(self):
            return turn[0] < 3

    class Lines(queue.Queue):
        def get(self, **_kwargs):
            turn[0] += 1
            elapsed[0] += 60
            raise queue.Empty

    @contextmanager
    def guard(**_kwargs):
        yield turn[0] != 1  # The first observed index progress cannot be delivered.

    monkeypatch.setattr(module, "time", Clock)
    monkeypatch.setattr(module, "datetime", Clock)
    monkeypatch.setattr(maintenance, "time", Clock)
    monkeypatch.setattr(maintenance, "now", Clock.now)
    monkeypatch.setattr(module, "threading", SimpleNamespace(Thread=Thread))
    monkeypatch.setattr(module, "queue", SimpleNamespace(Queue=Lines, Empty=queue.Empty))
    monkeypatch.setattr(module, "subprocess", SimpleNamespace(
        Popen=lambda *_a, **_kw: child, PIPE=-1, DEVNULL=-3))
    monkeypatch.setattr(module, "ServerProgress", lambda _db, _restore=False: nullcontext(
        SimpleNamespace(read=lambda: (0, 12, 34, "building index"))))
    monkeypatch.setattr(module, "publication_guard", guard)
    module.MANAGED_JOB = {"id": "synthetic"}
    with module.operation():
        module.pg_command("pg_restore", isolated.database)
        assert module._OPERATION["progress"]["updated_at"] == (
            stamp + timedelta(minutes=1)).isoformat()
        elapsed[0] = 60 + maintenance.BACKUP_STALL_SECONDS
        assert maintenance.maintenance_timeout(0, module._OPERATION["id"]) is None
        elapsed[0] += 1
        assert maintenance.maintenance_timeout(0, module._OPERATION["id"]) == "stalled"
