"""Recovery keeps the new isolation boundary and refuses corrupt private copies."""

import json
import logging
import os
import subprocess
import sys
import threading
import time

import pytest
from iirp.config import ROOT
from iirp.db import session
from iirp.models import SourceObject
from iirp.storage import maintenance
from iirp.storage.objects import save_object
from psycopg import sql

from tests.storage.test_maintenance_lifecycle import isolated as isolated


def test_corrupt_copy_never_publishes_a_pool_object_or_backup(isolated, monkeypatch):
    backup = isolated.backup
    source = save_object(b"the original must survive a corrupt copy", "text/plain")
    with session() as s, s.begin():
        s.add(SourceObject(**source))
    seal = backup.packs.PackWriter._seal

    def corrupt_copy(writer):
        # The new pack's first record is damaged before it is sealed and read back.
        writer.output.stream.seek(len(backup.packs.HEADER) + backup.packs.RECORD.size)
        writer.output.stream.write(b"corrupt")
        writer.output.stream.seek(0, 2)
        seal(writer)

    monkeypatch.setattr(backup.packs.PackWriter, "_seal", corrupt_copy)
    with pytest.raises(backup.packs.PackError, match=source["sha256"]):
        backup.backup()
    assert (isolated.runtime / source["relative_path"]).read_bytes() == b"the original must survive a corrupt copy"
    root = isolated.runtime / "backups"
    assert not list((root / "object-pool").rglob("*.zpk")) and not list(root.glob(".pool-*"))
    assert backup.completed_backups() == []


def test_verified_restore_uses_only_test_namespace(isolated):
    source = save_object(b"verified namespace evidence", "text/plain")
    with session() as s, s.begin():
        s.add(SourceObject(**source))
    directory = isolated.backup.backup()
    report = isolated.backup.restore_verify(directory, discard=True)
    assert report["database"].startswith("iirp_v1_test_restore_")
    assert report["source_objects_verified"] == 1 and report["fact_hashes_verified"] > 20
    assert report["verification_copy_discarded"] is True


def test_each_backup_keeps_only_the_two_newest(isolated):
    backup = isolated.backup
    first = backup.backup()
    second = backup.backup()
    third = backup.backup()
    assert not first.exists()
    assert second.is_dir() and third.is_dir()
    assert [entry[1] for entry in backup.completed_backups()] == [third, second]


def test_retention_reads_one_manifest_at_a_time(isolated):
    backup = isolated.backup
    source = save_object(b"object kept by the newest backups", "text/plain")
    with session() as s, s.begin():
        s.add(SourceObject(**source))
    backup.backup()
    backup.backup()
    third = backup.backup()
    # Listing keeps no object lists; the kept backups' packs survive pruning.
    assert all("objects" not in manifest for _created, _directory, manifest in backup.completed_backups())
    assert len(backup.completed_backups()) == 2 and third.is_dir()
    for _created, _directory, manifest in backup.completed_backups():
        assert all((backup.pack_directory(isolated.runtime / "backups") / pack["name"]).is_file()
                   for pack in manifest["packs"])


def interrupted(isolated, monkeypatch, status):
    """A run whose machine lost power: its scratch space is there and nothing rolled it back."""
    backup = isolated.backup
    with monkeypatch.context() as patch:
        patch.setattr(backup, "cleanup_owned_operation", lambda _identifier: None)
        with pytest.raises(KeyboardInterrupt), backup.operation():
            identifier = backup._OPERATION["id"]
            name = "iirp_v1_test_restore_" + identifier[:12]
            staging = isolated.runtime / "backups" / (".pool-staging-" + identifier)
            files = isolated.runtime / "restores" / name
            backup.owned_directory("pool_staging_directory", staging)
            backup.owned_directory("restore_directory", files)
            (staging / "pack-partial.zpk").write_bytes(b"half a pack")
            (files / "objects" / "ab").mkdir(parents=True)
            (files / "objects" / "ab" / "copy").write_bytes(b"a restored source file")
            entry = backup._track("restore_database", name, ownership="pending", server="restore")
            isolated.admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            entry["ownership"] = {"database_oid": database(isolated, name)}
            raise KeyboardInterrupt
    journal = isolated.runtime / "maintenance-operations" / (identifier + ".json")
    journal.write_text(json.dumps({**json.loads(journal.read_text()), "status": status}))
    return journal, name, (staging, files)


def database(isolated, name):
    row = isolated.admin.execute("SELECT oid FROM pg_database WHERE datname=%s", (name,)).fetchone()
    return row and row[0]


@pytest.mark.parametrize("status", ["RUNNING", "FAILED", "CLEANUP_FAILED"])
def test_the_next_backup_reclaims_a_run_the_machine_interrupted(isolated, monkeypatch, status):
    journal, name, paths = interrupted(isolated, monkeypatch, status)
    assert database(isolated, name) and all(path.is_dir() for path in paths)
    directory = isolated.backup.backup()
    assert database(isolated, name) is None and not any(path.exists() for path in paths)
    assert json.loads(journal.read_text())["status"] == "ROLLED_BACK"
    assert [entry[1] for entry in isolated.backup.completed_backups()] == [directory]


