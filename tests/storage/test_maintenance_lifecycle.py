"""Small isolated restore smoke test; does not claim full F acceptance."""

import hashlib
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from freezegun import freeze_time
from iirp.analysis.calendar import ET, sessions
from iirp.config import ROOT
from iirp.db import engine, session
from iirp.jobs import schedule
from iirp.jobs.batches import defaults
from iirp.jobs.queue import claim, control, fenced
from iirp.models import (
    AnalysisRequest,
    AnalysisResult,
    Batch,
    BatchJob,
    CollectionStrategy,
    ExportManifest,
    FeedSession,
    Job,
    MaintenanceRun,
    Policy,
    RequestScope,
    Security,
    SourceObject,
    now,
)
from iirp.storage import maintenance
from iirp.storage.objects import save_object
from psycopg import sql
from sqlalchemy import event, func, select
from sqlalchemy.exc import OperationalError

from tests.databases import drop_database, migrated_database


def backup_module():
    """``scripts/backup.py`` as a module of its own. The end of a pg_dump or pg_restore is noticed
    at its next look at the server's progress: every 0.2 s instead of 5 s here, where the tools
    take less than a second. The runs in child processes keep the product's interval."""
    spec = importlib.util.spec_from_file_location(
        "maintenance_" + uuid.uuid4().hex, ROOT / "scripts/backup.py"
    )
    backup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backup)
    backup.PG_PROGRESS_SECONDS = 0.2
    return backup


