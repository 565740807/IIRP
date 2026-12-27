"""Packs are deleted only once no backup references them. Moving backups to the configured
directory writes their objects as packs there, hashes every object from that disk before
the originals go, reuses what an earlier attempt wrote and clears what an interrupted move
of single files left behind."""

import hashlib
import json
import os
from datetime import timedelta
from pathlib import Path

import pytest
from iirp.api import health
from iirp.models import now
from iirp.storage import inventory, packs

from tests.storage.test_backup_flush import record, unflushed, writes
from tests.storage.test_backup_location import disks, pooled_backup, second, tree  # noqa: F401
from tests.storage.test_backup_packs import add_source, flip, manifest, pool
from tests.storage.test_maintenance_lifecycle import isolated  # noqa: F401


def sha(content):
    return hashlib.sha256(content).hexdigest()


def referenced(root):
    return {pack["name"] for directory in root.iterdir() if (directory / "manifest.json").is_file()
            for pack in manifest(directory)["packs"]}


def test_retention_deletes_only_packs_no_backup_references(isolated, monkeypatch):  # noqa: F811
    backup = isolated.backup
    root = isolated.runtime / "backups"
    add_source(b"evidence every backup keeps " * 20)
    first = backup.backup()
    add_source(b"evidence of the second week " * 20)
    backup.backup()
    add_source(b"evidence of the third week " * 20)
    third = backup.backup()
    # Retention kept two backups; the first one's pack still holds their oldest object.
    assert not first.exists()
    names = {path.name for path in pool(root).iterdir()}
    assert names == referenced(root) and len(names) == 3
    orphans = [pool(root) / f"pack-20260101T00000{n}Z-orphan-1.zpk" for n in range(3)]
    for orphan in orphans:
        orphan.write_bytes(b"a pack of an interrupted run")
    # A directory whose dump is missing is no backup, but its manifest still holds a pack.
    incomplete = root / "20260101T000000Z-incomplete"
    incomplete.mkdir()
    (incomplete / "manifest.json").write_text(json.dumps({"packs": [{"name": orphans[0].name}]}))
    monkeypatch.setattr(backup, "PACK_REMOVALS", 1)
    assert backup.prune_backups()["packs_removed"] == 1
    assert backup.prune_backups()["packs_removed"] == 1
    assert backup.prune_backups()["packs_removed"] == 0
    assert orphans[0].is_file() and not orphans[1].exists() and not orphans[2].exists()
    assert {path.name for path in pool(root).iterdir()} == names | {orphans[0].name}
    # A manifest that cannot be read: no pack counts as unreferenced.
    (incomplete / "manifest.json").write_text("{")
    assert backup.prune_backups()["packs_removed"] == 0 and orphans[0].is_file()
    assert backup.restore_verify(third, discard=True)["source_objects_verified"] == 3


def test_byte_totals_count_each_pack_once(second, monkeypatch):  # noqa: F811
    backup = second.backup
    add_source(b"compressible evidence " * 500)
    first = backup.backup()
    later = backup.backup()
    (name,) = {pack["name"] for pack in manifest(later)["packs"]}
    size = (pool(second.root) / name).stat().st_size
    dumps = sum((path / f).stat().st_size for path in (first, later)
                for f in ("database.dump", "manifest.json"))
    assert backup.backup_bytes([first, later]) == dumps + size
    assert manifest(later)["pool_bytes"] == size
    # The listing counts packs from their files, objects (uncompressed) only once.
    _cache, listed, estimate, pool_size = inventory._backups({})
    assert pool_size == size and estimate == sum(item["dump_bytes"] for item in listed) + size
    assert {item["format_version"] for item in listed} == {4}
    assert {item["pool_bytes"] for item in listed} == {size}


