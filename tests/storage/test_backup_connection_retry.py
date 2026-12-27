"""Auxiliary outages are finite; publication never bypasses the durable job fence."""

import json
from types import SimpleNamespace

import psycopg
import pytest
from iirp.db import session
from iirp.models import Job

from tests.storage.test_backup_io_policy import backup  # noqa: F401
from tests.storage.test_maintenance_lifecycle import isolated, make_job  # noqa: F401


@pytest.fixture
def clock(backup, monkeypatch):  # noqa: F811
    elapsed = [0.0]
    monkeypatch.setattr(backup, "time", SimpleNamespace(
        monotonic=lambda: elapsed[0], sleep=lambda seconds: elapsed.__setitem__(
            0, elapsed[0] + seconds)))
    return elapsed


@pytest.mark.parametrize("error", [psycopg.errors.ConnectionTimeout, psycopg.OperationalError,
                                  psycopg.errors.CannotConnectNow,
                                  psycopg.errors.AdminShutdown, psycopg.errors.CrashShutdown,
                                  psycopg.errors.TooManyConnections])
def test_progress_skips_one_connection_failure_then_reports(
        backup, clock, monkeypatch, caplog, error):  # noqa: F811
    from datetime import datetime, timedelta, timezone

    attempts = []
    backup.MANAGED_JOB = {"id": "synthetic", "lease_token": "token", "control_version": 1}
    backup._OPERATION = {"id": "a" * 32}

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            pass

        def execute(self, *_args):
            return SimpleNamespace(fetchone=lambda: (
                "token", 1, datetime.now(timezone.utc) + timedelta(hours=1), None, "RUNNING"))

    def connect():
        attempts.append(True)
        if len(attempts) == 1:
            raise error("sensitive connection details")
        return Connection()

    monkeypatch.setattr(backup, "connection", connect)
    assert backup.progress("pg_restore:index", 1, force=True) is False
    assert "progress" not in backup._OPERATION
    assert len(caplog.records) == 1
    assert "sensitive" not in caplog.text
    warning = backup._OPERATION["connection_warnings"]["publication_guard"]
    assert warning["error"] == error.__name__ and warning["recovered_at"] is None
    clock[0] = 5
    assert backup.progress("pg_restore:index", 2, force=True) is True
    assert backup._CONTROL_RETRY.failed_at is None
    assert backup._OPERATION["progress"]["completed"] == 2
    path = backup.settings().runtime_dir / "maintenance-operations" / ("a" * 32 + ".json")
    record = json.loads(path.read_text())
    assert record["connection_warnings"]["publication_guard"]["recovered_at"]
    assert "sensitive" not in path.read_text()
    # A later outage gets its own interval, even beyond the first outage's deadline.
    attempts.clear()
    clock[0] = backup.AUXILIARY_RETRY_SECONDS + 10
    assert backup.progress("pg_restore:index", 3, force=True) is False


@pytest.mark.parametrize("required", [False, True])
def test_continuous_connection_outage_fails_only_after_limit(
        backup, clock, monkeypatch, required):  # noqa: F811
    backup.MANAGED_JOB = {"id": "synthetic"}
    attempts, published = [], []

    def unavailable():
        attempts.append(clock[0])
        raise psycopg.errors.ConnectionTimeout()

    monkeypatch.setattr(backup, "connection", unavailable)
    if required:
        with pytest.raises(psycopg.errors.ConnectionTimeout):
            with backup.publication_guard():
                published.append(True)
        assert not published
        assert attempts[-2] == backup.AUXILIARY_RETRY_SECONDS
        assert clock[0] == backup.AUXILIARY_RETRY_SECONDS + 5
    else:
        for current in (0, 60, backup.AUXILIARY_RETRY_SECONDS):
            clock[0] = current
            assert backup.progress("restore", force=True) is False
        clock[0] += 1
        with pytest.raises(psycopg.errors.ConnectionTimeout):
            backup.progress("restore", force=True)


@pytest.mark.parametrize("during_query", [False, True])
@pytest.mark.parametrize("error", [psycopg.errors.QueryCanceled, psycopg.errors.LockNotAvailable,
                                  psycopg.errors.InvalidPassword, psycopg.ProgrammingError])
def test_nonconnection_errors_fail_immediately(
        backup, clock, monkeypatch, error, during_query):  # noqa: F811
    backup.MANAGED_JOB = {"id": "synthetic"}

    def broken():
        raise error()

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            pass

        execute = staticmethod(lambda *_a: broken())

    monkeypatch.setattr(backup, "connection", Connection if during_query else broken)
    with pytest.raises(error):
        backup.progress("restore", force=True)
    assert clock[0] == 0
    assert backup._CONTROL_RETRY.failed_at is None


def test_recovery_rechecks_control_before_publishing(isolated, monkeypatch):  # noqa: F811
    module, original = isolated.backup, isolated.backup.connection
    job = make_job()
    module.MANAGED_JOB = {key: getattr(job, key) for key in (
        "id", "lease_token", "control_version")}
    attempts = []

    def connect(*args, **kwargs):
        attempts.append(True)
        if len(attempts) == 1:
            raise psycopg.errors.ConnectionTimeout()
        return original(*args, **kwargs)

    monkeypatch.setattr(module, "connection", connect)
    with module.operation():
        assert module.progress("restore", force=True) is False
        with session() as s, s.begin():
            s.get(Job, job.id).requested_action = "cancel"
        destination = isolated.runtime / "must-not-publish.json"
        with pytest.raises(InterruptedError):
            module.atomic_json(destination, {})
        assert not destination.exists()