@pytest.mark.slow
def test_backup_content_hashes_pool_and_safe_restore(tmp_path, monkeypatch):
    backup = backup_module()
    monkeypatch.setenv("IIRP_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("IIRP_MIN_FREE_BYTES", "0")
    with migrated_database("maintenance") as (admin, _name), ExitStack() as cleanup:
        source = save_object(b"synthetic immutable maintenance evidence", "text/plain")
        with session() as s, s.begin():
            s.add(SourceObject(**source))
            s.add(Policy(id=1, sec_enabled=True, version=2))
            s.add(CollectionStrategy(key="backup", enabled=True, version=2, options={}))
            s.add(
                Job(
                    kind="fixture_check",
                    title="paused fixture",
                    target={},
                    idempotency_key="p" * 64,
                    status="PAUSED",
                    requested_action="pause",
                )
            )
            s.add(
                Job(
                    kind="fixture_check",
                    title="cancel fixture",
                    target={},
                    idempotency_key="c" * 64,
                    status="CANCEL_REQUESTED",
                    requested_action="cancel",
                )
            )
        first = backup.backup()
        second = backup.backup()
        # Both backups reference the one pack the first wrote.
        packs = [{entry["pack"] for entry in json.loads((path / "manifest.json").read_text())[
            "objects"]} for path in (first, second)]
        assert packs[0] == packs[1] and len(packs[0]) == 1
        assert backup.prune_backups()["removed"] == []
        report = backup.restore_verify(second)
        restored = report["database"]
        cleanup.callback(drop_database, admin, restored)
        assert report["fact_hashes_verified"] > 20
        with backup.connection(restored) as conn:
            assert conn.execute("SELECT sec_enabled FROM collection_policy").fetchone() == (False,)
            assert conn.execute("SELECT enabled FROM collection_strategy").fetchone() == (False,)
            assert conn.execute(
                "SELECT status,requested_action FROM job ORDER BY title"
            ).fetchall() == [("CANCELLED", "cancel"), ("PAUSED", "pause")]
        with session() as s:
            assert s.get(Policy, 1).sec_enabled
            assert s.get(CollectionStrategy, "backup").enabled


# The remaining tests intentionally use disposable databases and synthetic files.


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("IIRP_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("IIRP_MIN_FREE_BYTES", "0")
    # SEC scheduling needs a real contact; fetch_sec keeps its own check (CI has none).
    monkeypatch.setattr("iirp.jobs.auto_update.sec_configured", lambda: True)
    monkeypatch.setattr("iirp.jobs.schedule.sec_configured", lambda: True)
    backup = backup_module()
    with migrated_database("maintenance") as (admin, database):
        with session() as s, s.begin():
            s.add(Policy(id=1, sec_enabled=False))
            defaults(s)
            # These tests opt in to one maintenance/source action at a time;
            # formal first-open defaults must not schedule unrelated work.
            for strategy in s.scalars(select(CollectionStrategy)):
                strategy.enabled = False
                strategy.next_run_at = None
                strategy.options = {**strategy.options, "user_controlled": True}
        try:
            yield SimpleNamespace(backup=backup, runtime=tmp_path, admin=admin, database=database)
        finally:
            # Only databases registered by this test invocation are candidates.
            for journal in (tmp_path / "maintenance-operations").glob("*.json"):
                record = json.loads(journal.read_text())
                for entry in record.get("resources", []):
                    if entry["kind"] == "restore_database":
                        drop_database(admin, entry["value"])


def make_job(kind="maintenance_backup"):
    with session() as s, s.begin():
        job = Job(
            kind=kind, title="synthetic maintenance", target={}, idempotency_key=uuid.uuid4().hex
        )
        s.add(job)
    return claim({kind})


@pytest.mark.slow
def test_many_source_backup_journals_one_owned_namespace_and_preserves_pool(isolated, monkeypatch):
    backup = isolated.backup
    sources = [save_object(f"synthetic backup object {index}".encode()) for index in range(64)]
    with session() as s, s.begin():
        for source in sources:
            s.add(SourceObject(**source))
    writes = []
    original = backup._journal_write

    def journal(record):
        writes.append(json.loads(json.dumps(record)))
        original(record)

    monkeypatch.setattr(backup, "_journal_write", journal)
    monkeypatch.setattr(backup, "physical_offset", lambda path: -int(path.name, 16))
    first = backup.backup()
    objects = json.loads((first / "manifest.json").read_text())["objects"]
    assert len(objects) == 64
    assert [entry["sha256"] for entry in objects] == sorted(source["sha256"] for source in sources)
    # Progress records can advance; the resource journal never grows per object.
    # Both directory creations persist intent and confirmed inode ownership.
    # Metadata remains bounded by resource count, never by object count.
    assert len({json.dumps(record["resources"], sort_keys=True) for record in writes}) <= 5
    assert max(len(record["resources"]) for record in writes) == 2
    assert {entry["kind"] for entry in writes[-1]["resources"]} == {
        "backup_directory", "pool_staging_directory",
    }
    assert all(
        set(entry["ownership"]) == {"device", "inode"}
        for entry in writes[-1]["resources"]
    )
    assert not list((isolated.runtime / "backups").glob(".pool-staging-*"))
    # All published copies are checked and reused from their pack, without adding
    # per-object recovery journal resources.
    second = backup.backup()
    located = [{entry["sha256"]: entry["pack"] for entry in
                json.loads((path / "manifest.json").read_text())["objects"]}
               for path in (first, second)]
    assert located[0] == located[1] and len(set(located[0].values())) == 1
    assert max(len(record["resources"]) for record in writes) == 2


def test_manual_verify_uses_shared_lock_and_managed_does_not_relock(isolated):
    backup = isolated.backup
    directory = backup.backup()
    with maintenance.maintenance_lock(), pytest.raises(ValueError, match="maintenance.busy"):
        backup.restore_verify(directory)
    result = backup.managed_backup()
    assert result["verified"] is True
    manifest = json.loads((Path(result["backup_path"]) / "manifest.json").read_text())
    assert manifest["restore_verification"]["verification_copy_discarded"] is True
    # Only the verification report remains where the copy was.
    assert [path.name for path in (isolated.runtime / "restores").iterdir()] == [
        manifest["restore_verification"]["database"] + "-report.json"]
    assert backup.completed_backups()


@pytest.mark.parametrize("action", ["renew", "pause", "cancel"])
def test_restore_database_creation_allows_renewal_and_control(isolated, monkeypatch, action):
    """A CREATE DATABASE checkpoint must not lock out the supervising worker.

    Exercise real independent DB connections at the slow SQL boundary; no sleep
    or larger timeout is needed to reproduce the former source-row contention.
    """
    backup = isolated.backup
    directory = backup.backup()
    job = make_job()
    backup.MANAGED_JOB = {
        "id": job.id,
        "lease_token": job.lease_token,
        "control_version": job.control_version,
    }
    original_connection = backup.connection
    created = []

    @contextmanager
    def checkpoint_connection(database=None, **kwargs):
        with original_connection(database, **kwargs) as conn:
            if database != "postgres":
                yield conn
                return

            class DuringCreate:
                def execute(self, query, *args, **options):
                    statement = query if isinstance(query, str) else query.as_string(conn)
                    if statement.startswith("CREATE DATABASE "):
                        # This is the parent's real 500ms-bounded renewal path.
                        assert fenced(job, acknowledge_control=False)
                        if action != "renew":
                            control(job.id, action)
                        created.append(statement)
                    return conn.execute(query, *args, **options)

            yield DuringCreate()

    monkeypatch.setattr(backup, "connection", checkpoint_connection)
    if action == "renew":
        # The real worker supervises the whole restore. A one-off renewal at
        # CREATE DATABASE expires during a slow pg_restore on a busy host.
        stopped = threading.Event()
        renewal_errors = []

        def renew():
            while not stopped.wait(0.1):
                try:
                    if not fenced(job, acknowledge_control=False):
                        renewal_errors.append("lease lost")
                        return
                except Exception as exc:
                    renewal_errors.append(str(exc))
                    return

        supervisor = threading.Thread(target=renew, daemon=True)
        supervisor.start()
        try:
            report = backup.restore_verify(directory, discard=True)
        finally:
            stopped.set()
            supervisor.join(timeout=2)
        assert not supervisor.is_alive()
        assert not renewal_errors
        assert report["fact_hashes_verified"] > 20
        assert report["verification_copy_discarded"]
        assert json.loads((directory / "manifest.json").read_text())["restore_verified_at"]
    else:
        with pytest.raises(InterruptedError, match="失效"):
            backup.restore_verify(directory, discard=True)
        assert json.loads((directory / "manifest.json").read_text())["restore_verified_at"] is None
        assert not fenced(job)
        with session() as s:
            assert s.get(Job, job.id).status == {"pause": "PAUSED", "cancel": "CANCELLED"}[action]
    assert len(created) == 1
    # No restored copy is left; a passing run keeps only its report file.
    assert all(path.is_file() and path.name.endswith("-report.json")
               for path in (isolated.runtime / "restores").iterdir())
    assert (directory / "database.dump").is_file()


def test_failed_restore_removes_only_own_registered_copy(isolated, monkeypatch):
    backup = isolated.backup
    directory = backup.backup()
    preserved = isolated.runtime / "restores" / "unrelated-user-copy"
    preserved.mkdir(parents=True)
    (preserved / "keep").write_text("keep")
    restore_names = []

    def broken(tool, database, *_args, **_options):
        assert tool == "pg_restore"
        restore_names.append(database)
        raise RuntimeError("injected restore interruption")

    monkeypatch.setattr(backup, "pg_command", broken)
    with pytest.raises(RuntimeError, match="injected"):
        backup.restore_verify(directory)
    assert preserved.is_dir() and (preserved / "keep").read_text() == "keep"
    assert list((isolated.runtime / "restores").iterdir()) == [preserved]
    assert (
        isolated.admin.execute(
            "SELECT datname FROM pg_database WHERE datname=ANY(%s)", (restore_names,)
        ).fetchall()
        == []
    )
    assert (directory / "manifest.json").exists()
    reports = [
        json.loads(p.read_text())
        for p in (isolated.runtime / "maintenance-operations").glob("*.json")
    ]
    assert any(r["status"] == "ROLLED_BACK" for r in reports)


@pytest.mark.parametrize("failure", ["replaced", "unconfirmed"])
def test_restore_rollback_preserves_database_without_matching_oid(isolated, monkeypatch, failure):
    backup = isolated.backup
    directory = backup.backup()
    names = []
    original_connection = backup.connection

    if failure == "replaced":
        def replace_before_restore(_tool, name, *_args, **_options):
            names.append(name)
            old_oid = isolated.admin.execute(
                "SELECT oid FROM pg_database WHERE datname=%s", (name,)
            ).fetchone()[0]
            isolated.admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
            isolated.admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            new_oid = isolated.admin.execute(
                "SELECT oid FROM pg_database WHERE datname=%s", (name,)
            ).fetchone()[0]
            assert new_oid != old_oid
            raise RuntimeError("synthetic replacement before pg_restore")

        monkeypatch.setattr(backup, "pg_command", replace_before_restore)
    else:
        @contextmanager
        def interrupt_after_create(database=None, **kwargs):
            with original_connection(database, **kwargs) as conn:
                class InterruptedCreate:
                    def execute(self, query, *args, **options):
                        statement = query if isinstance(query, str) else query.as_string(conn)
                        result = conn.execute(query, *args, **options)
                        if statement.startswith("CREATE DATABASE "):
                            names.append(statement.split('"')[1])
                            raise KeyboardInterrupt("synthetic interruption before OID confirmation")
                        return result

                yield InterruptedCreate()

        monkeypatch.setattr(backup, "connection", interrupt_after_create)

    with pytest.raises(RuntimeError if failure == "replaced" else KeyboardInterrupt):
        backup.restore_verify(directory)
    assert len(names) == 1
    assert isolated.admin.execute(
        "SELECT datname FROM pg_database WHERE datname=%s", (names[0],)
    ).fetchone() == (names[0],)
    records = [json.loads(path.read_text()) for path in
               (isolated.runtime / "maintenance-operations").glob("*.json")]
    failed = next(record for record in records if record["status"] == "CLEANUP_FAILED")
    assert any(entry["kind"] == "restore_database" for entry in failed["cleanup"]["failures"])
    assert not (isolated.runtime / "restores" / names[0]).exists()


def test_backup_failure_reclaims_partial_but_preserves_previous_and_pool(isolated, monkeypatch):
    backup = isolated.backup
    good = backup.backup()
    monkeypatch.setattr(
        backup,
        "pg_command",
        lambda *_a, **_k: (_ for _ in ()).throw(OSError("injected dump interruption")),
    )
    with pytest.raises(OSError, match="injected"):
        backup.backup()
    directories = [p for p in (isolated.runtime / "backups").iterdir() if p.is_dir()]
    assert directories == [good]
    assert (good / "manifest.json").exists()


def test_capacity_checks_estimate_before_dump_or_restore(isolated, monkeypatch):
    backup = isolated.backup
    good = backup.backup()
    monkeypatch.setattr(
        backup.shutil, "disk_usage", lambda _p: SimpleNamespace(free=1, total=100, used=99)
    )
    with pytest.raises(OSError, match="maintenance.backup_capacity"):
        backup.backup()
    with pytest.raises(OSError, match="maintenance.backup_capacity"):
        backup.restore_verify(good)
    assert not (isolated.runtime / "restores").exists()
    assert [p[1] for p in backup.completed_backups()] == [good]


def synthetic_backup(root, stamp, *, verified=False, corrupt=False, name=None):
    directory = root / (name or stamp.strftime("%Y%m%dT%H%M%SZ"))
    directory.mkdir(parents=True)
    payload = b"synthetic dump, not a restore fixture"
    (directory / "database.dump").write_bytes(payload + (b"corrupted" if corrupt else b""))
    manifest = {
        "format_version": 3,
        "created_at": directory.name,
        "completed_at": stamp.isoformat(),
        "database_sha256": hashlib.sha256(payload).hexdigest(),
        "objects": [],
        "restore_verified_at": (stamp + timedelta(minutes=1)).isoformat() if verified else None,
    }
    (directory / "manifest.json").write_text(json.dumps(manifest))
    return directory


def as_format_3(directory, runtime):
    """Rewrite a pack backup as the earlier format: its objects as files linked from a pool
    of single files, its manifest without packs."""
    data = json.loads((directory / "manifest.json").read_text())
    for entry in data["objects"]:
        pooled = directory.parent / "object-pool" / entry["relative_path"]
        pooled.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(runtime / entry["relative_path"], pooled)
        (directory / entry["relative_path"]).parent.mkdir(parents=True, exist_ok=True)
        os.link(pooled, directory / entry["relative_path"])
        del entry["pack"]
    del data["packs"]
    data["format_version"] = 3
    (directory / "manifest.json").write_text(json.dumps(data, indent=2))
    shutil.rmtree(directory.parent / "object-pool" / "packs")


def test_retention_keeps_verified_backups_ahead_of_unverified_leftovers(isolated):
    backup = isolated.backup
    root = isolated.runtime / "backups"
    stamp = now() - timedelta(hours=1)
    # The newest is verified; the next one was published by an interrupted run.
    verified = {0, 2, 4}
    paths = [synthetic_backup(root, stamp - timedelta(days=i), verified=i in verified)
             for i in range(6)]
    unknown = root / "unfinished-user-directory"
    unknown.mkdir()
    report = backup.prune_backups()
    assert report["kept"] == sorted([paths[0].name, paths[2].name])
    assert sorted(report["removed"]) == sorted(path.name for path in paths if path not in
                                               (paths[0], paths[2]))
    assert paths[0].is_dir() and paths[2].is_dir() and unknown.is_dir()
    assert not paths[1].exists()


@pytest.mark.parametrize("orphan_count", [0, 3])
def test_pool_sweep_skips_referenced_objects_without_stat(isolated, monkeypatch, orphan_count):
    backup = isolated.backup
    source = save_object(b"object kept by the retained backups", "text/plain")
    with session() as s, s.begin():
        s.add(SourceObject(**source))
    # The single-file pool of the earlier format, still referenced by a kept backup.
    as_format_3(backup.backup(), isolated.runtime)
    backup.backup()
    pool = isolated.runtime / "backups" / "object-pool"
    orphans = [pool / "objects" / "ff" / ("f" * 62 + f"{number:02x}")
               for number in range(orphan_count)]
    for orphan in orphans:
        orphan.parent.mkdir(parents=True, exist_ok=True)
        orphan.write_bytes(b"object no backup references")
    kept = str(pool / source["relative_path"])
    calls, stages = [], []
    progress = backup.progress
    with monkeypatch.context() as patch:
        for name in ("stat", "lstat"):

            def counted(path, *args, _original=getattr(os, name), **kwargs):
                calls.append(os.fspath(path))
                return _original(path, *args, **kwargs)

            patch.setattr(os, name, counted)
        patch.setattr(backup, "progress",
                      lambda stage, *a, **k: (stages.append(stage), progress(stage, *a, **k)))
        report = backup.prune_backups()
    assert report["pool_removed"] == len(orphans)
    assert all(not orphan.exists() for orphan in orphans) and Path(kept).is_file()
    assert kept not in calls
    assert "backup_retention" in stages


def test_managed_backup_discards_stages_from_previous_manual_verify(isolated):
    backup = isolated.backup
    directory = backup.backup()
    backup.restore_verify(directory, discard=True)
    assert any(stage.startswith("restore_backup") for stage in backup.stage_seconds())

    result = backup.managed_backup()

    assert not any(stage.startswith("restore_backup") for stage in result["stage_seconds"])
    assert "backup_retention" in result["stage_seconds"]


def test_managed_backup_hashes_only_backups_that_decide_restore_check(isolated, monkeypatch):
    backup = isolated.backup
    root = isolated.runtime / "backups"
    checked = []
    monkeypatch.setattr(backup, "backup_integrity", lambda entry: checked.append(entry[1]) or True)
    old = synthetic_backup(root, now() - timedelta(days=7), verified=True)
    result = backup.managed_backup()
    # A verified backup older than six days cannot skip the restore check.
    assert checked == [] and result["verified"] is True
    assert {"backup_source_verified", "restore_objects_verified", "backup_retention"} <= set(
        result["stage_seconds"])
    assert old.is_dir()
    recent = Path(result["backup_path"])
    result = backup.managed_backup()
    assert checked == [recent] and result["verified"] is False


def test_fresh_backup_restore_check_detects_damage_without_a_second_hash_pass(
    isolated, monkeypatch
):
    backup = isolated.backup
    source = save_object(b"object damaged after its backup was published", "text/plain")
    with session() as s, s.begin():
        s.add(SourceObject(**source))
    stages = []
    progress = backup.progress
    monkeypatch.setattr(backup, "progress", lambda stage, *args, **kwargs: (
        stages.append(stage), progress(stage, *args, **kwargs))[1])
    create = backup._backup

    def damaged():
        directory = create()
        (name,) = {entry["pack"] for entry in
                   json.loads((directory / "manifest.json").read_text())["objects"]}
        path = backup.pack_directory(directory.parent) / name
        path.chmod(0o600)
        data = bytearray(path.read_bytes())
        data[len(backup.packs.HEADER) + backup.packs.RECORD.size + 2] ^= 0xFF
        path.write_bytes(bytes(data))
        return directory

    monkeypatch.setattr(backup, "_backup", damaged)
    # Copying out of the pack hashes each object: the damage is found then.
    with pytest.raises(backup.packs.PackError, match=source["sha256"]):
        backup.managed_backup()
    assert "restore_backup_verified" not in stages and "pg_restore" in stages


@pytest.mark.parametrize("mutation", ["expired", "token", "version", "pause", "cancel"])
def test_stale_child_cannot_publish_or_prune(isolated, mutation):
    backup = isolated.backup
    job = make_job()
    backup.MANAGED_JOB = {
        "id": job.id,
        "lease_token": job.lease_token,
        "control_version": job.control_version,
    }
    with session() as s, s.begin():
        current = s.get(Job, job.id)
        if mutation == "expired":
            current.lease_until = now() - timedelta(seconds=1)
        elif mutation == "token":
            current.lease_token = str(uuid.uuid4())
        elif mutation == "version":
            current.control_version += 1
        else:
            current.requested_action = mutation
    target = isolated.runtime / "would-publish.json"
    with pytest.raises(InterruptedError, match="失效"):
        backup.atomic_json(target, {"bad": "must never be published"})
    assert not target.exists()
    stamp = now() - timedelta(hours=1)
    paths = [
        synthetic_backup(isolated.runtime / "backups", stamp - timedelta(days=i), verified=i == 0)
        for i in range(20)
    ]
    with pytest.raises(InterruptedError):
        backup.prune_backups()
    assert all(p.exists() for p in paths)


def seed_results(status="SUCCEEDED", count=4, *, expires_in=timedelta(hours=12)):
    with session() as s, s.begin():
        security = Security(symbol="SYNTH" + uuid.uuid4().hex[:5].upper(), metadata_json={})
        batch = Batch(
            request_id=uuid.uuid4().hex,
            scope_key=uuid.uuid4().hex,
            kind="market_history",
            title="synthetic analysis",
            params={},
            status=status,
        )
        s.add_all([security, batch])
        s.flush()
        request = AnalysisRequest(batch_id=batch.id, params={"kind": "monthly", "cutoff_date": "2026-09-22", "historical_years": 8})
        s.add(request)
        s.flush()
        s.add(RequestScope(batch_id=batch.id, symbol=security.symbol, security_id=security.id))
        ids = []
        for index in range(count):
            result = AnalysisResult(
                analysis_id=request.id,
                security_id=security.id,
                input_key=uuid.uuid4().hex,
                inputs={},
                data={"synthetic": "x" * 1000},
                created_at=now() - timedelta(hours=1, minutes=count - index),
                accessed_at=now() - timedelta(hours=1),
                expires_at=now() + expires_in,
            )
            s.add(result)
            s.flush()
            ids.append(result.id)
        return ids


def test_maintenance_deletes_only_expired_results_and_marks_their_research(isolated):
    live = seed_results()
    expired = seed_results(expires_in=-timedelta(seconds=1))
    with session() as s, s.begin():
        s.add(ExportManifest(result_ids=[live[1]], params={}, expires_at=now() - timedelta(days=10)))
        s.add(FeedSession(revision_ids=[], filters={}, expires_at=now() - timedelta(seconds=1)))
    details = maintenance.cleanup()["data"]
    with session() as s:
        assert set(s.scalars(select(AnalysisResult.id))) == set(live)
        assert s.scalar(select(func.count()).select_from(FeedSession)) == 0
        marked = s.scalars(select(RequestScope.checkpoint)).all()
        assert sum(bool(item.get("results_expired_at")) for item in marked) == 1
    assert details["analysis_results"] == len(expired)
    assert details["reading_sessions_removed"] == 1


def test_expired_reading_indexes_delete_one_per_transaction(isolated):
    with session() as s, s.begin():
        s.add_all(
            FeedSession(
                revision_ids=[uuid.uuid4().hex for _ in range(1000)],
                filters={"purpose": "entity", "schema": "entity-index-v1"},
                expires_at=now() - timedelta(seconds=1),
            )
            for _ in range(3)
        )
        live = FeedSession(revision_ids=[], filters={}, expires_at=now() + timedelta(hours=1))
        s.add(live)
        s.flush()
        preserved = live.id
    batches = []

    def deleted(connection, _cursor, statement, parameters, _context, _executemany):
        if statement.startswith("DELETE FROM feed_session"):
            batches.append((connection.get_transaction(), len(parameters)))

    event.listen(engine(), "before_cursor_execute", deleted)
    try:
        result = maintenance.cleanup()["data"]
    finally:
        event.remove(engine(), "before_cursor_execute", deleted)
    assert result["reading_sessions_removed"] == 3
    assert len(batches) == 3
    assert all(count == 1 for _transaction, count in batches)
    assert len({id(transaction) for transaction, _count in batches}) == 3
    with session() as s:
        assert list(s.scalars(select(FeedSession.id))) == [preserved]


def test_export_reference_lock_serializes_cleanup_and_export(isolated):
    ids = seed_results()
    acquired, release, finished = threading.Event(), threading.Event(), threading.Event()

    def export():
        with session() as s, s.begin():
            maintenance.lock_analysis_references(s)
            assert s.get(AnalysisResult, ids[0]) is not None
            acquired.set()
            assert release.wait(3)
            s.add(
                ExportManifest(result_ids=[ids[0]], params={}, expires_at=now() + timedelta(days=1))
            )
        finished.set()

    thread = threading.Thread(target=export)
    thread.start()
    assert acquired.wait(3)
    with session() as s, s.begin():
        assert maintenance.lock_analysis_references(s, wait=False) is False
    release.set()
    assert finished.wait(3)
    thread.join()
    maintenance.cleanup()
    with session() as s:
        assert s.get(AnalysisResult, ids[0]) is not None
        assert s.get(AnalysisResult, ids[-1]) is not None
        assert s.get(AnalysisResult, ids[1]) is not None


def test_cleanup_observes_pause_between_small_pages(isolated, monkeypatch):
    with session() as s, s.begin():
        s.add_all(FeedSession(revision_ids=[], filters={}, expires_at=now() - timedelta(seconds=1))
                  for _ in range(3))
    job = make_job("maintenance_clean")
    original_fence = __import__("iirp.jobs.queue", fromlist=["fenced"]).fenced
    pages = []

    def fenced(*args, **kwargs):
        ok = original_fence(*args, **kwargs)
        pages.append(ok)
        if ok and len(pages) == 1:
            with session() as s, s.begin():
                current = s.get(Job, job.id)
                current.requested_action = "pause"
                current.control_version += 1
                current.status = "PAUSE_REQUESTED"
        return ok

    monkeypatch.setattr("iirp.jobs.queue.fenced", fenced)
    assert maintenance.cleanup(job) is None
    with session() as s:
        assert s.scalar(select(func.count()).select_from(FeedSession)) == 2
        assert s.scalar(select(func.count()).select_from(MaintenanceRun)) == 0
        assert s.get(Job, job.id).status == "PAUSE_REQUESTED"


def hold_job_row(job_id, seconds):
    """Lock the job row longer than the lock timeout, as a slow commit of another fence does."""
    held = threading.Event()

    def hold():
        with session() as s, s.begin():
            s.get(Job, job_id, with_for_update=True)
            held.set()
            time.sleep(seconds)

    thread = threading.Thread(target=hold)
    thread.start()
    assert held.wait(3)
    return thread


def test_cleanup_waits_out_a_job_row_held_past_the_lock_timeout(isolated, monkeypatch):
    with session() as s, s.begin():
        s.add_all(FeedSession(revision_ids=[], filters={}, expires_at=now() - timedelta(seconds=1))
                  for _ in range(2))
    job = make_job("maintenance_clean")
    original_fence = __import__("iirp.jobs.queue", fromlist=["fenced"]).fenced
    timeouts = []

    def fenced(*args, **kwargs):
        try:
            return original_fence(*args, **kwargs)
        except Exception as exc:
            timeouts.append(exc.orig.sqlstate)
            raise

    monkeypatch.setattr("iirp.jobs.queue.fenced", fenced)
    holder = hold_job_row(job.id, 1.2)
    try:
        result = maintenance.cleanup(job)["data"]
    finally:
        holder.join()
    assert timeouts and set(timeouts) == {"55P03"}
    assert result["reading_sessions_removed"] == 2
    with session() as s:
        assert s.scalar(select(func.count()).select_from(FeedSession)) == 0
        # The job's end is committed by the parent that holds its lease.
        assert s.get(Job, job.id).status == "RUNNING"
        assert s.scalar(select(func.count()).select_from(MaintenanceRun)) == 0


def test_cleanup_stops_when_the_job_row_stays_held_past_the_grace(isolated, monkeypatch):
    with session() as s, s.begin():
        s.add(FeedSession(revision_ids=[], filters={}, expires_at=now() - timedelta(seconds=1)))
    job = make_job("maintenance_clean")
    monkeypatch.setattr(maintenance, "MAINTENANCE_DB_GRACE_SECONDS", 0)
    holder = hold_job_row(job.id, 1.2)
    try:
        with pytest.raises(OperationalError):
            maintenance.cleanup(job)
    finally:
        holder.join()
    with session() as s:
        assert s.scalar(select(func.count()).select_from(FeedSession)) == 1
        assert s.scalar(select(func.count()).select_from(MaintenanceRun)) == 0


def test_cleanup_child_leaves_the_job_end_to_the_lease_holder(isolated, monkeypatch):
    """The cleanup child does the work; the parent, which holds the lease, commits the end.
    The job's memory record then names that end, not a lease the child itself released."""
    from iirp.jobs import job_memory

    with session() as s, s.begin():
        s.add(FeedSession(revision_ids=[], filters={}, expires_at=now() - timedelta(seconds=1)))
    job = make_job("maintenance_clean")
    outcomes, record = [], job_memory.record
    monkeypatch.setattr(job_memory, "record",
                        lambda job, outcome, *rest: outcomes.append(outcome) or record(
                            job, outcome, *rest))
    with job_memory.measured(job):
        finished = maintenance.execute_maintenance(job)
    assert outcomes == ["SUCCEEDED"]
    assert finished is True
    with session() as s:
        current = s.get(Job, job.id)
        assert current.status == "SUCCEEDED" and current.progress_done == 1
        assert current.result["reading_sessions_removed"] == 1
        assert s.scalar(select(func.count()).select_from(FeedSession)) == 0
        run = s.scalars(select(MaintenanceRun)).one()
        assert run.kind == "cache_cleanup" and run.details == current.result


@pytest.mark.parametrize(
    "day,work,stock",
    [
        (date(2026, 4, 3), True, False),  # Good Friday: SEC business day, NYSE closed.
        (date(2026, 10, 12), False, True),  # Federal Columbus Day: NYSE open.
        (date(2026, 11, 11), False, True),
        (date(2026, 7, 3), False, False),
    ],
)
def test_sec_federal_calendar_is_not_exchange_calendar(day, work, stock):
    assert schedule.sec_workday(day) is work
    assert bool(sessions(day, day)) is stock


@pytest.mark.parametrize(
    "value,seconds",
    [
        ("2026-09-08T05:59:00-04:00", 1800),
        ("2026-09-08T06:00:00-04:00", 120),
        ("2026-09-08T09:29:00-04:00", 120),
        ("2026-09-08T09:30:00-04:00", 60),
        ("2026-09-08T16:01:00-04:00", 60),
        ("2026-09-08T22:00:00-04:00", 1800),
        ("2026-04-03T12:00:00-04:00", 120),
        ("2026-10-12T12:00:00-04:00", 3600),
    ],
)
def test_sec_time_boundaries(value, seconds):
    assert schedule.sec_poll_seconds(datetime.fromisoformat(value)) == seconds


def test_disabled_schedules_and_maintenance_have_no_security_side_effect(isolated, monkeypatch):
    instant = datetime(2026, 9, 8, 10, tzinfo=ET)
    monkeypatch.setattr(schedule, "now", lambda: instant)
    # Page read-ahead and the optional features' own schedules run independently of
    # collection strategies. Isolate them explicitly rather than relying on a previous
    # test's monotonic throttle.
    monkeypatch.setattr(schedule.page_snapshots, "schedule", lambda s: None)
    monkeypatch.setattr("iirp.extensions.schedules", lambda: [])
    schedule.schedule_tick()
    with session() as s:
        assert s.scalar(select(func.count()).select_from(Batch)) == 0
        assert s.scalar(select(func.count()).select_from(Job)) == 0
    with session() as s, s.begin():
        p = s.get(CollectionStrategy, "backup")
        p.enabled = True
        p.next_run_at = instant - timedelta(days=12)
    schedule.schedule_tick()
    schedule.schedule_tick()
    with session() as s:
        assert s.scalar(select(func.count()).select_from(Batch)) == 1
        assert s.scalar(select(func.count()).select_from(Security)) == 0
        assert s.scalar(select(func.count()).select_from(Job)) == 1
        assert s.scalar(select(Job.kind)) == "maintenance_backup"
        assert s.scalar(select(RequestScope.symbol)) == "maintenance"


SATURDAY = datetime(2026, 9, 12, 9, tzinfo=ET)


@pytest.fixture
def frozen():
    """Freeze wall time so model defaults and the history window share the test clock."""
    with freeze_time(SATURDAY) as clock:
        yield clock


def test_sec_sleep_coalesces_slots_and_completed_latest_is_not_starved(isolated, frozen):
    instant = SATURDAY
    with session() as s, s.begin():
        p = s.get(CollectionStrategy, "sec")
        p.enabled = True
        s.get(Policy, 1).sec_enabled = True
        p.next_run_at = instant - timedelta(days=20)
    schedule.schedule_tick()
    with session() as s, s.begin():
        batches = s.scalars(select(Batch)).all()
        assert sorted(b.kind for b in batches) == ["sec_history", "sec_latest"]
        latest = next(b for b in batches if b.kind == "sec_latest")
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == latest.id))
        discover = Job(
            kind="sec_discover",
            title="synthetic done latest scan",
            target={"mode": "latest"},
            status="SUCCEEDED",
            idempotency_key=uuid.uuid4().hex,
        )
        history = Job(
            kind="sec_document",
            title="synthetic slow document",
            target={},
            status="RUNNING",
            idempotency_key=uuid.uuid4().hex,
        )
        s.add_all([discover, history])
        s.flush()
        s.add_all(
            [
                BatchJob(scope_id=scope.id, job_id=discover.id),
                BatchJob(scope_id=scope.id, job_id=history.id),
            ]
        )
        latest_id, scope_id = latest.id, scope.id
        old_head_id, document_id = discover.id, history.id
        s.get(CollectionStrategy, "sec").next_run_at = instant - timedelta(seconds=1)
    schedule.schedule_tick()
    with session() as s:
        assert (
            s.scalar(select(func.count()).select_from(Batch).where(Batch.kind == "sec_latest")) == 1
        )
    # A due head must proceed while the old document is still running, but
    # repeated same-day rounds share one durable automatic demand.
    instant += timedelta(seconds=31)
    frozen.move_to(instant)
    schedule.schedule_tick()
    with session() as s:
        # A worker tick does not bypass the non-workday 3,600-second cadence.
        assert s.scalar(select(func.count()).select_from(Job).where(
            Job.kind == "sec_discover", Job.status == "QUEUED")) == 0
    instant += timedelta(seconds=3600 - 31)
    frozen.move_to(instant)
    schedule.schedule_tick()
    with session() as s:
        assert (
            s.scalar(select(func.count()).select_from(Batch).where(Batch.kind == "sec_latest")) == 1
        )
        assert (
            s.scalar(select(func.count()).select_from(Batch).where(Batch.kind == "sec_history"))
            == 1
        )

        # The latest feed is polled from one source row, not a new head job.
        assert s.scalar(select(func.count()).select_from(Job).where(Job.kind == "sec_discover")) == 1
        assert s.get(Batch, latest_id).created_at == instant - timedelta(seconds=3600)
        assert s.get(BatchJob, (scope_id, old_head_id)).active
        assert s.get(BatchJob, (scope_id, document_id)).active
        assert s.get(Job, old_head_id).status == "SUCCEEDED"
        assert s.get(Job, document_id).status == "RUNNING"
    from iirp.sec import poll as sec_poll

    assert sec_poll.poll_due()


