"""Backup object packs: written once in order, read back object by object, each object
hashed; damage names the pack and the object. Backups reference earlier packs and write
only new objects; backups of the earlier format (one file per object) still verify and
restore."""

import hashlib
import json
import os
from pathlib import Path

import pytest
from iirp.db import session
from iirp.models import SourceObject
from iirp.storage import packs
from iirp.storage.objects import save_object

from tests.storage.test_backup_location import second  # noqa: F401
from tests.storage.test_maintenance_lifecycle import as_format_3, isolated  # noqa: F401


def sha(content):
    return hashlib.sha256(content).hexdigest()


def write_pack(directory, contents, *, bounded=False, stem="20261110T000000Z-test"):
    """Pack ``contents`` from files in ``directory``; returns the sealed pack paths."""
    writer = packs.PackWriter(directory, stem, bounded=bounded)
    for number, content in enumerate(contents):
        source = directory / f"source-{number}"
        source.write_bytes(content)
        writer.add(sha(content), len(content), source)
    return writer.close()


def read_all(path, target=None):
    index = packs.read_index(path)
    return list(packs.read_objects(path, index, target=target))


CONTENTS = [b"<SEC-DOCUMENT>" + b"form 4 filing " * 400, os.urandom(3000), b"", b"short"]


def test_a_pack_reads_back_every_object_by_its_trailing_index(tmp_path):
    (path,) = write_pack(tmp_path, CONTENTS)
    assert packs.NAME.fullmatch(path.name)
    index = packs.read_index(path)
    assert set(index) == {sha(content) for content in CONTENTS}
    # Text is compressed; random bytes zstd cannot shrink are stored as they are.
    assert index[sha(CONTENTS[0])].codec == packs.ZSTD
    assert index[sha(CONTENTS[0])].stored_size < len(CONTENTS[0]) / 10
    assert index[sha(CONTENTS[1])].codec == packs.NONE
    out = tmp_path / "out"
    out.mkdir()
    assert sorted(read_all(path, target=lambda name: out / name)) == sorted(index)
    assert all((out / sha(content)).read_bytes() == content for content in CONTENTS)


def test_large_objects_are_streamed_and_packs_roll_over(tmp_path, monkeypatch):
    monkeypatch.setattr(packs, "INLINE_BYTES", 1000)
    monkeypatch.setattr(packs, "CHUNK", 700)
    monkeypatch.setattr(packs, "PACK_MAX_BYTES", 4000)
    # Random bytes: zstd cannot shrink them, so three records fill a pack.
    contents = [os.urandom(1500) for _ in range(6)]
    paths = write_pack(tmp_path, contents)
    assert len(paths) > 1 and [path.name for path in paths] == sorted(path.name for path in paths)
    found = {}
    for path in paths:
        found.update(dict.fromkeys(read_all(path), path.name))
    assert set(found) == {sha(content) for content in contents}


@pytest.mark.parametrize("inline", [True, False])
def test_a_source_that_differs_from_its_hash_is_refused(tmp_path, monkeypatch, inline):
    monkeypatch.setattr(packs, "INLINE_BYTES", 10**6 if inline else 4)
    source = tmp_path / "source"
    writer = packs.PackWriter(tmp_path, "x", bounded=False)
    for recorded, now in ((b"original", b"changed after it was recorded"),
                          (b"original", b"0riginal"), (b"original text", b"original")):
        source.write_bytes(now)
        with pytest.raises(ValueError, match="differs"):
            writer.add(sha(recorded), len(recorded), source)


def flip(path, offset):
    data = bytearray(path.read_bytes())
    data[offset] ^= 0xFF
    path.chmod(0o600)
    path.write_bytes(bytes(data))


