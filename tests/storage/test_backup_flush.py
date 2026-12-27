"""Bulk writes into a configured backup directory are flushed within a budget, so a slow
second disk cannot fill the kernel's dirty pages for every writer on the host; the
runtime disk, which holds the database, is never flushed by it."""

import os

from iirp.db import session
from iirp.models import SourceObject
from iirp.storage import packs
from iirp.storage.objects import save_object

from tests.storage.test_backup_location import second  # noqa: F401
from tests.storage.test_maintenance_lifecycle import isolated  # noqa: F401


def record(backup, monkeypatch, root):
    """Events in order: the size of each counted write under ``root``, None for a flush."""
    events, flush, count = [], backup.filesystem_sync, backup.flushed
    monkeypatch.setitem(backup._UNFLUSHED, "bytes", 0)
    monkeypatch.setitem(backup._UNFLUSHED, "files", 0)

    def counted(path, size=0):
        if path.is_relative_to(root):
            events.append(size)
        count(path, size)

    def synced(path):
        if path.is_relative_to(root):
            events.append(None)
        return flush(path)

    monkeypatch.setattr(backup, "flushed", counted)
    monkeypatch.setattr(backup, "filesystem_sync", synced)
    return events


def writes(events):
    return sum(event is not None for event in events)


def unflushed(events):
    """The most files and the most bytes written between two flushes."""
    runs, current = [], []
    for event in events + [None]:
        if event is None:
            runs.append(current)
            current = []
        else:
            current.append(event)
    return max(len(run) for run in runs), max(sum(run) for run in runs)


def add_source(content):
    with session() as s, s.begin():
        s.add(SourceObject(**save_object(content, "text/plain")))


def synced_sizes(monkeypatch):
    """The size of each pack file whenever it is forced to disk."""
    sizes, fdatasync = [], os.fdatasync

    def record(fd):
        if os.readlink(f"/proc/self/fd/{fd}").endswith(".zpk"):
            sizes.append(os.fstat(fd).st_size)
        fdatasync(fd)

    monkeypatch.setattr(os, "fdatasync", record)
    return sizes


def test_a_backup_writes_its_packs_within_the_budget(second, monkeypatch):  # noqa: F811
    backup = second.backup
    monkeypatch.setattr(packs, "SYNC_BYTES", 400)
    monkeypatch.setattr(packs, "CHUNK", 100)
    for number in range(30):
        add_source(os.urandom(90 + number))
    events = record(backup, monkeypatch, second.root)
    sizes = synced_sizes(monkeypatch)
    result = backup.managed_backup()
    assert result["restore_verified_at"]
    # One pack, forced to disk every 400 bytes: at most one record (header and up to 120
    # bytes) more. No file per object is written into the directory.
    assert len(sizes) >= 8 and max(b - a for a, b in zip(sizes, sizes[1:])) < 400 + 170
    assert writes(events) == 0


def test_the_runtime_disk_is_flushed_only_to_publish(isolated, monkeypatch):  # noqa: F811
    backup = isolated.backup
    monkeypatch.setattr(backup, "FLUSH_FILES", 1)
    monkeypatch.setattr(packs, "SYNC_BYTES", 10)
    for number in range(5):
        add_source(b"filing %03d " % number + b"x" * 64)
    synced = []
    flush = backup.filesystem_sync
    monkeypatch.setattr(backup, "filesystem_sync", lambda path: synced.append(path) or flush(path))
    sizes = synced_sizes(monkeypatch)
    backup.managed_backup()
    # durable_objects: the restore copy; the new pack is forced to disk once, when sealed.
    assert len(synced) == 1 and len(sizes) == 1