def test_log_rotation_keeps_open_inode_and_bounds_tail(isolated, monkeypatch):
    logs = isolated.runtime / "logs"
    logs.mkdir()
    path = logs / "postgres.log"
    path.write_bytes(b"0123456789" * 30)
    monkeypatch.setattr(maintenance, "LOG_BYTES", 64)
    monkeypatch.setattr(maintenance, "_LAST_LOG_ROTATION", 0)
    inode = path.stat().st_ino
    with path.open("ab") as writer:
        maintenance.operational_log_tick()
        writer.write(b"later\n")
        writer.flush()
    assert path.stat().st_ino == inode
    assert path.read_bytes() == b"later\n"
    assert (logs / "postgres.log.1").stat().st_size == 64


def slow_dump(isolated, monkeypatch):
    """Block a real backup at pg_dump while keeping actual snapshot/lease code."""
    marker, release = isolated.runtime / "dump-processes.json", isolated.runtime / "release-dump"
    binaries = isolated.runtime / "pg-bin"
    binaries.mkdir()
    dump = binaries / "pg_dump"
    dump.write_text(
        f"#!{sys.executable}\n"
        "import json,os,sys,time\nfrom pathlib import Path\n"
        f"Path({str(marker)!r}).write_text(json.dumps({{'dump_pid':os.getpid(),'backup_pid':os.getppid()}}))\n"
        f"while not Path({str(release)!r}).exists(): time.sleep(0.1)\n"
        f"os.execv({str(isolated.backup.PGBIN / 'pg_dump')!r}, ['pg_dump',*sys.argv[1:]])\n"
    )
    dump.chmod(0o700)
    (binaries / "pg_restore").symlink_to(isolated.backup.PGBIN / "pg_restore")
    monkeypatch.setenv("IIRP_PG_BIN", str(binaries))
    return marker, release