def test_publication_waits_for_connection_then_checks_real_lease(
        isolated, monkeypatch):  # noqa: F811
    module, original = isolated.backup, isolated.backup.connection
    job = make_job()
    module.MANAGED_JOB = {key: getattr(job, key) for key in (
        "id", "lease_token", "control_version")}
    attempts = []

    def connect(*args, **kwargs):
        attempts.append(True)
        if len(attempts) == 1:
            raise psycopg.OperationalError()
        return original(*args, **kwargs)

    monkeypatch.setattr(module, "connection", connect)
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: 0, sleep=lambda _s: None))
    with module.operation():
        destination = isolated.runtime / "published.json"
        module.atomic_json(destination, {"verified": True})
        assert json.loads(destination.read_text()) == {"verified": True}
    assert len(attempts) >= 2


def test_server_monitor_reconnects_after_failed_connection_and_broken_read(
        backup, clock, monkeypatch):  # noqa: F811
    calls, connections = [], []

    class Connection:
        closed = False

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            self.close()

        def close(self):
            self.closed = True

        def execute(self, query, *_args):
            if query.startswith("SET"):
                return
            if len(connections) == 1:
                raise psycopg.OperationalError()
            return SimpleNamespace(fetchone=lambda: (0, 12, 34, "building index", []))

    def connect(*_args, **_kwargs):
        calls.append(True)
        if len(calls) == 1:
            raise psycopg.errors.ConnectionTimeout()
        conn = Connection()
        connections.append(conn)
        return conn

    monkeypatch.setattr(backup, "connection", connect)
    with backup.ServerProgress("synthetic") as server:
        clock[0] = 100
        assert server.read() is None
        assert connections[0].closed
        assert server.retry.failed_at == 0
        clock[0] = 200
        assert server.read() == (0, 12, 34, "building index")
        assert server.retry.failed_at is None
    assert connections[-1].closed


def test_server_monitor_continuous_outage_is_bounded(backup, clock, monkeypatch):  # noqa: F811
    def unavailable(*_args, **_kwargs):
        raise psycopg.errors.ConnectionTimeout()

    monkeypatch.setattr(backup, "connection", unavailable)
    with backup.ServerProgress("synthetic") as server:
        clock[0] = backup.AUXILIARY_RETRY_SECONDS
        assert server.read() is None
        clock[0] += 1
        with pytest.raises(psycopg.errors.ConnectionTimeout):
            server.read()


@pytest.mark.parametrize("error", [psycopg.OperationalError, KeyboardInterrupt])
def test_progress_retries_a_connection_lost_during_guard_query(
        isolated, monkeypatch, error):  # noqa: F811
    module, original = isolated.backup, isolated.backup.connection
    job = make_job()
    module.MANAGED_JOB = {key: getattr(job, key) for key in (
        "id", "lease_token", "control_version")}
    closed = []

    class Broken:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            closed.append(True)

        def execute(self, *_args):
            raise error()

    monkeypatch.setattr(module, "connection", Broken)
    with module.operation():
        if error is KeyboardInterrupt:
            with pytest.raises(KeyboardInterrupt):
                module.progress("restore:index", 1, force=True)
        else:
            assert module.progress("restore:index", 1, force=True) is False
        assert closed == [True]
        monkeypatch.setattr(module, "connection", original)
        assert module.progress("restore:index", 2, force=True) is True


def test_publication_body_is_never_replayed(isolated, monkeypatch):  # noqa: F811
    module = isolated.backup
    job = make_job()
    module.MANAGED_JOB = {key: getattr(job, key) for key in (
        "id", "lease_token", "control_version")}
    published = []
    with pytest.raises(psycopg.OperationalError):
        with module.publication_guard():
            published.append(True)
            raise psycopg.OperationalError()
    assert published == [True]
    assert module._CONTROL_RETRY.failed_at is None


@pytest.mark.parametrize("continuous", [False, True])
def test_progress_guard_commit_connection_loss_retries_with_a_bound(
        backup, clock, monkeypatch, continuous):  # noqa: F811
    from datetime import datetime, timedelta, timezone

    backup.MANAGED_JOB = {"id": "synthetic", "lease_token": "token", "control_version": 1}
    attempts = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            attempts.append(True)
            if continuous or len(attempts) == 1:
                raise psycopg.OperationalError()

        def execute(self, *_args):
            return SimpleNamespace(fetchone=lambda: (
                "token", 1, datetime.now(timezone.utc) + timedelta(hours=1), None, "RUNNING"))

    monkeypatch.setattr(backup, "connection", Connection)
    assert backup.progress("restore:index", force=True) is False
    if continuous:
        clock[0] = backup.AUXILIARY_RETRY_SECONDS
        assert backup.progress("restore:index", force=True) is False
        clock[0] += 1
        with pytest.raises(psycopg.OperationalError):
            backup.progress("restore:index", force=True)
    else:
        clock[0] = 5
        assert backup.progress("restore:index", force=True) is True
        assert backup._CONTROL_RETRY.failed_at is None
