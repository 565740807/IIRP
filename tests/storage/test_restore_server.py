"""The restore check's scratch databases on a server of their own (IIRP_RESTORE_DATABASE_URL,
IIRP_RESTORE_SERVER_DIR); the restored files stay in the runtime directory."""

import json
import os
import signal
import time
import uuid
from types import SimpleNamespace

import pytest
from iirp.config import settings
from iirp.db import session
from iirp.models import SourceObject
from iirp.storage import backup_location
from iirp.storage.objects import save_object
from psycopg import sql
from sqlalchemy.engine import make_url

from tests.storage.test_maintenance_lifecycle import (  # noqa: F401
    backup_cli,
    blocking_tool,
    isolated,
    operation_journals,
    process_live,
    tool_running,
)


@pytest.fixture
def separate(isolated, monkeypatch, tmp_path_factory):  # noqa: F811
    """The restore server is the test server reached as another role, which then owns
    everything the check creates there; its data directory counts as another disk."""
    role, password = "iirp_v1_test_restorer_" + uuid.uuid4().hex[:8], uuid.uuid4().hex
    isolated.admin.execute(sql.SQL("CREATE ROLE {} LOGIN CREATEDB PASSWORD {}").format(
        sql.Identifier(role), sql.Literal(password)))
    url = make_url(settings().database_url)
    monkeypatch.setenv("IIRP_RESTORE_DATABASE_URL", url.set(
        username=role, password=password, database="postgres").render_as_string(hide_password=False))
    disk = tmp_path_factory.mktemp("restore-disk")
    monkeypatch.setenv("IIRP_RESTORE_SERVER_DIR", str(disk))
    settings.cache_clear()
    real = backup_location.disk_id
    monkeypatch.setattr(backup_location, "disk_id",
                        lambda path: -2 if path.is_relative_to(disk) else real(path))
    with session() as s, s.begin():
        s.add(SourceObject(**save_object(b"synthetic evidence for a restore check", "text/plain")))
    try:
        yield SimpleNamespace(backup=isolated.backup, runtime=isolated.runtime, admin=isolated.admin,
                              role=role, disk=disk)
    finally:
        for database, in isolated.admin.execute(
                "SELECT datname FROM pg_database WHERE datdba=(SELECT oid FROM pg_roles "
                "WHERE rolname=%s)", (role,)).fetchall():
            isolated.admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                sql.Identifier(database)))
        isolated.admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


def owners(separate):
    """This test's restore databases on the server by owner; tests running at the same time
    have their own (each operation's journal is named after its id)."""
    names = ["iirp_v1_test_restore_" + path.stem[:12]
             for path in operation_journals(separate.runtime)]
    rows = separate.admin.execute(
        "SELECT datname, pg_get_userbyid(datdba) FROM pg_database WHERE datname = ANY(%s)",
        (names,)).fetchall()
    return dict(rows)


def test_the_check_restores_on_the_restore_server(separate, monkeypatch):
    backup = separate.backup
    directory = backup.backup()
    checked = []
    original = backup.require_capacity
    monkeypatch.setattr(backup, "require_capacity", lambda required, purpose, path=None: (
        checked.append((required, path)) or original(required, purpose, path)))
    report = backup.restore_verify(directory)
    name = report["database"]
    # Created, restored and read by the restore server's role: never on the live server's.
    assert owners(separate) == {name: separate.role}
    with backup.connection(name, restore=True) as conn:
        assert {owner for owner, in conn.execute(
            "SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname='public'")} == {separate.role}
    # The restored files stay in the runtime directory; each disk is checked for its part.
    assert report["runtime_directory"] == str(separate.runtime / "restores" / name)
    assert list((separate.runtime / "restores" / name / "objects").rglob("*"))
    manifest = json.loads((directory / "manifest.json").read_text())
    files = sum(entry["byte_size"] + 4096 for entry in manifest["objects"])
    assert checked[:2] == [(files, None), (2 * manifest["database_size_bytes"], separate.disk)]
    assert report["capacity"]["restore_server"]["free_bytes_before"] > 0


def test_a_failed_check_removes_its_copy_from_the_restore_server_and_disk(separate, monkeypatch):
    backup = separate.backup
    directory = backup.backup()
    kept = separate.runtime / "restores" / "unrelated-user-copy"
    kept.mkdir(parents=True)

    def broken(*_args, **_kwargs):
        raise RuntimeError("injected fingerprint failure")

    monkeypatch.setattr(backup, "table_fingerprints", broken)
    journals = operation_journals(separate.runtime)
    with pytest.raises(RuntimeError, match="injected"):
        backup.restore_verify(directory)
    (journal,) = operation_journals(separate.runtime) - journals
    record = json.loads(journal.read_text())
    assert record["status"] == "ROLLED_BACK" and all(e.get("released") for e in record["resources"])
    assert owners(separate) == {}
    assert list((separate.runtime / "restores").iterdir()) == [kept]


