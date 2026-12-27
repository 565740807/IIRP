"""``scripts/backup.py restore``: a backup becomes the data of a new installation, never of one in
use. The new installation here is an empty database and another runtime directory."""

import hashlib
import json
import shutil
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from iirp.config import settings
from iirp.db import session
from iirp.models import Policy, SourceObject
from iirp.storage.objects import save_object
from psycopg import sql
from sqlalchemy.engine import make_url

from tests.databases import drop_database, selected_database
from tests.storage.test_maintenance_lifecycle import as_format_3, isolated  # noqa: F401

CONTENTS = [b"<SEC-DOCUMENT> form 4 " * 100, b"second source file"]


@pytest.fixture
def machine(isolated, monkeypatch, tmp_path_factory):  # noqa: F811
    """A backup of an installation with two source files, and a new machine that only has the
    backup directory: ``entered`` selects its empty database and runtime directory."""
    with session() as s, s.begin():
        s.get(Policy, 1).sec_enabled = True
        s.add_all(SourceObject(**save_object(content)) for content in CONTENTS)
    made = isolated.backup.backup()
    runtime = tmp_path_factory.mktemp("new-machine")
    shutil.copytree(isolated.runtime / "backups", runtime / "backups")
    database = "iirp_v1_test_new_" + uuid.uuid4().hex[:8]
    isolated.admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))

    @contextmanager
    def entered():
        with monkeypatch.context() as patched:
            patched.setenv("IIRP_RUNTIME_DIR", str(runtime))
            with selected_database(make_url(settings().database_url), database):
                yield

    try:
        yield SimpleNamespace(backup=isolated.backup, name=made.name, runtime=runtime,
                              entered=entered, source=isolated.runtime,
                              saved=runtime / "backups" / made.name)
    finally:
        drop_database(isolated.admin, database)


def relations(backup):
    with backup.connection() as conn:
        return conn.execute(backup.RELATIONS).fetchone()[0]


@pytest.mark.parametrize("version", [3, 4])
def test_a_backup_becomes_a_new_installations_data(machine, capsys, version):
    if version == 3:
        as_format_3(machine.saved, machine.source)
    with machine.entered():
        machine.backup.restore(machine.name)
        with session() as s:
            # Settings are as they were: automatic updates stay on.
            assert s.get(Policy, 1).sec_enabled is True
            paths = {row.sha256: row.relative_path for row in s.query(SourceObject)}
        assert paths.keys() == {hashlib.sha256(content).hexdigest() for content in CONTENTS}
        for content in CONTENTS:
            path = machine.runtime / paths[hashlib.sha256(content).hexdigest()]
            assert path.read_bytes() == content
        assert f"Restored {machine.name}: 2 source files" in capsys.readouterr().out
        # A second run finds data and leaves it.
        with pytest.raises(SystemExit, match="already holds data"):
            machine.backup.restore(machine.name)


def test_an_interrupted_restore_starts_over(machine, monkeypatch):
    with machine.entered():
        with monkeypatch.context() as patched:
            def stopped(tool, *args, **kwargs):
                # The dump's own statements run, then the tool dies before its commit.
                raise machine.backup.Stopped(15)

            patched.setattr(machine.backup, "pg_command", stopped)
            with pytest.raises(machine.backup.Stopped):
                machine.backup.restore(machine.name)
        # The files are there, one of them cut short as by a power cut; the database is empty.
        cut = next((machine.runtime / "objects").glob("*/*"))
        cut.write_bytes(b"cut")
        assert relations(machine.backup) == 0
        machine.backup.restore(machine.name)
        assert hashlib.sha256(cut.read_bytes()).hexdigest() == cut.name


def test_a_failed_database_restore_leaves_it_empty(machine):
    with machine.entered():
        with machine.backup.connection(autocommit=True) as conn:
            # In the way of a statement late in the dump, unseen by the check of an empty database.
            conn.execute("CREATE FUNCTION guest_sandbox_open_count() RETURNS bigint"
                         " LANGUAGE sql AS 'SELECT 1::bigint'")
        with pytest.raises(machine.backup.subprocess.CalledProcessError):
            machine.backup.restore(machine.name)
        assert relations(machine.backup) == 0


def test_a_backup_that_cannot_be_used_changes_nothing(machine):
    path = machine.saved / "manifest.json"
    manifest = json.loads(path.read_text())
    with machine.entered():
        for wrong in ("no-such-backup", "../" + machine.name, "/etc/" + machine.name):
            with pytest.raises(SystemExit, match=f"(?s)No complete backup.*{machine.name}"):
                machine.backup.restore(wrong)
        path.write_text(json.dumps({**manifest, "migration": manifest["migration"] + ",9999_newer"}))
        with pytest.raises(SystemExit, match="migrations this one does not have .9999_newer"):
            machine.backup.restore(machine.name)
        path.write_text(json.dumps({**manifest, "database_sha256": "0" * 64}))
        with pytest.raises(SystemExit, match="is damaged"):
            machine.backup.restore(machine.name)
        assert relations(machine.backup) == 0 and not (machine.runtime / "objects").exists()


def test_the_backups_are_listed(machine, capsys):
    with machine.entered():
        machine.backup.list_backups()
    shown = capsys.readouterr().out
    assert machine.name in shown and "restore check not passed" in shown and "1 complete" in shown