def test_what_cannot_be_reclaimed_does_not_stop_the_backup(isolated, monkeypatch, caplog):
    journal, name, (staging, files) = interrupted(isolated, monkeypatch, "RUNNING")
    record = json.loads(journal.read_text())
    for entry in record["resources"]:
        if entry["kind"] == "restore_directory":
            entry["ownership"] = {"device": 0, "inode": 0}  # Someone else's directory by now.
    journal.write_text(json.dumps(record))
    unreadable = journal.with_name("f" * 32 + ".json")
    unreadable.write_text('{"status": "RUNN')
    with caplog.at_level(logging.WARNING):
        assert isolated.backup.backup().is_dir()
    assert files.is_dir() and not staging.exists() and database(isolated, name) is None
    assert json.loads(journal.read_text())["status"] == "CLEANUP_FAILED"
    assert "failures=1" in caplog.text and "not reclaimed operation=" + "f" * 32 in caplog.text
    unreadable.unlink()


def test_a_finished_run_is_left_alone(isolated, monkeypatch):
    first = isolated.backup.backup()
    journals = {path: path.read_bytes()
                for path in (isolated.runtime / "maintenance-operations").glob("*.json")}
    isolated.backup.backup()
    assert first.is_dir() and all(path.read_bytes() == data for path, data in journals.items())


def test_retention_leaves_no_empty_directory(isolated):
    for _ in range(4):
        isolated.backup.backup()
    root = isolated.runtime / "backups"
    assert len(isolated.backup.completed_backups()) == 2 and not list(root.glob(".*"))


def test_a_scheduled_run_waits_for_the_maintenance_lock(isolated):
    """Source expiry holds the lock for seconds every ten minutes. A weekly backup that started
    just then failed at once, and the next was a week away."""
    held, release = threading.Event(), threading.Event()

    def expiry():
        with maintenance.maintenance_lock():
            held.set()
            release.wait(10)

    other = threading.Thread(target=expiry)
    other.start()
    try:
        assert held.wait(5)
        for wait in (0, 0.2):
            with pytest.raises(ValueError, match="maintenance.busy"):
                with maintenance.maintenance_lock(wait):
                    pass
        threading.Timer(0.3, release.set).start()
        started = time.monotonic()
        with maintenance.maintenance_lock(10):
            assert 0.2 < time.monotonic() - started < 5
    finally:
        release.set()
        other.join()


def test_only_scheduled_work_waits_for_the_lock(isolated, monkeypatch):
    waits = []

    class Asked(Exception):
        pass

    def lock(wait_seconds=0):
        waits.append(wait_seconds)
        raise Asked

    monkeypatch.setattr(isolated.backup, "maintenance_lock", lock)
    monkeypatch.setattr(maintenance, "maintenance_lock", lock)
    for job in ({"id": "synthetic"}, None):
        isolated.backup.MANAGED_JOB = job
        with pytest.raises(Asked):
            isolated.backup.managed_backup()
        with pytest.raises(Asked):
            maintenance.cleanup(job)
    assert waits == [maintenance.SCHEDULED_WAIT_SECONDS] * 2 + [0] * 2
    # The worker calls a backup stalled that reports nothing for longer than this.
    assert maintenance.SCHEDULED_WAIT_SECONDS < maintenance.BACKUP_STALL_SECONDS


def recover(isolated, operation):
    """The command a worker runs after each backup of its own."""
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts/backup.py"), "recover", "--operation", operation],
        cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "backend")},
        capture_output=True, text=True, timeout=maintenance.MAINTENANCE_RECOVERY_TIMEOUT)


def test_a_finished_backup_is_not_failed_by_the_next_holder_of_the_lock(isolated, monkeypatch):
    """The worker asks to recover after every backup. A source expiry that took the lock the
    backup had just released made that fail, and the finished backup counted as failed."""
    isolated.backup.backup()
    (journal,) = (isolated.runtime / "maintenance-operations").glob("*.json")
    old, name, _paths = interrupted(isolated, monkeypatch, "RUNNING")
    with maintenance.maintenance_lock():
        assert recover(isolated, journal.stem).returncode == 0
        assert recover(isolated, "a" * 32).returncode == 0  # It never began.
        # One with something to reclaim needs the lock, and waits for it only so long.
        monkeypatch.setattr(isolated.backup, "RECOVERY_WAIT_SECONDS", 0.1)
        with pytest.raises(ValueError, match="maintenance.busy"):
            isolated.backup.recover_operation(old.stem)
        assert database(isolated, name)
    assert (maintenance.RECOVERY_WAIT_SECONDS + maintenance.SCRATCH_DATABASE_DROP_SECONDS
            < maintenance.MAINTENANCE_RECOVERY_TIMEOUT)
    assert recover(isolated, old.stem).returncode == 0 and database(isolated, name) is None


def test_a_stop_while_reclaiming_an_old_run_stops_the_backup(isolated, monkeypatch):
    """A stop signal raises ``InterruptedError``, an ``OSError``: it was noted as one resource
    that could not be reclaimed and the stopped backup went on."""
    backup = isolated.backup
    journal, name, (staging, files) = interrupted(isolated, monkeypatch, "RUNNING")
    remove, asked = backup._remove_owned_resource, []

    def stopped(entry, operation):
        asked.append(entry["kind"])
        if len(asked) == 1:
            raise InterruptedError("synthetic stop")
        return remove(entry, operation)

    monkeypatch.setattr(backup, "_remove_owned_resource", stopped)
    with pytest.raises(InterruptedError):
        backup.backup()
    assert asked == ["restore_database"] and not backup.completed_backups()
    # A rollback of its own goes on past a stop: the rest is still reclaimed.
    asked.clear()
    found = backup.cleanup_owned_operation(journal.stem)
    assert [entry["kind"] for entry in found["failures"]] == ["restore_database"]
    assert not staging.exists() and not files.exists() and database(isolated, name)