@pytest.mark.parametrize("where", ["content", "stored", "record", "index", "trailer", "truncated"])
def test_damage_names_the_pack_and_the_object(tmp_path, where):
    (path,) = write_pack(tmp_path, CONTENTS)
    index = packs.read_index(path)
    # "stored": bytes kept as they are, where only the object's hash finds the damage.
    target = sha(CONTENTS[1 if where == "stored" else 0])
    entry = index[target]
    if where in ("content", "stored"):
        flip(path, entry.offset + packs.RECORD.size + entry.stored_size // 2)
    elif where == "record":
        flip(path, entry.offset + 10)
    elif where == "index":
        flip(path, path.stat().st_size - packs.TRAILER.size - 5)
    elif where == "trailer":
        flip(path, path.stat().st_size - 1)
    else:
        os.truncate(path, path.stat().st_size - 3)
    with pytest.raises(packs.PackError) as raised:
        list(packs.read_objects(path, index))
    assert raised.value.pack == path.name
    assert raised.value.sha256 == (target if where in ("content", "stored", "record") else None)
    assert path.name in str(raised.value)
    # Collected instead of raised: the other objects still read, the damaged one is named.
    damaged = []
    read = list(packs.read_objects(path, index, damaged=damaged))
    assert target in {error.sha256 for error in damaged} and target not in read
    if raised.value.sha256:
        assert len(read) == len(CONTENTS) - 1


def test_bounded_writes_keep_at_most_the_budget_unsynced(tmp_path, monkeypatch):
    monkeypatch.setattr(packs, "SYNC_BYTES", 2000)
    monkeypatch.setattr(packs, "CHUNK", 500)
    synced, dropped = [], []
    fdatasync, fadvise = os.fdatasync, os.posix_fadvise
    monkeypatch.setattr(os, "fdatasync",
                        lambda fd: synced.append(os.fstat(fd).st_size) or fdatasync(fd))
    monkeypatch.setattr(os, "posix_fadvise", lambda fd, *a: dropped.append(fd) or fadvise(fd, *a))
    contents = [os.urandom(700) for _ in range(20)]
    (path,) = write_pack(tmp_path, contents, bounded=True)
    sizes = synced + [path.stat().st_size]
    # One record past the budget at most; every sync also drops the written pages.
    assert len(synced) >= 7 and max(b - a for a, b in zip([0] + sizes, sizes)) < 2000 + 800
    assert len(dropped) >= len(synced)
    other = tmp_path / "unbounded"
    other.mkdir()
    synced.clear()
    write_pack(other, contents, bounded=False)
    # Unbounded (the runtime disk): forced to disk once, when sealed.
    assert len(synced) == 1


def add_source(content):
    source = save_object(content, "text/plain")
    with session() as s, s.begin():
        s.add(SourceObject(**source))
    return source


def manifest(directory):
    return json.loads((directory / "manifest.json").read_text())


def pool(root):
    return root / "object-pool" / "packs"


def assert_one_entry_per_stage(backup):
    # Byte progress shares its step's name, so the log does not grow with the object count.
    names = [name for name, _start in backup._STAGE_LOG]
    for step in ("existing_backup_verified", "restore_backup_verified", "restore_objects_copied"):
        assert names.count(step) <= 1, names


def test_each_backup_packs_only_objects_no_earlier_pack_holds(second, monkeypatch):  # noqa: F811
    backup = second.backup
    for number in range(5):
        add_source(b"filing %d " % number * 50)
    first = backup.backup()
    add_source(b"a filing of the next week " * 50)
    later = backup.backup()
    old, new = manifest(first), manifest(later)
    assert old["format_version"] == new["format_version"] == 4
    (first_pack,) = {entry["pack"] for entry in old["objects"]}
    (added,) = {pack["name"] for pack in new["packs"]} - {first_pack}
    assert {entry["pack"] for entry in new["objects"]} == {first_pack, added}
    assert len(packs.read_index(pool(second.root) / added)) == 1
    # Only a dump and a manifest in each backup directory; the packs are compressed.
    assert sorted(path.name for path in later.iterdir()) == ["database.dump", "manifest.json"]
    assert all(pack["bytes"] == (pool(second.root) / pack["name"]).stat().st_size
               for pack in new["packs"])
    assert sum(pack["bytes"] for pack in old["packs"]) < sum(e["byte_size"] for e in old["objects"])
    assert (pool(second.root) / first_pack).stat().st_mode & 0o777 == 0o440
    assert not list(second.root.glob(".pool-staging-*"))
    backup._STAGE_LOG.clear()
    report = backup.restore_verify(later, discard=True)
    assert report["source_objects_verified"] == 7
    assert_one_entry_per_stage(backup)


def test_a_damaged_object_is_reported_and_written_again(isolated):  # noqa: F811
    backup = isolated.backup
    source = add_source(b"evidence a later bit flip damages " * 40)
    add_source(b"evidence that stays intact " * 40)
    first = backup.backup()
    name = {e["pack"] for e in manifest(first)["objects"]}.pop()
    path = pool(isolated.runtime / "backups") / name
    entry = packs.read_index(path)[source["sha256"]]
    flip(path, entry.offset + packs.RECORD.size + entry.stored_size // 2)
    assert backup.backup_integrity((None, first, {})) is False
    result = backup.managed_backup()
    (damage,) = result["damaged"]
    assert (damage["pack"], damage["object"]) == (name, source["sha256"])
    objects = {e["sha256"]: e["pack"] for e in manifest(Path(result["backup_path"]))["objects"]}
    assert objects[source["sha256"]] != name and len(set(objects.values())) == 2
    assert result["verified"] is True
    # The earlier backup still names its damaged pack: restoring it fails and says where.
    with pytest.raises(packs.PackError, match=source["sha256"]):
        backup.restore_verify(first, discard=True)
    journals = [json.loads(p.read_text())
                for p in (isolated.runtime / "maintenance-operations").glob("*.json")]
    assert any(record.get("damaged") == [damage] and record["status"] == "ROLLED_BACK"
               for record in journals)


def test_a_new_pack_that_does_not_read_back_is_never_published(isolated, monkeypatch):  # noqa: F811
    backup = isolated.backup
    add_source(b"the original must survive a damaged pack " * 20)
    seal = packs.PackWriter._seal

    def damaged_seal(writer):
        writer.output.stream.seek(len(packs.HEADER) + packs.RECORD.size)
        writer.output.stream.write(b"\x00\x00\x00")
        writer.output.stream.seek(0, os.SEEK_END)
        seal(writer)

    monkeypatch.setattr(packs.PackWriter, "_seal", damaged_seal)
    with pytest.raises(packs.PackError):
        backup.backup()
    root = isolated.runtime / "backups"
    assert not list(pool(root).glob("*")) and not list(root.glob(".pool-staging-*"))
    assert backup.completed_backups() == []


def test_backups_of_the_earlier_format_still_verify_and_restore(isolated):  # noqa: F811
    backup = isolated.backup
    source = add_source(b"evidence kept as a single file " * 30)
    directory = backup.backup()
    as_format_3(directory, isolated.runtime)
    backup._STAGE_LOG.clear()
    assert backup.backup_integrity((None, directory, {})) is True
    report = backup.restore_verify(directory, discard=True)
    assert report["source_objects_verified"] == 1
    assert_one_entry_per_stage(backup)
    # The next backup packs every object again; the earlier backup keeps its files.
    later = backup.backup()
    assert manifest(later)["format_version"] == 4
    assert (directory / source["relative_path"]).is_file()
    (directory / source["relative_path"]).write_bytes(b"damaged")
    assert backup.backup_integrity((None, directory, {})) is False