def maintenance_progress(runtime):
    """Read work and cleanup transitions, excluding timer-only journal updates."""
    states = []
    for path in sorted((runtime / "maintenance-operations").glob("*.json")):
        record = json.loads(path.read_text())
        progress = record.get("progress", {})
        states.append((
            path.name, record["status"],
            tuple(progress.get(key) for key in ("stage", "completed", "total")),
            record.get("resources", []),
        ))
    return states


def disk_waiting(*pids, threads=()):
    """Whether a task of these processes or threads is blocked in disk I/O.

    fsync and syncfs flush the whole shared filesystem, so their duration follows
    unrelated host I/O; the waiting task is in uninterruptible sleep meanwhile.
    """
    if not sys.platform.startswith("linux"):
        return False
    paths = [path for pid in pids for path in Path(f"/proc/{pid}/task").glob("*/stat")]
    paths += [Path(f"/proc/self/task/{thread.native_id}/stat") for thread in threads]
    for path in paths:
        try:
            if path.read_text().rsplit(")", 1)[1].split()[0] == "D":
                return True
        except (FileNotFoundError, ProcessLookupError):
            continue
    return False


def child_processes():
    """The direct children of this test process, such as the parent's ``recover`` run."""
    if not sys.platform.startswith("linux"):
        return []
    children = []
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = stat.read_text().rsplit(")", 1)[1].split()
        except (FileNotFoundError, ProcessLookupError):
            continue
        if int(fields[1]) == os.getpid():
            children.append(int(stat.parent.name))
    return children


