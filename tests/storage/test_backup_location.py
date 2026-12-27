"""Backups kept in a configured directory on another disk (IIRP_BACKUP_DIR)."""

import hashlib
import json
import os
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from iirp.api import health
from iirp.config import settings
from iirp.db import session
from iirp.messages import decode
from iirp.models import SourceObject, now
from iirp.storage import backup_location
from iirp.storage.backup_location import BackupLocationError
from iirp.storage.objects import save_object

from tests.storage.test_maintenance_lifecycle import isolated, synthetic_backup  # noqa: F401


@pytest.fixture
def second(isolated, monkeypatch, tmp_path_factory):  # noqa: F811
    root = tmp_path_factory.mktemp("second-disk") / "IIRP" / "backups"
    root.mkdir(parents=True)
    monkeypatch.setenv("IIRP_BACKUP_DIR", str(root))
    settings.cache_clear()
    real = backup_location.disk_id
    # Both trees share the test filesystem; the configured root counts as another disk.
    monkeypatch.setattr(backup_location, "disk_id", lambda path: -1 if path == root else real(path))
    with session() as s, s.begin():
        s.add(SourceObject(**save_object(b"synthetic evidence for a second-disk backup", "text/plain")))
    yield SimpleNamespace(root=root, backup=isolated.backup, runtime=isolated.runtime)
    root.chmod(0o755) if root.exists() else None


def limit(monkeypatch, value):
    monkeypatch.setenv("IIRP_BACKUP_MAX_BYTES", str(value))
    settings.cache_clear()


def test_a_configured_directory_takes_the_whole_backup(second):
    result = second.backup.managed_backup()
    directory = Path(result["backup_path"])
    assert directory.parent == second.root
    assert result["verified"] is True and result["restore_verified_at"]
    (pack,) = (second.root / "object-pool" / "packs").iterdir()
    # Nothing of the backup is on the primary disk; the restore check's report stays there.
    assert not (second.runtime / "backups").exists()
    assert list((second.runtime / "restores").glob("*-report.json"))
    # Shared with the directory's group, so the disk's owner can read and remove backups.
    assert directory.stat().st_mode & 0o777 == 0o770
    assert pack.stat().st_mode & 0o777 == 0o440 and pack.parent.stat().st_mode & 0o070
    assert (directory / "manifest.json").stat().st_mode & 0o070
    assert health._backup_location({}) == []


@pytest.mark.parametrize("reason", ["missing", "read_only", "same_disk"])
def test_an_unusable_directory_fails_the_backup_and_writes_nothing(second, monkeypatch, reason):
    if reason == "missing":
        second.root.rmdir()
    elif reason == "read_only":
        second.root.chmod(0o555)
    else:
        # Docker created the missing host directory on the primary disk.
        monkeypatch.setattr(backup_location, "disk_id", lambda path: 1)
    for run in (second.backup.managed_backup, second.backup.backup):
        with pytest.raises(BackupLocationError) as raised:
            run()
        assert raised.value.reason == reason
    # Never a fallback to the runtime directory, never a created root.
    assert not (second.runtime / "backups").exists()
    assert not (second.runtime / "restores").exists()
    assert (not second.root.exists()) if reason == "missing" else list(second.root.iterdir()) == []
    (group,) = health._backup_location({})
    assert group["key"] == "backup_location" and group["severity"] == "warning"
    assert decode(group["message"])["code"] == "health.backup_location_" + reason


def test_unset_keeps_backups_in_the_runtime_directory(isolated):  # noqa: F811
    assert not backup_location.configured() and backup_location.problem() is None
    assert settings().backups_dir == isolated.runtime / "backups"
    directory = isolated.backup.backup()
    assert directory.parent == isolated.runtime / "backups"
    assert directory.stat().st_mode & 0o777 == 0o700
    assert health._backup_location({"backups": 10**15, "backup_max_bytes": None}) == []


def test_retention_removes_only_backups_and_keeps_other_files(second):
    stamp = now() - timedelta(hours=1)
    paths = [synthetic_backup(second.root, stamp - timedelta(days=day), verified=True)
             for day in range(4)]
    (second.root / "notes.txt").write_text("the disk owner's file")
    other = second.root / "20260101T000000Z-user-folder"
    other.mkdir()
    (other / "keep.txt").write_text("not a backup: no manifest or dump")
    report = second.backup.prune_backups()
    assert sorted(report["removed"]) == sorted(path.name for path in paths[2:])
    assert [path.exists() for path in paths] == [True, True, False, False]
    assert (second.root / "notes.txt").read_text() == "the disk owner's file"
    assert (other / "keep.txt").is_file()
    assert not list(second.root.glob(".trash-*/*"))