def test_a_replaced_scratch_database_is_kept(separate, monkeypatch):
    backup = separate.backup
    directory = backup.backup()
    original = backup.pg_command

    def replaced(tool, database, *args, **kwargs):
        # Someone else's database now carries the name: its oid differs from the one recorded.
        with backup.connection("postgres", autocommit=True, restore=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        raise RuntimeError("injected restore interruption")

    monkeypatch.setattr(backup, "pg_command", replaced)
    journals = operation_journals(separate.runtime)
    with pytest.raises(RuntimeError, match="injected"):
        backup.restore_verify(directory)
    monkeypatch.setattr(backup, "pg_command", original)
    (journal,) = operation_journals(separate.runtime) - journals
    record = json.loads(journal.read_text())
    assert record["status"] == "CLEANUP_FAILED"
    assert list(owners(separate)) == ["iirp_v1_test_restore_" + record["id"][:12]]


def test_a_stopped_check_rolls_back_on_the_restore_server(separate):
    directory = separate.backup.backup()
    marker, binaries = blocking_tool(separate, "pg_restore")
    journals = operation_journals(separate.runtime)
    run, errors = backup_cli(separate, binaries, "verify", str(directory))
    processes = None
    try:
        processes = tool_running(separate, marker, run)
        assert len(owners(separate)) == 1
        run.send_signal(signal.SIGTERM)
        assert run.wait(timeout=60) == 128 + signal.SIGTERM, errors.read_text()
        [journal] = operation_journals(separate.runtime) - journals
        assert json.loads(journal.read_text())["status"] == "ROLLED_BACK"
        assert owners(separate) == {}
        assert list((separate.runtime / "restores").iterdir()) == []
    finally:
        run.kill()
        run.wait(timeout=5)
        for pid in (processes or {}).values():
            if process_live(pid):
                os.kill(pid, signal.SIGKILL)


def test_an_unusable_restore_server_fails_at_once_and_never_the_live_one(separate, monkeypatch):
    backup = separate.backup
    directory = backup.backup()
    journals = operation_journals(separate.runtime)
    started = time.monotonic()
    # Its directory was missing at start, so ./iirp left restore-db out.
    monkeypatch.delenv("IIRP_RESTORE_SERVER_DIR")
    settings.cache_clear()
    with pytest.raises(ValueError, match="maintenance.restore_server_missing"):
        backup.restore_verify(directory)
    # Configured and mounted, but the server does not answer.
    monkeypatch.setenv("IIRP_RESTORE_SERVER_DIR", str(separate.disk))
    url = make_url(os.environ["IIRP_RESTORE_DATABASE_URL"])
    monkeypatch.setenv("IIRP_RESTORE_DATABASE_URL", url.set(host="restore-db.invalid").render_as_string(
        hide_password=False))
    settings.cache_clear()
    with pytest.raises(ValueError, match="maintenance.restore_server_unavailable"):
        backup.restore_verify(directory)
    assert time.monotonic() - started < 15
    assert owners(separate) == {}
    for journal in operation_journals(separate.runtime) - journals:
        assert json.loads(journal.read_text())["resources"] == []
    assert json.loads((directory / "manifest.json").read_text())["restore_verified_at"] is None


@pytest.mark.parametrize("server", [None, "restore"])
def test_rollback_drops_a_database_on_the_server_that_created_it(separate, monkeypatch, server):
    """Journals written before restore servers existed name none: their database is on the
    live server. Newer ones name the restore server."""
    backup, operation = separate.backup, uuid.uuid4().hex
    name = "iirp_v1_test_restore_" + operation[:12]
    with backup.connection("postgres", autocommit=True, restore=server == "restore") as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        oid = conn.execute("SELECT oid FROM pg_database WHERE datname=%s", (name,)).fetchone()[0]
    entry = {"kind": "restore_database", "value": name, "ownership": {"database_oid": oid}}
    journal = separate.runtime / "maintenance-operations" / (operation + ".json")
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text(json.dumps({
        "id": operation, "source_database": make_url(settings().database_url).database,
        "status": "RUNNING", "resources": [entry | ({"server": server} if server else {})]}))
    sessions, original = [], backup.connection

    def connection(database=None, autocommit=False, *, restore=False):
        sessions.append(restore)
        return original(database, autocommit, restore=restore)

    monkeypatch.setattr(backup, "connection", connection)
    assert backup.cleanup_owned_operation(operation) == {
        "removed": [{"kind": "restore_database", "value": name}], "failures": []}
    assert sessions == [server == "restore"]
    assert name not in owners(separate)


def test_restore_sessions_name_their_database(separate):
    with pytest.raises(ValueError):
        separate.backup.connection(restore=True)
    assert separate.backup.server_url(True).username == separate.role
    assert separate.backup.server_url().username != separate.role


def test_restored_files_are_paced(monkeypatch):
    from scripts import backup

    clock, slept = [100.0], []
    monkeypatch.setattr(backup.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(backup.time, "sleep", lambda seconds: slept.append(round(seconds, 3)))
    pace = backup.Pace(files=4, size=100)
    for size in (10, 10, 200, 10):
        pace.advance(size)
    # A quarter of a second per file, until the bytes (220, then 230) call for more.
    assert slept == [0.25, 0.5, 2.2, 2.3]
    clock[0] += 10
    pace.advance(0)
    assert len(slept) == 4