def rolling_back():
    """Whether the parent's ``recover --operation`` child runs.

    The product bounds it by MAINTENANCE_RECOVERY_TIMEOUT. It starts a Python process and
    fsyncs the journal at the idle I/O class, so its duration follows host load and I/O.
    """
    for pid in child_processes():
        try:
            argv = (Path("/proc") / str(pid) / "cmdline").read_bytes().split(b"\0")
        except (FileNotFoundError, ProcessLookupError):
            continue
        if b"recover" in argv and b"--operation" in argv:
            return True
    return False


def busy_stopping(backup_pid, thread):
    """A stopped run that is still in a flush or in its bounded rollback is not inactive."""
    return rolling_back() or disk_waiting(backup_pid, *child_processes(), threads=[thread])


# After a stop, the parent's own bounds: the SIGTERM grace, a poll of the killed child's
# exit and the rollback child's timeout. Assumes the killed child exits within one poll:
# the product may wait up to CHILD_EXIT_MAX_SECONDS for a child stuck in a disk flush.
STOP_PATH_SECONDS = (
    2 + maintenance.CHILD_EXIT_POLL_SECONDS + maintenance.MAINTENANCE_RECOVERY_TIMEOUT
)


def wait_until(predicate, timeout=8, *, alive=None, progress=None, disk_wait=None):
    """Bound inactivity, extending the load-scaled budget only for advancing work.

    ``alive`` checks the supervising thread or process and fails on early exit.
    Lease renewal and timestamps must not count as work in ``progress``. Without
    a progress reader, control acknowledgement keeps its short total deadline.
    Time during which ``disk_wait()`` reports a flush or a step the product bounds
    itself (such as the rollback child) is not inactivity.
    """
    last_changed = time.monotonic()
    previous = progress() if progress else None
    cpus = os.cpu_count() or 1
    while True:
        if predicate():
            return
        if alive is not None and not alive():
            raise AssertionError(
                f"the maintenance run ended before the awaited state; last progress: {previous!r}"
            )
        current = time.monotonic()
        if progress is not None:
            state = progress()
            if state != previous:
                last_changed, previous = current, state
        if disk_wait is not None and disk_wait():
            last_changed = current
        scale = min(5.0, max(1.0, os.getloadavg()[0] / cpus))
        if current - last_changed >= timeout * scale:
            raise AssertionError(
                f"maintenance made no progress for {current - last_changed:.1f}s; "
                f"last progress: {previous!r}"
            )
        time.sleep(0.05)