def test_the_forecast_counts_pack_growth_on_the_runtime_disk():
    gb = 1024**3
    base = {"name": "20261101T000000Z-a", "database_size_bytes": 10 * gb, "object_bytes": 4 * gb,
            "object_count": 0, "dump_bytes": 0, "pool_bytes": 1 * gb}
    current = now()
    base["name"] = (current - timedelta(days=10)).strftime("%Y%m%dT%H%M%SZ") + "-a"
    storage = {"free_bytes": 100 * gb, "min_free_bytes": 0, "database": 10 * gb, "bytes": 4 * gb,
               "objects": 0, "backup_list": [base], "backup_pack_bytes": 11 * gb}
    # 10 GB of packs in 10 days, on the runtime disk: 1 GB a day against 100 - 24 GB free
    # (the restore check needs two database copies and the objects unpacked).
    days, need, _free = health._disk_forecast({**storage, "backup_dir_configured": False}, current)
    assert round(days) == 76 and need == 24 * gb
    # Kept on another disk, the packs take none of this disk's space.
    assert health._disk_forecast({**storage, "backup_dir_configured": True}, current) is None


def assert_moved(disks, names, contents):  # noqa: F811
    """Each moved backup is format 4 in the configured directory, every object in a pack
    there; nothing is left in the volume."""
    for name in names:
        data = manifest(disks.root / name)
        assert data["format_version"] == 4 and not (disks.root / name / "objects").exists()
        assert disks.backup.backup_integrity((None, disks.root / name, {})) is True
    found = {}
    for path in pool(disks.root).iterdir():
        out = disks.root.parent / "read"
        out.mkdir(exist_ok=True)
        for digest in packs.read_objects(path, packs.read_index(path), target=lambda s: out / s):
            found[digest] = (out / digest).read_bytes()
    assert found == {sha(content): content for content in contents}
    assert not disks.volume.exists() or not [p for p in disks.volume.rglob("*") if p.is_file()]


def test_moving_packs_single_files_and_removes_the_originals(disks):  # noqa: F811
    contents = [b"shared evidence", b"only in the older backup", b"new this week"]
    older = pooled_backup(disks.volume, 8, contents[:2])
    newer = pooled_backup(disks.volume, 1, [contents[0], contents[2]])
    (disks.root / "notes.txt").write_text("the disk owner's file")
    report = disks.backup.move_backups()
    assert report["moved"] == [newer.name, older.name] and report["leftovers_removed"] == 0
    assert_moved(disks, [older.name, newer.name], contents)
    (name,) = {path.name for path in pool(disks.root).iterdir()}
    assert manifest(disks.root / older.name)["packs"][0]["name"] == name
    # Back to the volume (the rollback): packs are copied whole, the owner's file stays.
    disks.backup.move_backups(back=True)
    assert {path.name for path in pool(disks.volume).iterdir()} == {name}
    assert [entry[1].name for entry in disks.backup.completed_backups(disks.volume)] == [
        newer.name, older.name]
    assert tree(disks.root) == {"notes.txt": b"the disk owner's file"}


def test_a_failed_move_leaves_the_originals_and_a_rerun_reuses_the_packs(disks, monkeypatch):  # noqa: F811
    contents = [b"evidence one", b"evidence two", b"evidence three"]
    pooled_backup(disks.volume, 8, contents[:2])
    pooled_backup(disks.volume, 1, contents[1:])
    original = tree(disks.volume)
    copy = disks.backup._move_copy
    calls = []

    def interrupted(*args):
        calls.append(args)
        if len(calls) == 2:
            raise OSError("interrupted after the first manifest")
        copy(*args)

    monkeypatch.setattr(disks.backup, "_move_copy", interrupted)
    with pytest.raises(OSError):
        disks.backup.move_backups()
    assert tree(disks.volume) == original
    (pack,) = pool(disks.root).iterdir()
    identity = pack.stat().st_ino
    monkeypatch.setattr(disks.backup, "_move_copy", copy)
    disks.backup.move_backups()
    # The pack written before the interruption is read again and reused, not rewritten.
    assert [path.stat().st_ino for path in pool(disks.root).iterdir()] == [identity]
    assert not list(disks.root.glob(".pool-staging-*"))
    assert_moved(disks, [entry[1].name for entry in disks.backup.completed_backups()], contents)


