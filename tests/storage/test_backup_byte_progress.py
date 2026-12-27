"""Long transfers count bytes within each object; failed capacity checks name the guard."""

import hashlib
import json
import time
from types import SimpleNamespace

import pytest
from iirp.config import settings
from iirp.db import session
from iirp.messages import decode
from iirp.models import Job
from iirp.storage import maintenance, packs

from tests.storage.test_backup_io_policy import backup  # noqa: F401
from tests.storage.test_maintenance_lifecycle import isolated, make_job  # noqa: F401


@pytest.mark.parametrize("step", ["copy", "pack", "unpack", "hash", "disk_hash"])
def test_transfers_report_bytes_before_a_single_object_finishes(
        backup, monkeypatch, tmp_path, step):  # noqa: F811
    content = hashlib.shake_256(b"synthetic large object").digest(4097)
    sha = hashlib.sha256(content).hexdigest()
    source = tmp_path / "source"
    source.write_bytes(content)
    monkeypatch.setattr(packs, "CHUNK", 128)
    monkeypatch.setattr(packs, "INLINE_BYTES", 256)
    writer = packs.PackWriter(tmp_path, "test", bounded=False)
    writer.add(sha, len(content), source)
    (pack,) = writer.close()
    readings = []
    monkeypatch.setattr(backup, "progress", lambda stage, count: readings.append((stage, count)))
    if step == "copy":
        target = tmp_path / "copy"
        packs.copy_file(source, target, bounded=False, progress=backup.byte_progress("copy"))
        assert target.read_bytes() == content
    elif step == "pack":
        writer = packs.PackWriter(tmp_path, "reported", bounded=False,
                                  progress=backup.byte_progress("pack"))
        writer.add(sha, len(content), source)
        writer.close()
    elif step == "unpack":
        target = tmp_path / "unpacked"
        assert list(packs.read_objects(pack, [sha], target=lambda _sha: target,
                                       progress=backup.byte_progress("unpack"))) == [sha]
        assert target.read_bytes() == content
    else:
        assert (backup.digest(source, "hash") if step == "hash"
                else backup._disk_digest(source)) == sha
    counts = [count for _stage, count in readings]
    assert counts and counts[-1] == (packs.read_index(pack)[sha].stored_size
                                     if step == "unpack" else len(content))
    assert counts == sorted(set(counts))
    if step not in {"hash", "disk_hash"}:
        assert len(counts) > 1
        assert counts[0] < len(content)


def test_dump_hash_reports_each_read_in_bytes(backup, monkeypatch, tmp_path):  # noqa: F811
    content = b"x" * (2 * 1024**2 + 7)
    source = tmp_path / "dump"
    source.write_bytes(content)
    readings = []
    monkeypatch.setattr(backup, "progress", lambda stage, count: readings.append((stage, count)))
    assert backup.digest(source, "restore_dump_hash") == hashlib.sha256(content).hexdigest()
    assert readings == [("restore_dump_hash:bytes", 1024**2),
                        ("restore_dump_hash:bytes", 2 * 1024**2),
                        ("restore_dump_hash:bytes", len(content))]


def test_restore_capacity_failure_records_the_guard_and_keeps_the_backup(
        isolated, monkeypatch):  # noqa: F811
    module = isolated.backup
    directory = module.backup()
    monkeypatch.setattr(settings(), "min_free_bytes", 100)
    monkeypatch.setattr(module.shutil, "disk_usage", lambda _path: SimpleNamespace(free=99))
    with pytest.raises(OSError) as raised:
        module.restore_verify(directory, discard=True)
    error = decode(str(raised.value))
    assert error["code"] == "maintenance.backup_capacity"
    assert error["params"]["free_bytes"] == 99
    assert error["params"]["reserve_bytes"] == 100
    assert error["params"]["required_bytes"] > 0
    journals = [json.loads(path.read_text())
                for path in (isolated.runtime / "maintenance-operations").glob("*.json")]
    failed = next(record for record in journals if record.get("capacity_failure"))
    assert failed["progress"]["stage"] == "restore_capacity"
    assert failed["status"] == "ROLLED_BACK" and failed["error"] == "OSError"
    assert not any(entry["kind"] == "restore_database" for entry in failed["resources"])
    job = make_job()
    details = maintenance.backup_failure(failed["id"], time.monotonic())
    reported = maintenance._backup_error("maintenance.backup_failed", job, details)
    assert reported.code == "maintenance.backup_capacity"
    assert reported.params["stage"] == "restore_capacity"
    assert reported.params["required_bytes"] == error["params"]["required_bytes"]
    with session() as s:
        assert s.get(Job, job.id).result["failure"]["capacity"] == error["params"]
    assert (directory / "database.dump").is_file()
    assert json.loads((directory / "manifest.json").read_text())["restore_verified_at"] is None


def test_zero_bytes_do_not_refresh_a_stalled_operation(backup, monkeypatch):  # noqa: F811
    readings = []
    monkeypatch.setattr(backup, "progress", lambda *args: readings.append(args))
    advanced = backup.byte_progress("copy")
    advanced(0)
    assert readings == []
    advanced(7)
    advanced(0)
    assert readings == [("copy:bytes", 7)]


def test_sparse_fingerprint_ranges_report_work_without_rows(isolated, monkeypatch):  # noqa: F811
    module = isolated.backup
    with module.connection() as conn:
        conn.execute("CREATE TABLE sparse_backup (id integer PRIMARY KEY)")
    readings = []
    monkeypatch.setattr(module, "progress", lambda stage, count: readings.append((stage, count)))
    with module.connection() as conn:
        fingerprints = module.table_fingerprints(conn, excluded=())
    assert fingerprints["sparse_backup"]["count"] == 0
    assert ("table_fingerprint:sparse_backup:ranges", 1) in readings