@pytest.fixture
def wait_clock(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda _seconds: clock.__setitem__(0, clock[0] + 1))
    monkeypatch.setattr(os, "getloadavg", lambda: (0, 0, 0))
    return clock


def test_maintenance_wait_continues_while_work_advances(tmp_path, wait_clock):
    journal = tmp_path / "maintenance-operations" / "operation.json"
    journal.parent.mkdir()

    def advancing():
        journal.write_text(json.dumps({
            "status": "RUNNING", "progress": {"stage": "table", "completed": wait_clock[0]},
        }))
        return maintenance_progress(tmp_path)

    wait_until(lambda: wait_clock[0] >= 6, timeout=2, alive=lambda: True, progress=advancing)
    assert wait_clock[0] == 6


def test_maintenance_wait_rejects_timestamp_only_updates(tmp_path, wait_clock):
    journal = tmp_path / "maintenance-operations" / "operation.json"
    journal.parent.mkdir()

    def stalled():
        journal.write_text(json.dumps({
            "status": "RUNNING",
            "progress": {"stage": "table", "completed": 1, "updated_at": wait_clock[0]},
        }))
        return maintenance_progress(tmp_path)

    with pytest.raises(AssertionError, match="made no progress.*last progress:.*table"):
        wait_until(lambda: False, timeout=2, alive=lambda: True, progress=stalled)
    assert wait_clock[0] == 2


def test_maintenance_wait_continues_through_disk_flushes(wait_clock):
    # The journal never changes; a flush is seen until 5, then nothing advances.
    def flushing():
        return wait_clock[0] < 6

    with pytest.raises(AssertionError, match="made no progress for 2"):
        wait_until(lambda: False, timeout=2, alive=lambda: True, progress=lambda: "stage",
                   disk_wait=flushing)
    assert wait_clock[0] == 7


def test_maintenance_wait_rejects_early_exit_even_with_progress(wait_clock):
    with pytest.raises(AssertionError, match="ended before the awaited state"):
        wait_until(lambda: False, alive=lambda: wait_clock[0] < 3,
                   progress=lambda: wait_clock[0])
    assert wait_clock[0] == 3


def process_live(pid):
    if sys.platform.startswith("linux"):
        # Slim containers expose procfs but need not install the ps executable.
        # Zombies have exited and cannot produce or publish further work.
        try:
            fields = (Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
        except (FileNotFoundError, ProcessLookupError):
            return False
        return fields[0] != "Z"
    result = subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True)
    return bool(result.stdout.strip()) and not result.stdout.strip().startswith("Z")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="requires procfs")
@pytest.mark.parametrize("reader", [process_live, disk_waiting])
def test_process_exits_after_proc_stat_is_opened(monkeypatch, reader):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    original = Path.read_text

    def exit_during_read(path, *args, **kwargs):
        if str(path).startswith(f"/proc/{child.pid}/"):
            # Opening succeeded, but reading the departed task returns ESRCH.
            with path.open() as opened:
                child.kill()
                child.wait(timeout=5)
                return opened.read()
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", exit_during_read)
    try:
        assert reader(child.pid) is False
        assert child.returncode == -signal.SIGKILL
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


@pytest.mark.parametrize(
    "action", ["renew", "pause", "cancel", "expired", "token", "parent_stop", "child_sigkill"]
)
@pytest.mark.slow
def test_real_long_backup_control_and_group_reaping(isolated, monkeypatch, action):
    marker, release = slow_dump(isolated, monkeypatch)
    job = make_job()
    stopped = threading.Event()
    errors = []

    def run():
        try:
            maintenance.execute_maintenance(job, stopping=stopped.is_set)
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    processes = None
    try:
        # Imports and the initial snapshot have no granular journal progress.
        wait_until(marker.exists, timeout=30, alive=thread.is_alive,
                   progress=lambda: maintenance_progress(isolated.runtime))
        processes = json.loads(marker.read_text())
        if action == "renew":
            with session() as s, s.begin():
                s.get(Job, job.id).lease_until = now() + timedelta(seconds=1)

            def renewed():
                with session() as s:
                    return s.get(Job, job.id).lease_until > now() + timedelta(seconds=20)

            wait_until(renewed, alive=thread.is_alive)
            release.touch()
        elif action == "parent_stop":
            stopped.set()
        elif action == "child_sigkill":
            os.kill(processes["backup_pid"], signal.SIGKILL)
        else:
            with session() as s, s.begin():
                current = s.get(Job, job.id)
                if action == "expired":
                    current.lease_until = now() - timedelta(seconds=1)
                elif action == "token":
                    current.lease_token = str(uuid.uuid4())
                else:
                    current.requested_action = action
                    current.control_version += 1
                    current.status = "PAUSE_REQUESTED" if action == "pause" else "CANCEL_REQUESTED"
        if action in {"pause", "cancel"}:
            expected = {"pause": "PAUSED", "cancel": "CANCELLED"}[action]

            def acknowledged():
                with session() as s:
                    return s.get(Job, job.id).status == expected

            # Prompt control remains bounded independently of scratch fsync.
            wait_until(acknowledged, alive=thread.is_alive)
        # Restore/checkpoint and rollback may exceed a total deadline while
        # making real progress; unchanged journals still exhaust the old budget.
        wait_until(
            lambda: not thread.is_alive(),
            timeout=isolated.backup.SCRATCH_DATABASE_DROP_SECONDS + 20 if action == "renew" else 12,
            progress=lambda: maintenance_progress(isolated.runtime),
            disk_wait=lambda: busy_stopping(processes["backup_pid"], thread),
        )
        assert not thread.is_alive()
        def live_processes():
            return tuple(pid for pid in processes.values() if process_live(pid))

        wait_until(lambda: not live_processes(), progress=live_processes)
        with session() as s:
            result = s.get(Job, job.id)
            if action == "renew":
                assert not errors, [(type(exc).__name__, str(exc)) for exc in errors]
                assert result.status == "SUCCEEDED"
                assert s.scalar(select(func.count()).select_from(MaintenanceRun)) == 1
                assert not errors
            else:
                assert result.status != "SUCCEEDED"
                assert result.status == {"pause": "PAUSED", "cancel": "CANCELLED"}.get(
                    action, "RUNNING"
                )
                assert s.scalar(select(func.count()).select_from(MaintenanceRun)) == 0
        assert not list((isolated.runtime / "backups").glob("*/database.dump.partial"))
        if action != "renew":
            assert not isolated.backup.completed_backups()
            reports = [
                json.loads(p.read_text())
                for p in (isolated.runtime / "maintenance-operations").glob("*.json")
            ]
            assert any(r["status"] == "ROLLED_BACK" for r in reports)
    finally:
        stopped.set()
        release.touch()
        if processes:
            for pid in processes.values():
                if process_live(pid):
                    os.kill(pid, signal.SIGKILL)
        # A failed wait must not leave this run's rollback going into the next test,
        # which shares the process's database settings.
        thread.join(timeout=STOP_PATH_SECONDS)


def test_sigkill_parent_is_detected_by_child_during_blocking_dump(isolated, monkeypatch):
    marker, release = slow_dump(isolated, monkeypatch)
    job = make_job()
    code = (
        "from iirp.db import session\nfrom iirp.models import Job\n"
        "from iirp.storage.maintenance import execute_maintenance\n"
        f"with session() as s: job=s.get(Job,{job.id!r})\nexecute_maintenance(job)\n"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", code],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "backend")},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    processes = None
    try:
        wait_until(marker.exists, timeout=30, alive=lambda: parent.poll() is None,
                   progress=lambda: maintenance_progress(isolated.runtime))
        processes = json.loads(marker.read_text())
        os.kill(parent.pid, signal.SIGKILL)
        parent.wait(timeout=3)
        def live_processes():
            return tuple(pid for pid in processes.values() if process_live(pid))

        wait_until(lambda: not live_processes(), progress=live_processes)
        reports = [
            json.loads(p.read_text())
            for p in (isolated.runtime / "maintenance-operations").glob("*.json")
        ]
        assert any(r["status"] == "ROLLED_BACK" for r in reports)
        assert not isolated.backup.completed_backups()
        with session() as s:
            assert s.get(Job, job.id).status == "RUNNING"
    finally:
        release.touch()
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=3)
        for pid in (processes or {}).values():
            if process_live(pid):
                os.kill(pid, signal.SIGKILL)



