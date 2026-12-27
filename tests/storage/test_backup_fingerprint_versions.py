"""Backups record which table fingerprints they hold; restore verification recomputes that
version, so backups made before version 2 verify exactly as they did."""
import json

import pytest

from tests.storage.test_maintenance_lifecycle import isolated as isolated
from tests.storage.test_maintenance_lifecycle import seed_results


def manifest(directory):
    return json.loads((directory / "manifest.json").read_text())


def backed_up_with_version_1(isolated, monkeypatch):
    """A backup whose manifest is rewritten the way backups before version 2 wrote it: no
    version and version-1 fingerprints, taken from the backup's own snapshot."""
    backup, ordered = isolated.backup, []
    original = backup.table_fingerprints

    def both(conn, excluded=None):
        ordered.append(original(conn, excluded, version=1))
        return original(conn, excluded)

    monkeypatch.setattr(backup, "table_fingerprints", both)
    directory = backup.backup()
    monkeypatch.setattr(backup, "table_fingerprints", original)
    recorded = manifest(directory)
    del recorded["table_fingerprint_version"]
    recorded["table_fingerprints"] = ordered[0]
    (directory / "manifest.json").write_text(json.dumps(recorded))
    return directory, recorded


def test_backup_records_version_2_and_its_restore_verifies(isolated):
    seed_results(count=2)
    directory = isolated.backup.backup()
    recorded = manifest(directory)
    assert recorded["table_fingerprint_version"] == 2
    assert {tuple(sorted(facts)) for facts in recorded["table_fingerprints"].values()} == {
        ("count", "lthash")}
    report = isolated.backup.restore_verify(directory, discard=True)
    assert report["fact_hashes_verified"] == len(recorded["table_fingerprints"]) > 20


def test_backup_before_version_2_verifies_with_its_own_fingerprints(isolated, monkeypatch):
    seed_results(count=2)
    directory, recorded = backed_up_with_version_1(isolated, monkeypatch)
    assert {tuple(sorted(facts)) for facts in recorded["table_fingerprints"].values()} == {
        ("count", "sha256")}
    report = isolated.backup.restore_verify(directory, discard=True)
    assert report["fact_hashes_verified"] == len(recorded["table_fingerprints"]) > 20


def test_backup_before_version_2_still_fails_on_a_different_row(isolated, monkeypatch):
    seed_results(count=2)
    directory, recorded = backed_up_with_version_1(isolated, monkeypatch)
    original = isolated.backup.pg_command

    def changed(tool, database, *args, **options):
        original(tool, database, *args, **options)
        with isolated.backup.connection(database) as conn:
            conn.execute("UPDATE analysis_result SET data='{}'::jsonb"
                         " WHERE id=(SELECT min(id) FROM analysis_result)")

    monkeypatch.setattr(isolated.backup, "pg_command", changed)
    with pytest.raises(ValueError, match="事实内容哈希"):
        isolated.backup.restore_verify(directory, discard=True)


@pytest.mark.parametrize("version", [2, 3])
def test_fingerprints_are_never_read_as_another_version(isolated, monkeypatch, version):
    seed_results(count=2)
    directory, recorded = backed_up_with_version_1(isolated, monkeypatch)
    recorded["table_fingerprint_version"] = version
    (directory / "manifest.json").write_text(json.dumps(recorded))
    with pytest.raises(ValueError, match="事实内容哈希" if version == 2 else "备份格式"):
        isolated.backup.restore_verify(directory, discard=True)