def test_stopping_a_move_rolls_back_its_staged_pack(disks, monkeypatch):  # noqa: F811
    pooled_backup(disks.volume, 8, [b"evidence one", b"evidence two"])
    original = tree(disks.volume)
    add = packs.PackWriter.add

    def stop_after_one(writer, *args):
        if writer.written:
            disks.backup.stopped(15, None)
        return add(writer, *args)

    # SIGTERM (``stopped``) while the pack is still being written.
    monkeypatch.setattr(packs.PackWriter, "add", stop_after_one)
    with pytest.raises(InterruptedError):
        disks.backup.move_backups()
    assert tree(disks.volume) == original
    assert not list(disks.root.glob(".pool-staging-*")) and not list(disks.root.rglob("*.zpk"))
    (journal,) = (disks.runtime / "maintenance-operations").glob("*.json")
    assert json.loads(journal.read_text())["status"] == "ROLLED_BACK"


def test_a_damaged_pack_of_an_earlier_attempt_is_not_reused(disks, monkeypatch):  # noqa: F811
    contents = [b"evidence one " * 30, b"evidence two " * 30]
    pooled_backup(disks.volume, 8, contents)
    with monkeypatch.context() as patch, pytest.raises(OSError):
        patch.setattr(disks.backup, "_move_copy", lambda *_args: (_ for _ in ()).throw(
            OSError("interrupted before the manifests")))
        disks.backup.move_backups()
    (earlier,) = pool(disks.root).iterdir()
    entry = packs.read_index(earlier)[sha(contents[1])]
    flip(earlier, entry.offset + packs.RECORD.size + entry.stored_size // 2)
    disks.backup.move_backups()
    located = {entry["sha256"]: entry["pack"]
               for entry in manifest(next(disks.root.glob("2026*")))["objects"]}
    # The damaged object is packed again; the intact one is reused from the earlier pack.
    assert located[sha(contents[0])] == earlier.name != located[sha(contents[1])]
    assert disks.backup.backup_integrity((None, next(disks.root.glob("2026*")), {})) is True
    journal = max((disks.runtime / "maintenance-operations").glob("*.json"),
                  key=lambda path: path.stat().st_mtime)
    assert json.loads(journal.read_text())["damaged"][0]["pack"] == earlier.name


@pytest.mark.parametrize("damage", ["source", "copy"])
def test_an_object_that_does_not_match_leaves_the_originals(disks, monkeypatch, damage):  # noqa: F811
    directory = pooled_backup(disks.volume, 8, [b"evidence one", b"evidence two"])
    damaged = sha(b"evidence two")
    if damage == "source":
        # The volume's file no longer matches its manifest.
        pooled = disks.volume / "object-pool" / "objects" / damaged[:2] / damaged
        pooled.write_bytes(b"evidence 2")
    else:
        seal = packs.PackWriter._seal

        def damaged_seal(writer):
            writer.output.stream.seek(len(packs.HEADER) + packs.RECORD.size)
            writer.output.stream.write(b"!")
            writer.output.stream.seek(0, os.SEEK_END)
            seal(writer)

        monkeypatch.setattr(packs.PackWriter, "_seal", damaged_seal)
    original = tree(disks.volume)
    with pytest.raises(ValueError, match="originals are unchanged" if damage == "source" else "pack"):
        disks.backup.move_backups()
    assert tree(disks.volume) == original
    assert disks.backup.completed_backups() == []
    assert not list(disks.root.rglob("*.zpk")) and not list(disks.root.glob(".pool-staging-*"))
    assert directory.is_dir()


def test_leftovers_of_an_interrupted_single_file_move_are_cleared(disks, monkeypatch):  # noqa: F811
    contents = [b"evidence one", b"evidence two", b"evidence three"]
    older = pooled_backup(disks.volume, 8, contents[:2])
    newer = pooled_backup(disks.volume, 1, contents[1:])
    # What the earlier move wrote before it was stopped: the older backup's objects linked
    # into the pool, its dump half copied, and one object of the newer backup.
    leftover = disks.root / older.name
    for content in contents[:2]:
        relative = Path("objects") / sha(content)[:2] / sha(content)
        (disks.root / "object-pool" / relative).parent.mkdir(parents=True, exist_ok=True)
        (disks.root / "object-pool" / relative).write_bytes(content)
        (leftover / relative).parent.mkdir(parents=True, exist_ok=True)
        os.link(disks.root / "object-pool" / relative, leftover / relative)
    (leftover / "database.dump.partial").write_bytes(b"dump of")
    # A copied dump of the earlier format and its manifest: not a backup once it is gone.
    (leftover / "database.dump").write_bytes((older / "database.dump").read_bytes())
    (leftover / "manifest.json").write_text("{}")
    dump = (leftover / "database.dump").stat().st_ino
    third = Path("objects") / sha(contents[2])[:2] / (sha(contents[2]) + ".partial")
    (disks.root / "object-pool" / third).parent.mkdir(parents=True, exist_ok=True)
    (disks.root / "object-pool" / third).write_bytes(b"evid")
    # Not written by a move: kept.
    (leftover / "owner-notes.txt").write_text("the disk owner's file")
    unknown = disks.root / "object-pool" / "objects" / "ff" / ("f" * 64)
    unknown.parent.mkdir(parents=True)
    unknown.write_bytes(b"not named by any moved backup")
    monkeypatch.setattr(disks.backup, "FLUSH_FILES", 2)
    events = record(disks.backup, monkeypatch, disks.root)
    report = disks.backup.move_backups()
    assert report["leftovers_removed"] == 7
    # The whole dump hashed equal and was kept, not copied again.
    assert (leftover / "database.dump").stat().st_ino == dump
    # Each removal counts against the flush budget.
    assert writes(events) >= 6 and unflushed(events)[0] <= 2
    assert (leftover / "owner-notes.txt").is_file() and unknown.is_file()
    assert sorted(path.name for path in leftover.iterdir()) == [
        "database.dump", "manifest.json", "owner-notes.txt"]
    assert sorted(path.name for path in (disks.root / "object-pool").iterdir()) == [
        "objects", "packs"]
    assert manifest(disks.root / newer.name)["format_version"] == 4


def test_moving_writes_within_the_flush_budget(disks, monkeypatch):  # noqa: F811
    monkeypatch.setattr(packs, "SYNC_BYTES", 300)
    monkeypatch.setattr(packs, "CHUNK", 100)
    contents = [os.urandom(120 + number) for number in range(12)]
    pooled_backup(disks.volume, 8, contents[:8])
    pooled_backup(disks.volume, 1, contents[6:])
    sizes, fdatasync = [], os.fdatasync
    monkeypatch.setattr(os, "fdatasync", lambda fd: sizes.append(
        (os.readlink(f"/proc/self/fd/{fd}"), os.fstat(fd).st_size)) or fdatasync(fd))
    disks.backup.move_backups()
    pack = [size for path, size in sizes if path.endswith(".zpk")]
    # Forced to disk every 300 bytes, at most one record (up to 180 bytes) more.
    assert len(pack) >= 6 and max(b - a for a, b in zip([0] + pack, pack)) < 300 + 180
    sizes.clear()
    disks.backup.move_backups(back=True)
    # Into the runtime disk: each copied file is forced to disk once, when complete.
    assert len([path for path, _size in sizes if path.endswith(".zpk")]) == 1


def test_the_dump_and_the_manifest_are_written_within_the_budget(second, monkeypatch):  # noqa: F811
    monkeypatch.setattr(packs, "SYNC_BYTES", 2000)
    monkeypatch.setattr(packs, "CHUNK", 1000)
    synced, fdatasync = {}, os.fdatasync

    def record(fd):
        synced.setdefault(os.readlink(f"/proc/self/fd/{fd}"), []).append(os.fstat(fd).st_size)
        fdatasync(fd)

    monkeypatch.setattr(os, "fdatasync", record)
    for number in range(20):
        add_source(b"evidence %d " % number * 20)
    directory = second.backup.backup()
    for path in (directory / "database.dump", directory / "manifest.json.partial"):
        sizes = synced[str(path)]
        assert len(sizes) >= 2 and max(b - a for a, b in zip([0] + sizes, sizes)) < 2000 + 1000