def slow_child_exit(monkeypatch, fake_waits, on_fake=lambda number: None):
    """The killed backup child exits only after ``fake_waits`` timed waits, as a child does
    whose SIGKILL waits for an fsync to return. Returns the count of waits that timed out."""
    killed, faked = set(), []
    original_killpg, original_wait = os.killpg, subprocess.Popen.wait

    def killpg(pgid, number):
        if number == signal.SIGKILL:
            killed.add(pgid)
        return original_killpg(pgid, number)

    def wait(self, timeout=None):
        if self.pid in killed and timeout is not None and len(faked) < fake_waits:
            faked.append(timeout)
            on_fake(len(faked))
            raise subprocess.TimeoutExpired(self.args, timeout)
        return original_wait(self, timeout)

    monkeypatch.setattr(os, "killpg", killpg)
    monkeypatch.setattr(subprocess.Popen, "wait", wait)
    return faked


def stop_backup_child(job, marker, action, stopped):
    """Freeze the child at its dump, so only the parent's recovery can roll it back, then
    stop the run like the user (pause) or the worker (parent_stop) does."""
    processes = json.loads(marker.read_text())
    os.kill(processes["backup_pid"], signal.SIGSTOP)
    if action == "pause":
        with session() as s, s.begin():
            current = s.get(Job, job.id)
            current.requested_action = "pause"
            current.control_version += 1
            current.status = "PAUSE_REQUESTED"
    else:
        stopped.set()
    return processes


@pytest.mark.parametrize("action", ["pause", "parent_stop"])
def test_stopped_backup_rolls_back_after_a_slow_child_exit(isolated, monkeypatch, action):
    marker, release = slow_dump(isolated, monkeypatch)
    job = make_job()
    leases = []

    def on_fake(number):
        # The parent keeps a lease it still holds while the child exits.
        with session() as s, s.begin():
            current = s.get(Job, job.id)
            leases.append((now(), current.lease_until))
            if number == 1 and action == "parent_stop":
                current.lease_until = now() + timedelta(seconds=1)

    faked = slow_child_exit(monkeypatch, 3, on_fake)
    stopped, errors = threading.Event(), []

    def run():
        try:
            maintenance.execute_maintenance(job, stopping=stopped.is_set)
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    processes = None
    try:
        wait_until(marker.exists, timeout=30, alive=thread.is_alive,
                   progress=lambda: maintenance_progress(isolated.runtime))
        processes = stop_backup_child(job, marker, action, stopped)
        thread.join(timeout=maintenance.MAINTENANCE_RECOVERY_TIMEOUT + 30)
        assert not thread.is_alive()
        assert not errors, [(type(exc).__name__, str(exc)) for exc in errors]
        assert len(faked) == 3
        [report] = [json.loads(p.read_text())
                    for p in (isolated.runtime / "maintenance-operations").glob("*.json")]
        assert report["status"] == "ROLLED_BACK"
        assert all(entry.get("released") for entry in report["resources"])
        assert not [p for p in (isolated.runtime / "backups").iterdir()
                    if p.name.endswith(report["id"][:12])]
        with session() as s:
            current = s.get(Job, job.id)
            assert current.status == {"pause": "PAUSED"}.get(action, "RUNNING")
            if action == "parent_stop":
                # Renewed after the 1 s lease set at the first wait; measured when read,
                # so a slow rollback afterwards does not count against it.
                recorded_at, lease_until = leases[-1]
                assert lease_until - recorded_at > timedelta(seconds=20)
            assert s.scalar(select(func.count()).select_from(MaintenanceRun)) == 0
    finally:
        stopped.set()
        release.touch()
        for pid in (processes or {}).values():
            if process_live(pid):
                os.kill(pid, signal.SIGKILL)
        thread.join(timeout=maintenance.MAINTENANCE_RECOVERY_TIMEOUT + 30)


def test_child_that_never_exits_fails_the_job_with_its_rollback_error(
    isolated, monkeypatch, caplog
):
    import fcntl

    from iirp.jobs.handlers import execute_business

    marker, release = slow_dump(isolated, monkeypatch)
    job = make_job()
    lock = (isolated.runtime / "maintenance.lock").open("a")

    def hold_lock(_number):
        # The stuck child would still hold the maintenance lock its rollback needs.
        fcntl.flock(lock, fcntl.LOCK_EX)

    monkeypatch.setattr(maintenance, "CHILD_EXIT_MAX_SECONDS", 1)
    monkeypatch.setattr(maintenance, "CHILD_EXIT_POLL_SECONDS", 0.1)
    faked = slow_child_exit(monkeypatch, 10**6, hold_lock)
    stopped = threading.Event()
    thread = threading.Thread(target=execute_business, args=(job,),
                              kwargs={"stopping": stopped.is_set})
    thread.start()
    processes = None
    try:
        wait_until(marker.exists, timeout=30, alive=thread.is_alive,
                   progress=lambda: maintenance_progress(isolated.runtime))
        processes = stop_backup_child(job, marker, "parent_stop", stopped)
        thread.join(timeout=maintenance.MAINTENANCE_RECOVERY_TIMEOUT + 30)
        assert not thread.is_alive()
        assert faked
        assert "still running after kill" in caplog.text
        operations = isolated.runtime / "maintenance-operations"
        assert list(operations.glob("*.recovery-error.log"))
        with session() as s:
            # Not left RUNNING: the job ends with the rollback's failure.
            assert s.get(Job, job.id).status == "FAILED"
    finally:
        stopped.set()
        release.touch()
        lock.close()
        for pid in (processes or {}).values():
            if process_live(pid):
                os.kill(pid, signal.SIGKILL)
        thread.join(timeout=maintenance.MAINTENANCE_RECOVERY_TIMEOUT + 30)


def test_background_io_goes_on_when_ionice_does_not_start_in_time(monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location(
        "maintenance_" + uuid.uuid4().hex, ROOT / "scripts/backup.py"
    )
    backup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backup)
    niceness = []

    def slow_start(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(subprocess, "run", slow_start)
    monkeypatch.setattr(os, "nice", niceness.append)
    backup.background_file_io()
    assert niceness == [5]
    assert "best-effort" in capsys.readouterr().err


def blocking_tool(isolated, tool):
    """A ``pg_dump`` or ``pg_restore`` that names its process and the run's, then works
    until it is stopped; the other tool is the real one."""
    marker, binaries = isolated.runtime / "tool-processes.json", isolated.runtime / "cli-pg-bin"
    binaries.mkdir()
    fake = binaries / tool
    fake.write_text(
        f"#!{sys.executable}\n"
        "import json,os,time\nfrom pathlib import Path\n"
        f"marker=Path({str(marker)!r})\n"
        "partial=marker.with_suffix('.partial')\n"
        "partial.write_text(json.dumps({'tool_pid':os.getpid(),'backup_pid':os.getppid()}))\n"
        "partial.replace(marker)\n"
        "while True: time.sleep(0.1)\n"
    )
    fake.chmod(0o700)
    other = {"pg_dump": "pg_restore", "pg_restore": "pg_dump"}[tool]
    (binaries / other).symlink_to(isolated.backup.PGBIN / other)
    return marker, binaries


def backup_cli(isolated, binaries, *arguments):
    errors = isolated.runtime / ("cli-" + uuid.uuid4().hex + ".log")
    with errors.open("wb") as stream:
        run = subprocess.Popen(
            [sys.executable, str(ROOT / "scripts/backup.py"), *arguments],
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT / "backend"), "IIRP_PG_BIN": str(binaries)},
            stdout=subprocess.DEVNULL,
            stderr=stream,
        )
    return run, errors


def operation_journals(runtime):
    return set((runtime / "maintenance-operations").glob("*.json"))


def restore_database_exists(isolated, operation_id):
    return isolated.admin.execute(
        "SELECT 1 FROM pg_database WHERE datname=%s",
        ("iirp_v1_test_restore_" + operation_id[:12],),
    ).fetchone() is not None


def tool_running(isolated, marker, run):
    wait_until(marker.exists, timeout=30, alive=lambda: run.poll() is None,
               progress=lambda: maintenance_progress(isolated.runtime))
    processes = json.loads(marker.read_text())
    assert processes["backup_pid"] == run.pid
    return processes


