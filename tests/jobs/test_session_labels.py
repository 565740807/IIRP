"""Database sessions carry the route template or job kind that runs on them.

Disposable iirp_v1_test_* database; requests and jobs are synthetic.
"""
import ast
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from iirp import db
from iirp.api.app import app
from iirp.db import engine, labeled, session
from iirp.jobs import scope_locks
from iirp.jobs.worker import logged_job, run_labeled
from iirp.models import Job
from sqlalchemy import event, text

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database
from tests.jobs.test_phase1_worker import isolated_connection

__all__ = ["lifecycle_database", "clean_lifecycle"]
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def seen():
    """``(backend pid, application_name in pg_stat_activity)`` for every statement."""
    rows, observer = [], isolated_connection()
    def record(connection, _cursor, statement, *_):
        if "pg_stat_activity" in statement:
            return
        pid = connection.connection.dbapi_connection.info.backend_pid
        name = observer.scalar(text("SELECT application_name FROM pg_stat_activity"
                                    " WHERE pid = :pid"), {"pid": pid})
        observer.commit()
        rows.append((pid, name))
    event.listen(engine(), "after_cursor_execute", record)
    try:
        yield rows
    finally:
        event.remove(engine(), "after_cursor_execute", record)
        observer.close()


@pytest.fixture
def renames(monkeypatch):
    calls, original = [], db._rename
    def counted(connection, name):
        calls.append(name)
        return original(connection, name)
    monkeypatch.setattr(db, "_rename", counted)
    return calls


def test_requests_name_their_sessions_by_route_template(seen, renames):
    pids = set()
    with TestClient(app, headers={"X-IIRP-Client": "web"}) as client:
        # One pooled connection serves every request below, so each change of route renames it.
        engine().dispose()
        renames.clear()
        for path, status in (("/api/v1/jobs", 200), ("/api/v1/jobs/missing-7", 404),
                             ("/api/v1/jobs/missing-8", 404), ("/api/v1/jobs", 200)):
            seen.clear()
            assert client.get(path).status_code == status
            # Parameter values never reach the name.
            expected = "/api/v1/jobs/{job_id}" if "missing" in path else "/api/v1/jobs"
            assert {name for _pid, name in seen} == {f"iirp:web:{expected}"}, path
            pids |= {pid for pid, _name in seen}
    assert len(pids) == 1
    # The first request opened the connection under its name; the same route again
    # needed no statement, and each change needed one.
    assert renames == ["iirp:web:/api/v1/jobs/{job_id}", "iirp:web:/api/v1/jobs"]


def test_jobs_name_sessions_by_kind_and_planning_marks_stay_transaction_local(seen):
    job = Job(kind="sec_document", title="synthetic", target={}, idempotency_key="label")
    with logged_job(job), session() as s:
        s.execute(text("SELECT 1"))
        s.commit()
        scope_locks.mark(s, "plan", "batch-1")
        s.execute(text("SELECT 2"))
        s.rollback()
        s.execute(text("SELECT 3"))
        s.commit()
    assert [name for _pid, name in seen] == [
        "iirp:job:sec_document", "iirp:plan:batch-1", "iirp:plan:batch-1",
        "iirp:job:sec_document"]


def test_a_rolled_back_first_transaction_keeps_the_name(seen, renames):
    engine().dispose()
    with labeled("iirp:test:before"), session() as s:
        s.execute(text("SELECT 0"))
    seen.clear()
    # The one pooled connection is renamed before this session's first transaction.
    with labeled("iirp:test:first"), session() as s:
        s.execute(text("SELECT 1"))
        s.rollback()
        s.execute(text("SELECT 2"))
        s.commit()
    # Released and taken again under the same name: nothing to rename.
    count = len(renames)
    with labeled("iirp:test:first"), session() as s:
        s.execute(text("SELECT 3"))
        s.commit()
    assert renames[-1:] == ["iirp:test:first"] and len(renames) == count
    assert [name for _pid, name in seen] == ["iirp:test:first"] * 3


def test_worker_threads_name_their_own_sessions(seen):
    def query():
        with session() as s:
            s.execute(text("SELECT 1"))
    # Pool threads start without the caller's context; each sets its own name.
    with labeled("iirp:test:caller"):
        thread = threading.Thread(target=run_labeled, args=("iirp:poll:sec", query))
        thread.start()
        thread.join()
    assert [name for _pid, name in seen] == ["iirp:poll:sec"]


def test_long_names_are_cut_to_what_postgresql_keeps():
    with labeled("iirp:web:/api/v1/" + "é" * 40):
        assert len(db.label().encode()) <= 63
        assert db.label().startswith("iirp:web:/api/v1/é")


def connection_calls():
    """Every direct psycopg.connect and create_engine call outside the shared engine."""
    for path in [*ROOT.joinpath("backend/iirp").rglob("*.py"), *ROOT.joinpath("scripts").rglob("*.py")]:
        if path == ROOT / "backend/iirp/db.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            if isinstance(node, ast.Call) and ast.unparse(node.func) in (
                    "psycopg.connect", "create_engine"):
                yield path.relative_to(ROOT), node


def names_session(call):
    for keyword in call.keywords:
        if keyword.arg == "application_name":
            return True
        if keyword.arg == "connect_args" and isinstance(keyword.value, ast.Dict):
            if any(isinstance(key, ast.Constant) and key.value == "application_name"
                   for key in keyword.value.keys):
                return True
    return False


def test_every_other_database_connection_names_its_session():
    """A connection made outside the shared engine still says what it is in pg_stat_activity."""
    calls = list(connection_calls())
    assert calls
    unnamed = [f"{path}:{call.lineno}" for path, call in calls if not names_session(call)]
    assert unnamed == []