def test_retention_keeps_the_directory_within_its_limit(second, monkeypatch):
    stamp = now() - timedelta(hours=1)
    # The newest backup was published by an interrupted run and is not verified yet.
    paths = [synthetic_backup(second.root, stamp - timedelta(days=day), verified=day > 0)
             for day in range(4)]
    backup = second.backup
    limit(monkeypatch, backup.backup_bytes(paths[:2]))
    report = backup.prune_backups()
    assert report["kept"] == sorted(path.name for path in paths[:2])
    # Below what the newest and the newest verified backup take, both still stay.
    limit(monkeypatch, 1)
    assert backup.prune_backups()["kept"] == sorted(path.name for path in paths[:2])


def test_a_backup_that_would_pass_the_limit_fails_before_writing(second, monkeypatch):
    synthetic_backup(second.root, now() - timedelta(days=1), verified=True)
    before = sorted(path.name for path in second.root.iterdir())
    limit(monkeypatch, 4096)
    with pytest.raises(OSError, match="超过上限"):
        second.backup.backup()
    assert sorted(path.name for path in second.root.iterdir()) == before


def test_health_warns_as_backups_near_their_limit(second):
    assert health._backup_location({"backups": 89, "backup_max_bytes": 100}) == []
    (group,) = health._backup_location({"backups": 90, "backup_max_bytes": 100})
    assert group["key"] == "backup_space"
    assert decode(group["message"]) == {"code": "health.backup_space",
                                        "params": {"used": 90, "limit": 100}}


@pytest.fixture
def disks(tmp_path, monkeypatch):
    runtime, root = tmp_path / "runtime", tmp_path / "second-disk" / "IIRP" / "backups"
    runtime.mkdir()
    root.mkdir(parents=True)
    monkeypatch.setenv("IIRP_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("IIRP_BACKUP_DIR", str(root))
    settings.cache_clear()
    real = backup_location.disk_id
    monkeypatch.setattr(backup_location, "disk_id", lambda path: -1 if path == root else real(path))
    from scripts import backup

    yield SimpleNamespace(runtime=runtime, volume=runtime / "backups", root=root, backup=backup)
    settings.cache_clear()


def pooled_backup(root, day, contents):
    """A complete backup in ``root`` whose objects hard-link ``root``'s pool."""
    stamp = now().replace(microsecond=0) - timedelta(days=day)
    directory = root / (stamp.strftime("%Y%m%dT%H%M%SZ") + f"-{day:012x}")
    objects = []
    for content in contents:
        sha = hashlib.sha256(content).hexdigest()
        relative = f"objects/{sha[:2]}/{sha}"
        pooled = root / "object-pool" / relative
        pooled.parent.mkdir(parents=True, exist_ok=True)
        if not pooled.exists():
            pooled.write_bytes(content)
        (directory / relative).parent.mkdir(parents=True, exist_ok=True)
        os.link(pooled, directory / relative)
        objects.append({"sha256": sha, "relative_path": relative, "byte_size": len(content)})
    dump = b"dump of day %d" % day
    (directory / "database.dump").write_bytes(dump)
    (directory / "manifest.json").write_text(json.dumps({
        "format_version": 3, "created_at": directory.name, "completed_at": stamp.isoformat(),
        "database_sha256": hashlib.sha256(dump).hexdigest(), "objects": objects,
        "restore_verified_at": (stamp + timedelta(hours=1)).isoformat()}, indent=2))
    return directory


def tree(root):
    return {str(path.relative_to(root)): path.read_bytes()
            for path in sorted(root.rglob("*")) if path.is_file()}


def test_moving_into_an_unusable_directory_changes_nothing(disks):
    pooled_backup(disks.volume, 8, [b"evidence"])
    original = tree(disks.volume)
    disks.root.rmdir()
    with pytest.raises(BackupLocationError):
        disks.backup.move_backups()
    assert tree(disks.volume) == original and not disks.root.exists()