@pytest.mark.parametrize(
    "command, stop",
    [
        ("verify", signal.SIGTERM),
        ("create", signal.SIGTERM),
        ("create", signal.SIGINT),
        ("verify", signal.SIGHUP),
    ],
)
def test_stopped_command_line_run_stops_its_tool_and_rolls_back(isolated, command, stop):
    arguments = [command]
    if command == "verify":
        arguments.append(str(isolated.backup.backup()))
    backups = isolated.backup.completed_backups()
    marker, binaries = blocking_tool(
        isolated, {"create": "pg_dump", "verify": "pg_restore"}[command])
    journals = operation_journals(isolated.runtime)
    run, errors = backup_cli(isolated, binaries, *arguments)
    processes = None
    try:
        processes = tool_running(isolated, marker, run)
        run.send_signal(stop)
        assert run.wait(timeout=60) == 128 + stop, errors.read_text()
        # The run waited for its tool before rolling back: nothing writes any more.
        assert not process_live(processes["tool_pid"])
        [journal] = operation_journals(isolated.runtime) - journals
        record = json.loads(journal.read_text())
        assert record["status"] == "ROLLED_BACK", record
        assert record["resources"] and all(entry.get("released")
                                           for entry in record["resources"])
        assert not restore_database_exists(isolated, record["id"])
        assert not list((isolated.runtime / "restores").glob(
            "iirp_v1_test_restore_" + record["id"][:12] + "*"))
        assert not list((isolated.runtime / "backups").glob("*" + record["id"][:12]))
        assert isolated.backup.completed_backups() == backups
    finally:
        run.kill()
        run.wait(timeout=5)
        for pid in (processes or {}).values():
            if process_live(pid):
                os.kill(pid, signal.SIGKILL)


def test_tool_stops_with_a_killed_command_line_run_and_recover_reclaims_it(isolated):
    directory = isolated.backup.backup()
    marker, binaries = blocking_tool(isolated, "pg_restore")
    journals = operation_journals(isolated.runtime)
    run, errors = backup_cli(isolated, binaries, "verify", str(directory))
    processes = None
    try:
        processes = tool_running(isolated, marker, run)
        run.kill()
        run.wait(timeout=5)
        # No handler runs on SIGKILL; the kernel stops the tool with its parent.
        wait_until(lambda: not process_live(processes["tool_pid"]), timeout=10)
        [journal] = operation_journals(isolated.runtime) - journals
        operation_id = json.loads(journal.read_text())["id"]
        assert json.loads(journal.read_text())["status"] == "RUNNING"
        assert restore_database_exists(isolated, operation_id)
        recovered, _errors = backup_cli(isolated, binaries, "recover", "--operation", operation_id)
        assert recovered.wait(timeout=60) == 0, _errors.read_text()
        assert json.loads(journal.read_text())["status"] == "ROLLED_BACK"
        assert not restore_database_exists(isolated, operation_id)
        assert not (isolated.runtime / "restores" / ("iirp_v1_test_restore_"
                                                      + operation_id[:12])).exists()
    finally:
        if run.poll() is None:
            run.kill()
            run.wait(timeout=5)
        for pid in (processes or {}).values():
            if process_live(pid):
                os.kill(pid, signal.SIGKILL)


def test_restore_rejects_fact_content_change_and_discards_own_database(isolated, monkeypatch):
    backup = isolated.backup
    seed_results(count=2)
    directory = backup.backup()
    original = backup.pg_command
    names = []

    def changed(tool, database, *args, **options):
        original(tool, database, *args, **options)
        names.append(database)
        with backup.connection(database) as conn:
            conn.execute("UPDATE analysis_result SET data='{}'::jsonb")

    monkeypatch.setattr(backup, "pg_command", changed)
    with pytest.raises(ValueError, match="事实内容哈希"):
        backup.restore_verify(directory)
    assert (
        isolated.admin.execute(
            "SELECT datname FROM pg_database WHERE datname=ANY(%s)", (names,)
        ).fetchall()
        == []
    )
    assert not list((isolated.runtime / "restores").iterdir())
    assert (directory / "manifest.json").is_file()
    assert json.loads((directory / "manifest.json").read_text())["restore_verified_at"] is None


def test_object_copy_interruption_discards_only_own_partial_and_keeps_original(
    isolated, monkeypatch
):
    backup = isolated.backup
    source = save_object(b"synthetic copy boundary evidence", "text/plain")
    with session() as s, s.begin():
        s.add(SourceObject(**source))
    original = backup.packs.PackWriter.add

    def broken(writer, *args):
        original(writer, *args)
        raise OSError("injected after source copy")

    monkeypatch.setattr(backup.packs.PackWriter, "add", broken)
    with pytest.raises(OSError, match="injected"):
        backup.backup()
    assert (
        isolated.runtime / source["relative_path"]
    ).read_bytes() == b"synthetic copy boundary evidence"
    assert not list((isolated.runtime / "backups").rglob("*.partial-*"))
    assert not list((isolated.runtime / "backups").glob(".pool-staging-*"))
    journals = [
        json.loads(path.read_text())
        for path in (isolated.runtime / "maintenance-operations").glob("*.json")
    ]
    assert all(record["status"] == "ROLLED_BACK" for record in journals)
    assert all(
        entry.get("released")
        for record in journals
        for entry in record["resources"]
        if entry["kind"] == "pool_staging_directory"
    )
    assert not backup.completed_backups()


def test_legacy_partial_journal_recovery_preserves_other_operations_and_published_pool(isolated):
    backup = isolated.backup
    operation_id = uuid.uuid4().hex
    pool = isolated.runtime / "backups" / "object-pool" / "objects" / "aa"
    pool.mkdir(parents=True)
    own = pool / ("synthetic.partial-" + operation_id)
    other = pool / ("synthetic.partial-" + uuid.uuid4().hex)
    published = pool / "synthetic-published"
    for path in (own, other, published):
        path.write_bytes(b"synthetic preserved source")
    backup._journal_write(
        {
            "id": operation_id,
            "source_database": isolated.database,
            "status": "RUNNING",
            "resources": [{"kind": "pool_partial", "value": str(own.resolve())}],
        }
    )
    result = backup.cleanup_owned_operation(operation_id)
    assert not result["failures"]
    assert not own.exists()
    assert other.read_bytes() == published.read_bytes() == b"synthetic preserved source"
    assert backup.cleanup_owned_operation(operation_id)["removed"] == []


def test_rollback_is_idempotent_and_never_redeletes_recreated_scratch(isolated, monkeypatch):
    backup = isolated.backup
    directory = backup.backup()
    names = []

    def broken(_tool, database, *_args, **_options):
        names.append(database)
        raise RuntimeError("injected")

    monkeypatch.setattr(backup, "pg_command", broken)
    with pytest.raises(RuntimeError):
        backup.restore_verify(directory)
    report = next(
        json.loads(p.read_text())
        for p in (isolated.runtime / "maintenance-operations").glob("*.json")
        if json.loads(p.read_text())["status"] == "ROLLED_BACK"
    )
    scratch = isolated.runtime / "restores" / names[0]
    scratch.mkdir()
    (scratch / "new-user-file").write_text("preserve")
    assert backup.cleanup_owned_operation(report["id"])["removed"] == []
    assert (scratch / "new-user-file").read_text() == "preserve"


@pytest.mark.slow
def test_table_hash_streams_large_synthetic_table_with_bounded_python_memory(isolated):
    import tracemalloc

    backup = isolated.backup
    with backup.connection() as conn:
        conn.execute("CREATE TABLE synthetic_hash_rows(id int PRIMARY KEY, payload text NOT NULL)")
        conn.execute(
            "INSERT INTO synthetic_hash_rows SELECT n, repeat('synthetic-',100) FROM generate_series(1,100000) n"
        )
    tracemalloc.start()
    started = time.monotonic()
    try:
        with backup.connection() as conn:
            original_fraction = conn.execute("SHOW cursor_tuple_fraction").fetchone()[0]
            fingerprints = backup.table_fingerprints(conn)
            assert conn.execute("SHOW cursor_tuple_fraction").fetchone()[0] == original_fraction
            ordered = backup.table_fingerprints(conn, version=1)
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    duration = time.monotonic() - started
    assert fingerprints["synthetic_hash_rows"]["count"] == 100000
    # Independent known rows and ordering, without the streaming SQL implementation.
    expected = hashlib.sha256()
    for identifier in range(1, 100001):
        payload = json.dumps({"id": identifier, "payload": "synthetic-" * 100}).encode()
        expected.update(len(payload).to_bytes(8, "big"))
        expected.update(payload)
    assert ordered["synthetic_hash_rows"]["sha256"] == expected.hexdigest()
    assert peak < 8 * 1024**2
    (isolated.runtime / "synthetic-hash-measurement.json").write_text(
        json.dumps({"rows": 100000, "python_peak_bytes": peak, "seconds": duration})
    )
