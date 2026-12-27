"""Consistent pg_dump + same-snapshot immutable object manifest; isolated restore only."""

import argparse
import hashlib
import io
import json
import logging
import os
import queue
import re
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
from iirp.config import settings
from iirp.messages import UserError, msg
from iirp.storage import backup_location, packs
from iirp.storage.capacity import (
    RESTORE_PARTS,
    capacity_sufficient,
    restore_bytes,
    temporary_bytes,
)
from iirp.storage.maintenance import (
    RECOVERY_WAIT_SECONDS,
    SCHEDULED_WAIT_SECONDS,
    SCRATCH_DATABASE_DROP_SECONDS,
)
from psycopg import sql
from sqlalchemy.engine import make_url

PGBIN = Path(os.environ.get("IIRP_PG_BIN", "/usr/lib/postgresql/18/bin"))
MANAGED_JOB = None
OPERATION_ID = None
_OPERATION = None
_LAST_PROGRESS = 0.0
# (stage, monotonic start) each time the reported stage changes; table names are
# folded into their stage so the managed result stays a short per-stage summary.
_STAGE_LOG = []
# Restore-verified backups kept by retention, besides the newest backup.
KEEP_BACKUPS = 2
# Table fingerprints new backups record (``table_fingerprint_version`` in the manifest):
# 1 hashes rows in primary-key order, 2 adds row hashes in any order (``RowMultisetHash``).
FINGERPRINT_VERSION = 2
# Rows per version-1 fingerprint statement; bounds each statement under the 5-minute timeout.
FINGERPRINT_BATCH_ROWS = 5000
# Heap blocks (8 kB) per version-2 fingerprint statement: 32 MB of table read in block order.
FINGERPRINT_BATCH_BLOCKS = 4096
# Names a configured backup directory takes: ones its disk's other systems (Windows) accept.
SAFE_NAME = re.compile(r"[A-Za-z0-9._-]+")
# Damaged packs or objects listed in the operation journal and the job's result.
DAMAGE_SHOWN = 20
# Packs no backup references any more that one retention run deletes at most.
PACK_REMOVALS = 16


# Restore IO can temporarily prevent auxiliary connections. Actual publication still
# requires a fresh lease check; retries never extend the parent's stall/total caps.
AUXILIARY_RETRY_SECONDS = 10 * 60
log = logging.getLogger(__name__)


def transient_connection_error(exc):
    return isinstance(exc, psycopg.OperationalError) and (
        exc.sqlstate is None or exc.sqlstate.startswith("08")
        or exc.sqlstate in {"53300", "57P01", "57P02", "57P03"})


class ConnectionRetry:
    def __init__(self, purpose):
        self.purpose = purpose
        self.failed_at = None
        self.warned_at = None

    def failed(self, exc):
        if not transient_connection_error(exc):
            raise exc
        current = time.monotonic()
        if self.failed_at is None:
            self.failed_at = current
        elapsed = current - self.failed_at
        if elapsed > AUXILIARY_RETRY_SECONDS:
            raise exc
        if self.warned_at is None or current - self.warned_at >= 60:
            log.warning("backup auxiliary connection unavailable; retrying purpose=%s "
                        "error=%s elapsed=%.1fs limit=%ss", self.purpose,
                        type(exc).__name__, elapsed, AUXILIARY_RETRY_SECONDS)
            self.warned_at = current
            if _OPERATION is not None:
                _OPERATION.setdefault("connection_warnings", {})[self.purpose] = {
                    "error": type(exc).__name__, "elapsed_seconds": round(elapsed, 1),
                    "observed_at": datetime.now(timezone.utc).isoformat(), "recovered_at": None}
                _journal_write(_OPERATION)

    def succeeded(self):
        if self.failed_at is not None:
            log.info("backup auxiliary connection recovered purpose=%s", self.purpose)
            self.record_recovery()
        self.failed_at = self.warned_at = None

    def record_recovery(self):
        if _OPERATION is None:
            return
        warning = _OPERATION.get("connection_warnings", {}).get(self.purpose)
        if warning is not None:
            warning["recovered_at"] = datetime.now(timezone.utc).isoformat()
            _journal_write(_OPERATION)


_CONTROL_RETRY = ConnectionRetry("publication_guard")


def backups_dir():
    return settings().backups_dir


def usable_backups_dir():
    """Where a new backup goes. A configured directory that cannot take it fails the backup
    before anything is written; it never falls back to the runtime directory."""
    backup_location.require_usable()
    root = backups_dir()
    if not backup_location.configured():
        root.mkdir(parents=True, exist_ok=True)
    return root


def share(path):
    """In a configured backup directory, give a new file or directory that directory's group
    (the worker joins it), so the disk's owner can read and remove backups; owner-only
    modes stay as they are in the runtime directory."""
    if not backup_location.configured() or not path.is_relative_to(backups_dir()):
        return
    if not SAFE_NAME.fullmatch(path.name):
        raise ValueError("backup file name is not portable")
    group = backups_dir().stat().st_gid
    if path.stat().st_gid != group:
        os.chown(path, -1, group)
    mode = path.stat().st_mode
    os.chmod(path, (mode & 0o700) | ((mode & 0o700) >> 3))


def make_directories(path):
    """Create ``path`` and missing parents below the backup directory, sharing each."""
    missing = []
    while not path.exists():
        missing.append(path)
        path = path.parent
    for directory in reversed(missing):
        try:
            directory.mkdir()
        except FileExistsError:
            continue
        share(directory)


@contextmanager
def maintenance_lock(wait_seconds=0):
    # Reentrant composition is explicit: public wrappers lock, private helpers do not.
    from iirp.storage.maintenance import maintenance_lock as acquire

    with acquire(wait_seconds):
        yield


def _journal_write(record):
    path = settings().runtime_dir / "maintenance-operations" / (record["id"] + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".partial")
    with temporary.open("w") as stream:
        json.dump(record, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def progress(stage, completed=None, total=None, *, force=False, observed_at=None):
    """Persist real work, keeping its observation time when delivery needs a retry."""
    global _LAST_PROGRESS
    current = time.monotonic()
    name = stage.split(":")[0]
    if not _STAGE_LOG or _STAGE_LOG[-1][0] != name:
        _STAGE_LOG.append((name, current))
    if not force and current - _LAST_PROGRESS < 5:
        return False
    _LAST_PROGRESS = current
    record = {"stage": stage, "completed": completed, "total": total,
              "updated_at": observed_at or datetime.now(timezone.utc).isoformat()}
    if MANAGED_JOB is not None:
        try:
            with publication_guard(required=False) as verified:
                if verified is False:
                    return False
        except psycopg.Error as exc:
            # This guard body only checks control: a lost commit response is safe to retry.
            _CONTROL_RETRY.failed(exc)
            return False
    if _OPERATION is not None:
        # A failed run's journal then says where its time went (``backup_failure``).
        _OPERATION["progress"] = record
        _OPERATION["stage_seconds"] = stage_seconds()
        _journal_write(_OPERATION)
    print(json.dumps(record), flush=True)
    return True


def byte_progress(stage):
    """Count bytes actually read or written; blocked IO cannot renew progress."""
    completed = 0

    def advanced(size):
        nonlocal completed
        if not size:
            return
        completed += size
        progress(stage + ":bytes", completed)

    return advanced


def stage_seconds():
    """Seconds per stage, from its first progress record to the next stage's."""
    ends = [start for _name, start in _STAGE_LOG[1:]] + [time.monotonic()]
    totals = {}
    for (name, start), end in zip(_STAGE_LOG, ends):
        totals[name] = round(totals.get(name, 0) + end - start, 1)
    return totals


def physical_offset(path):
    """Linux FIEMAP is only an ordering hint; all bytes still require SHA checks.

    Unsupported filesystems/permissions safely use path order. Never use extents
    to read device bytes: regular file IO preserves filesystem semantics.
    """
    if not sys.platform.startswith("linux"):
        return None
    import fcntl

    try:
        with path.open("rb") as stream:
            # struct fiemap (32 B), followed by one fiemap_extent (56 B).
            request = bytearray(struct.pack("QQIIII", 0, 2**64 - 1, 0, 0, 1, 0) + bytes(56))
            fcntl.ioctl(stream.fileno(), 0xC020660B, request)
        count = struct.unpack_from("I", request, 20)[0]
        return struct.unpack_from("Q", request, 40)[0] if count else None
    except (OSError, ValueError):
        return None


def ordered_objects(root, entries, stage):
    """Order file reads for disk locality without changing canonical manifests."""
    indexed = []
    for number, entry in enumerate(entries, 1):
        offset = physical_offset(object_path(root, entry))
        indexed.append(((offset is None, offset or 0, entry["sha256"]), entry))
        if number % 1000 == 0:
            progress(stage + "_layout", number, len(entries))
    indexed.sort(key=lambda row: row[0])
    progress(stage + "_layout", len(entries), len(entries), force=True)
    return [row[1] for row in indexed]


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def filesystem_sync(path):
    """Flush the filesystem holding ``path`` (Linux syncfs); False where unavailable."""
    if not sys.platform.startswith("linux"):
        return False
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    syncfs = getattr(libc, "syncfs", None)
    if syncfs is None:
        return False
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        if syncfs(descriptor) != 0:
            raise OSError(ctypes.get_errno(), "backup filesystem sync failed")
    finally:
        os.close(descriptor)
    return True


# A configured backup directory is on another disk, which may be far slower than the
# database's: an SMR disk takes small files at about 1 MB/s. Its pages written and not yet
# on disk count against the kernel's global dirty limit; once a slow disk holds most of it,
# every writer on the host, the database included, waits for that disk. Bulk writes,
# links and removals there are flushed every FLUSH_BYTES or FLUSH_FILES.
FLUSH_BYTES = 8 * 1024**2
FLUSH_FILES = 256
_UNFLUSHED = {"bytes": 0, "files": 0}


def flushed(path, size=0):
    """Count one file written, linked or removed at ``path``; past the budget, flush the
    backup directory's filesystem. Only in a configured backup directory: flushing the
    runtime disk would also force out the database's own pages."""
    if not backup_location.configured() or not path.is_relative_to(backups_dir()):
        return
    _UNFLUSHED["bytes"] += size
    _UNFLUSHED["files"] += 1
    if _UNFLUSHED["bytes"] >= FLUSH_BYTES or _UNFLUSHED["files"] >= FLUSH_FILES:
        filesystem_sync(backups_dir())
        _UNFLUSHED.update(bytes=0, files=0)


def _rmtree(path):
    """``shutil.rmtree``, counting each removed file and directory with ``flushed``."""
    if not backup_location.configured() or not path.is_relative_to(backups_dir()):
        shutil.rmtree(path)
        return
    for parent, directories, files in os.walk(path, topdown=False):
        for name in files + [d for d in directories if os.path.islink(os.path.join(parent, d))]:
            os.unlink(os.path.join(parent, name))
            flushed(path)
        for name in directories:
            if not os.path.islink(os.path.join(parent, name)):
                os.rmdir(os.path.join(parent, name))
                flushed(path)
    os.rmdir(path)


def durable_objects(root, entries):
    """Flush verified independent files before publishing a completed manifest.

    syncfs flushes this filesystem once on Linux, avoiding hundreds of thousands
    of small fsync barriers. Portable fallback fsyncs files individually.
    """
    if filesystem_sync(root):
        progress("objects_durable", len(entries), len(entries), force=True)
        return
    for number, entry in enumerate(entries, 1):
        with object_path(root, entry).open("rb") as stream:
            os.fsync(stream.fileno())
        progress("objects_durable", number, len(entries))
    for path in {object_path(root, entry).parent for entry in entries}:
        sync_directory(path)
    sync_directory(root)


def _track(kind, value, **metadata):
    if _OPERATION is not None:
        entry = {"kind": kind, "value": str(value), **metadata}
        _OPERATION["resources"].append(entry)
        _journal_write(_OPERATION)
        return entry
    return None


def owned_directory(kind, path):
    """Journal intent before mkdir, but never claim an existing directory.

    Even a random-name collision does not grant cleanup ownership. In
    particular, a failed restore must not delete someone else's restore point.
    """
    if path.exists() or path.is_symlink():
        raise FileExistsError("维护目标已存在；不会覆盖或清理已有目录")
    entry = _track(kind, path.resolve(), ownership="pending")
    try:
        path.mkdir(parents=True, mode=0o700)
    except FileExistsError:
        # A different creator may win between exists() and mkdir().
        if entry is not None:
            entry["released"] = True
            _journal_write(_OPERATION)
        raise
    share(path)
    if entry is not None:
        created = path.stat()
        entry["ownership"] = {"device": created.st_dev, "inode": created.st_ino}
        _journal_write(_OPERATION)


def _remove_owned_resource(entry, operation_id):
    """Apply the same identity fence to rollback and successful scratch discard.

    Legacy per-file partial journals remain readable. Missing directory/DB
    ownership cannot prove that a target has not been replaced, so retain it.
    """
    runtime = settings().runtime_dir.resolve()
    backups = backups_dir().resolve()
    kind, value = entry.get("kind"), entry.get("value", "")
    if kind == "restore_database":
        expected = "iirp_v1_test_restore_" + operation_id[:12]
        if value != expected:
            raise ValueError("拒绝清理非本轮随机恢复数据库")
        # Dropped on the server it was created on; journals written before restore servers
        # existed name none, and their databases are on the live server.
        restore = entry.get("server") == "restore"
        with connection("postgres", autocommit=True, restore=restore) as conn:
            existing = conn.execute(
                "SELECT oid FROM pg_database WHERE datname=%s", (value,)
            ).fetchone()
            if not existing:
                return True
            if existing and entry.get("ownership") != {"database_oid": existing[0]}:
                raise ValueError("恢复库所有权未确认或已替换；保留目标供核对")
            conn.execute(f"SET statement_timeout='{SCRATCH_DATABASE_DROP_SECONDS}s'")
            conn.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(value))
            )
        return True
    path = Path(value)
    if (path.is_symlink() or path.resolve() != path
            or not (path.is_relative_to(runtime) or path.is_relative_to(backups))):
        raise ValueError("拒绝清理无效维护路径")
    if kind == "pool_partial":
        pool = backups / "object-pool" / "objects"
        if not path.is_relative_to(pool) or not path.name.endswith(".partial-" + operation_id):
            raise ValueError("拒绝清理非本轮暂存原文")
        path.unlink(missing_ok=True)
        return True
    if kind == "restore_directory":
        expected = runtime / "restores" / ("iirp_v1_test_restore_" + operation_id[:12])
        if path != expected:
            raise ValueError("拒绝清理非本轮恢复目录")
    elif kind == "backup_directory":
        if path.parent != backups or not path.name.endswith(operation_id[:12]):
            raise ValueError("拒绝清理非本轮备份目录")
        if (path / "manifest.json").exists():
            return False
    elif kind == "pool_staging_directory":
        # A move stages new packs in its target, which ``--back`` is runtime/backups.
        if path not in {root / (".pool-staging-" + operation_id)
                        for root in (backups, runtime / "backups")}:
            raise ValueError("拒绝清理非本轮原文暂存目录")
    elif kind == "retention_trash":
        if path.parent != backups / (".trash-" + operation_id):
            raise ValueError("拒绝清理非本轮保留删除暂存")
    else:
        raise ValueError("未知维护资源类型")
    if path.exists():
        current = path.stat()
        if entry.get("ownership") != {"device": current.st_dev, "inode": current.st_ino}:
            raise ValueError("目录所有权未确认或已替换；保留目标供核对")
        remove_tree(path)
    return True


def remove_tree(path):
    """``shutil.rmtree`` one object prefix directory at a time, each counted as progress:
    a backup or restore copy holds every source file, more than a busy disk removes
    within the stall bound."""
    objects = path / "objects"
    if objects.is_dir() and not objects.is_symlink():
        for number, child in enumerate(sorted(objects.iterdir()), 1):
            if child.is_dir() and not child.is_symlink():
                _rmtree(child)
            else:
                child.unlink()
                flushed(child)
            progress("remove_directory", number)
    _rmtree(path)


def open_operation(operation_id):
    """(journal, None) of a run that may have something to reclaim, else (None, why not)."""
    if (
        not isinstance(operation_id, str)
        or len(operation_id) != 32
        or any(c not in "0123456789abcdef" for c in operation_id)
    ):
        raise ValueError("无效维护操作标识")
    runtime = settings().runtime_dir.resolve()
    journal = runtime / "maintenance-operations" / (operation_id + ".json")
    if not journal.is_file() or journal.is_symlink():
        return None, "没有本次操作记录"
    record = json.loads(journal.read_text())
    database = make_url(settings().database_url).database
    if record.get("id") != operation_id or record.get("source_database") != database:
        raise ValueError("维护操作不属于当前项目数据库")
    if record.get("status") in {"SUCCEEDED", "ROLLED_BACK"}:
        return None, "该操作已完成，不重复删除资源"
    return record, None


def recover_operation(operation_id):
    """What a worker asks for after each backup it ran. A run that finished has nothing to
    reclaim, so whoever holds the maintenance lock by then does not fail it."""
    record, reason = open_operation(operation_id)
    if record is None:
        return {"removed": [], "reason": reason}
    with maintenance_lock(RECOVERY_WAIT_SECONDS):
        return cleanup_owned_operation(operation_id)


def cleanup_owned_operation(operation_id, *, stoppable=False):
    """Reclaim only unpublished resources registered by this exact invocation.

    This is rollback of private scratch space, not retention of existing backups.
    No directory/database scan or user-supplied restore target is accepted. A stop
    signal ends one resource and the rollback goes on with the next; ``stoppable``, for
    an old run reclaimed inside a live one, ends the live one instead.
    """
    record, reason = open_operation(operation_id)
    if record is None:
        return {"removed": [], "reason": reason}
    removed, failures = [], []
    for entry in reversed(record.get("resources", [])):
        if entry.get("released"):
            continue
        kind, value = entry.get("kind"), entry.get("value", "")
        try:
            if not _remove_owned_resource(entry, operation_id):
                continue
            entry["released"] = True
            _journal_write(record)
            removed.append({"kind": kind, "value": value})
        except (OSError, ValueError, psycopg.Error) as exc:
            if stoppable and isinstance(exc, InterruptedError):
                raise
            failures.append({"kind": kind, "error": type(exc).__name__})
    record["cleanup"] = {"removed": removed, "failures": failures}
    record["status"] = "CLEANUP_FAILED" if failures else "ROLLED_BACK"
    _journal_write(record)
    return record["cleanup"]


def recover_interrupted():
    """Reclaim what runs that ended without a rollback left behind.

    A run that fails or is stopped rolls itself back, or its worker does. A power cut, or a kill
    of the whole container, leaves neither: its restored files and scratch database, as large as
    the live ones, would stay. The caller holds the maintenance lock, as every run does until its
    journal says how it ended, so a journal still open belongs to a run that is gone. What cannot
    be reclaimed is logged and tried again by the next backup; it never fails this one.
    """
    directory = settings().runtime_dir / "maintenance-operations"
    for journal in sorted(directory.glob("*.json")) if directory.is_dir() else []:
        identifier = journal.stem
        if _OPERATION is not None and identifier == _OPERATION["id"]:
            continue
        try:
            if json.loads(journal.read_text()).get("status") not in OPEN_RUNS:
                continue
            found = cleanup_owned_operation(identifier, stoppable=True)
        except InterruptedError:
            raise  # This run was stopped, or lost its lease, meanwhile.
        except (OSError, ValueError, AttributeError) as exc:
            log.warning("interrupted maintenance run not reclaimed operation=%s type=%s",
                        identifier, type(exc).__name__)
            continue
        log.warning("interrupted maintenance run reclaimed operation=%s removed=%s failures=%s",
                    identifier, len(found.get("removed", [])), len(found.get("failures", [])))


# Journal states of a run that has not finished or rolled back.
OPEN_RUNS = ("RUNNING", "FAILED", "CLEANUP_FAILED")


@contextmanager
def operation():
    global _OPERATION
    identifier = OPERATION_ID or uuid.uuid4().hex
    if len(identifier) != 32 or any(c not in "0123456789abcdef" for c in identifier):
        raise ValueError("无效维护操作标识")
    journal = settings().runtime_dir / "maintenance-operations" / (identifier + ".json")
    if journal.exists():
        raise ValueError("维护操作标识已存在，不覆盖既有操作记录")
    _CONTROL_RETRY.succeeded()
    _OPERATION = {
        "id": identifier,
        "source_database": make_url(settings().database_url).database,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "RUNNING",
        "resources": [],
    }
    _journal_write(_OPERATION)
    try:
        yield
    except BaseException as exc:
        if isinstance(exc, packs.PackError):
            report_damage([exc])
        _OPERATION["status"] = "FAILED"
        _OPERATION["error"] = type(exc).__name__
        _journal_write(_OPERATION)
        cleanup_owned_operation(identifier)
        raise
    else:
        _OPERATION["status"] = "SUCCEEDED"
        _journal_write(_OPERATION)
    finally:
        _OPERATION = None


def require_capacity(required, purpose, path=None):
    """Free space on the disk of ``path`` (default: the runtime directory) for ``required``
    bytes plus the reserve."""
    free = shutil.disk_usage(path or settings().runtime_dir).free
    if not capacity_sufficient(free, required, settings().min_free_bytes):
        details = {"required_bytes": required, "free_bytes": free,
                   "reserve_bytes": settings().min_free_bytes}
        if _OPERATION is not None:
            _OPERATION["capacity_failure"] = details
            _journal_write(_OPERATION)
        raise OSError(msg("maintenance.backup_capacity", **details))
    return {
        "estimated_temporary_bytes": required,
        "free_bytes_before": free,
        "reserved_free_bytes": settings().min_free_bytes,
    }


@contextmanager
def publication_guard(*, required=True):
    """Serialize small filesystem publication/deletion steps with durable control.

    The worker renews the lease independently. The child cannot publish a
    manifest or prune backups after that lease/control version becomes stale.
    Additive partial files may remain after termination and are never backups.
    A progress check can skip a temporary outage; publication waits for verification.
    Only connection failures retry, never statement/lock timeouts or body mutations.
    """
    if MANAGED_JOB is None:
        yield
        return
    with ExitStack() as stack:
        while True:
            try:
                conn = stack.enter_context(connection())
                row = conn.execute(
                    "SELECT lease_token,control_version,lease_until,requested_action,status "
                    "FROM job WHERE id=%s FOR UPDATE", (MANAGED_JOB["id"],),
                ).fetchone()
                break
            except psycopg.Error as exc:
                stack.__exit__(*sys.exc_info())
                _CONTROL_RETRY.failed(exc)
                if not required:
                    yield False
                    return
                time.sleep(PG_PROGRESS_SECONDS)
        if (
            not row
            or row[0] != MANAGED_JOB["lease_token"]
            or row[1] != MANAGED_JOB["control_version"]
            or not row[2]
            or row[2] <= datetime.now(timezone.utc)
            or row[3]
            or row[4] != "RUNNING"
        ):
            raise InterruptedError("维护租约或控制版本已失效；停止发布与清理。")
        yield True
    _CONTROL_RETRY.succeeded()


def atomic_json(path, data):
    """Publish ``data`` at ``path`` through a partial file written in order: a manifest lists
    every source object (tens of MB), so in the backup directory it is written within the
    flush budget like a pack."""
    temporary = path.with_name(path.name + ".partial")
    temporary.unlink(missing_ok=True)
    output, pending, size = packs.Output(temporary, bounded(path)), [], 0
    advanced = byte_progress("manifest_write")
    try:
        for chunk in json.JSONEncoder(ensure_ascii=False, indent=2).iterencode(data):
            pending.append(chunk)
            size += len(chunk)
            if size >= packs.CHUNK:
                payload = "".join(pending).encode()
                output.write(payload)
                advanced(len(payload))
                pending, size = [], 0
        payload = "".join(pending).encode()
        output.write(payload)
        advanced(len(payload))
    finally:
        output.close()
    share(temporary)
    with publication_guard():
        temporary.replace(path)
        sync_directory(path.parent)


def excluded_table_data():
    """Tables whose structure is backed up without their rows: guests' sandboxes and usage
    counts (``iirp.guest``; at most three hours old, and guests' own), guests' 24-hour price
    caches (``guest_price_cache``; fetched again on use), and the tables optional
    features declare (``BACKUP_DATA_EXCLUDED``), such as values entered on this machine
    that must not leave it in a backup. Long-term daily bars (``long_price_bar``) are
    kept: the source holds only a code's current owner, so the history of a delisted,
    acquired or halted stock, or one the source truncated, cannot be downloaded again."""
    from iirp.dbroles import owned_tables
    from iirp.extensions import provided

    return ("guest_sandbox", "guest_usage", *owned_tables(), "guest_price_cache",
            "guest_price_cache_bar", *provided("BACKUP_DATA_EXCLUDED"))


class RowMultisetHash:
    """LtHash16 over rows: a hash of the multiset of rows, independent of their order.

    Each row expands (SHAKE-256) to 1024 lanes of 16 bits; the table's hash is the lane-wise
    sum modulo 2**16 (Lewi, Kim, Maykov, Weis, "Securing Update Propagation with Homomorphic
    Hashing", IACR ePrint 2019/227, the LtHash16 parameters also used by folly's LtHash).
    Finding two different multisets with one sum reduces to the short integer solution
    problem (about 200-bit security), so a changed, added, missing or repeated row changes
    the hash; a plain sum of SHA-256 values modulo 2**256 does not have that property
    (Wagner's generalized birthday attack, CRYPTO 2002). Even and odd lanes add up in
    separate integers whose 32-bit slots hold up to 65535 lane values before carrying.
    """

    LANES = 1024
    _SLOTS = int.from_bytes(b"\xff\xff\x00\x00" * (LANES // 2), "little")

    def __init__(self):
        self._even = self._odd = self._pending = 0

    def add(self, payload):
        value = int.from_bytes(hashlib.shake_256(payload).digest(2 * self.LANES), "little")
        self._even += value & self._SLOTS
        self._odd += (value >> 16) & self._SLOTS
        self._pending += 1
        if self._pending == 0xFFFF:
            self._reduce()

    def _reduce(self):
        self._even &= self._SLOTS
        self._odd &= self._SLOTS
        self._pending = 0

    def hexdigest(self):
        self._reduce()
        lanes = (self._even | self._odd << 16).to_bytes(2 * self.LANES, "little")
        return hashlib.sha256(lanes).hexdigest()


def table_fingerprints(conn, excluded=None, version=FINGERPRINT_VERSION):
    """Content, not only counts, from the same snapshot as pg_dump.

    PostgreSQL's JSONB serialization normalizes key ordering. Version 2 reads each table
    in physical block ranges (``_block_ranges``) and adds every row to a
    ``RowMultisetHash``: the disk reads sequentially, whatever the key order. Version 1,
    recorded by backups made before version 2 and recomputed when one is restored, hashes
    rows in primary-key order, read in bounded key ranges (``_key_ranges``). No statement
    sorts a whole keyed table. The caller holds one snapshot for every
    range (a REPEATABLE READ transaction). Tables in ``excluded`` (by default
    ``excluded_table_data()``) are skipped.
    """
    if version not in (1, 2):
        raise ValueError("不支持该备份格式；请使用匹配版本，不覆盖目标。")
    # Each range is read completely; optimize its plan for all of its rows.
    previous_fraction = conn.execute("SHOW cursor_tuple_fraction").fetchone()[0]
    conn.execute("SELECT set_config('cursor_tuple_fraction','1.0',true)")
    try:
        tables = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
        ).fetchall()
        result = {}
        excluded = excluded_table_data() if excluded is None else excluded
        for (table,) in tables:
            if table in excluded:
                continue
            started = time.perf_counter()
            if version == 2:
                fingerprint, ranges, name = RowMultisetHash(), _block_ranges(conn, table), "lthash"
            else:
                fingerprint, ranges, name = _OrderedHash(), _ordered_ranges(conn, table), "sha256"
            count = 0
            for number, (query, params) in enumerate(ranges, 1):
                with conn.cursor(name="backup_" + uuid.uuid4().hex) as cursor:
                    cursor.execute(query, params)
                    for (row,) in cursor:
                        fingerprint.add(row.encode())
                        count += 1
                        if count % 5000 == 0:
                            progress("table_fingerprint:" + table, count)
                # Empty/sparse ranges still read blocks, even without 5,000 rows.
                progress("table_fingerprint:" + table + ":ranges", number)
            result[table] = {"count": count, name: fingerprint.hexdigest()}
            print(json.dumps({"stage": "table_fingerprint", "table": table, "rows": count,
                              "seconds": time.perf_counter() - started}), flush=True)
        return result
    finally:
        if not conn.closed and conn.info.transaction_status != psycopg.pq.TransactionStatus.INERROR:
            conn.execute("SELECT set_config('cursor_tuple_fraction',%s,true)", (previous_fraction,))


class _OrderedHash:
    """Version 1: SHA-256 over every row, length-prefixed, in primary-key order."""

    def __init__(self):
        self._sha = hashlib.sha256()

    def add(self, payload):
        self._sha.update(len(payload).to_bytes(8, "big"))
        self._sha.update(payload)

    def hexdigest(self):
        return self._sha.hexdigest()


def _block_ranges(conn, table):
    """Yield (query, params) reading ``table`` in ranges of FINGERPRINT_BATCH_BLOCKS heap
    blocks (TID range scans), in block order. Every row the snapshot sees is in a block
    that existed when the snapshot was taken, and VACUUM truncates only blocks with no row
    any snapshot can see, so the size read here covers them; the last range has no upper
    bound all the same."""
    blocks = conn.execute(
        "SELECT pg_relation_size(%s::regclass) / current_setting('block_size')::bigint",
        (table,),
    ).fetchone()[0]
    rows = sql.SQL("SELECT to_jsonb(t)::text FROM {} t WHERE ctid >= %s::tid").format(
        sql.Identifier(table))
    start = 0
    while start + FINGERPRINT_BATCH_BLOCKS < blocks:
        end = start + FINGERPRINT_BATCH_BLOCKS
        yield rows + sql.SQL(" AND ctid < %s::tid"), (f"({start},0)", f"({end},0)")
        start = end
    yield rows, (f"({start},0)",)


def _ordered_ranges(conn, table):
    keys = conn.execute(
        "SELECT a.attname, format_type(a.atttypid, NULL) FROM pg_index i "
        "JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attnum=ANY(i.indkey) "
        "WHERE i.indrelid=%s::regclass AND i.indisprimary ORDER BY a.attnum",
        (table,),
    ).fetchall()
    return _key_ranges(conn, table, keys) if keys else [(_unkeyed_rows(table), ())]


def _key_ranges(conn, table, keys):
    """Yield (query, params) reading ``table`` in primary-key order, at most
    FINGERPRINT_BATCH_ROWS rows per query. The next range's upper key comes from the
    primary-key index (skip the batch, take one key), so each statement's time depends
    on the batch size, not the table size. A range then reads its rows by the index or
    a bitmap scan in heap order and sorts only that batch: UUID keys do not jump
    through the whole heap row by row, and wide rows are sorted a batch at a time."""
    columns = sql.SQL(",").join(sql.Identifier(name) for name, _type in keys)
    key = sql.SQL("({})").format(columns)
    value = sql.SQL("({})").format(sql.SQL(",").join(
        sql.SQL("%s::") + sql.SQL(type_name) for _name, type_name in keys))
    rows = sql.SQL("SELECT to_jsonb(t)::text FROM {} t").format(sql.Identifier(table))
    order = sql.SQL(" ORDER BY {}").format(columns)
    last = None
    while True:
        after = (sql.SQL(" WHERE {} > {}").format(key, value) if last else sql.SQL(""))
        upper = conn.execute(
            sql.SQL("SELECT {} FROM {} t{}{} OFFSET %s LIMIT 1").format(
                columns, sql.Identifier(table), after, order),
            (*(last or ()), FINGERPRINT_BATCH_ROWS - 1),
        ).fetchone()
        if upper is None:
            yield rows + after + order, tuple(last or ())
            return
        bounded = (sql.SQL(" AND ") if last else sql.SQL(" WHERE "))
        yield (rows + after + bounded + sql.SQL("{} <= {}").format(key, value) + order,
               (*(last or ()), *upper))
        last = upper


def _unkeyed_rows(table):
    # A table without a primary key has no index order to follow: one sorted read.
    return sql.SQL("SELECT to_jsonb(t)::text FROM {} t ORDER BY to_jsonb(t)::text").format(
        sql.Identifier(table))


def source_objects(conn):
    """(sha256, relative_path, byte_size) of every source object, by hash. The table is read
    in block order and sorted here: following the key's index reads the heap at random."""
    return sorted(conn.execute(
        "SELECT sha256, relative_path, byte_size FROM source_object").fetchall())


def restored_facts_match(restored, recorded):
    """Every table the backup fingerprinted restored with the same rows; any other table
    was dumped as structure only and restored empty. The latter covers the tables
    excluded when the backup was made, such as ``long_price_bar`` in backups from before
    the bars were kept: those restore without bars, which the long-term update downloads
    again from each series' saved start."""
    return (all(restored.get(table) == facts for table, facts in recorded.items())
            and all(facts["count"] == 0 for table, facts in restored.items()
                    if table not in recorded))


def server_url(restore=False):
    """The live database's server, or with ``restore`` the one restore checks use."""
    config = settings()
    return make_url(config.restore_database_url if restore and config.restore_database_url
                    else config.database_url)


def connection(database=None, autocommit=False, *, restore=False):
    """A session on the live database (by default), or on ``database`` on the live server,
    or with ``restore`` on the restore server, which never holds the live database."""
    url = server_url(restore)
    if restore and database is None:
        raise ValueError("restore sessions name their scratch database")
    return psycopg.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        dbname=database or url.database,
        autocommit=autocommit,
        connect_timeout=3,
        application_name="iirp_backup",
        options="-c statement_timeout=300000 -c lock_timeout=5000",
    )


def pg_command(tool, database, *args, output=None, restore=False):
    """Run pg_dump or pg_restore, recording each item it works on as progress. With
    ``output``, the tool's standard output is written there in order, within the flush
    budget in the backup directory (``packs.Output``).

    One run takes many minutes on a busy disk, longer than the stall bound. ``--verbose``
    names each item (a table's rows, an index, a constraint) as it starts, and the
    server's progress views count the rows and blocks of the running one; both are real
    work. The stall bound then holds an item that stops advancing, not the whole run.
    ``restore`` runs it against the restore server (``server_url``).
    """
    url = server_url(restore)
    env = {
        **os.environ,
        "PGHOST": str(url.host),
        "PGPORT": str(url.port),
        "PGUSER": url.username,
        "PGPASSWORD": url.password,
        "PGDATABASE": database,
        "PGAPPNAME": "iirp_backup",
    }
    progress(tool, force=True)
    process = subprocess.Popen([str(PGBIN / tool), "--verbose", *map(str, args)], env=env,
                               stdout=subprocess.PIPE if output else subprocess.DEVNULL,
                               stderr=subprocess.PIPE, preexec_fn=stops_with_parent())
    lines, failed, copied = queue.Queue(), [], [0]
    reader = threading.Thread(target=lambda: [lines.put(line) for line in io.TextIOWrapper(
        process.stderr, errors="replace")], daemon=True)
    reader.start()

    def advanced(size):
        copied[0] += size

    def copy():
        try:
            packs.copy_file(process.stdout, output, bounded=bounded(output), progress=advanced)
        except BaseException as exc:
            failed.append(exc)
            process.kill()

    copier = threading.Thread(target=copy, daemon=True)
    if output:
        copier.start()
    tail, item, item_started, counters, shown = [], tool, time.monotonic(), None, tool
    pending, observed_at = None, None
    try:
        with ServerProgress(database, restore) as server:
            while reader.is_alive() or not lines.empty() or (output and copier.is_alive()):
                try:
                    line = lines.get(timeout=PG_PROGRESS_SECONDS).rstrip()
                except queue.Empty:
                    # A quiet tool is working on its last named item: record that item
                    # even within the rate limit, so a stall names the right one.
                    server_counts = server.read()
                    previous_server = pending[1:] if pending else (0, 0, 0, None)
                    current = (copied[0], *(server_counts if server_counts is not None
                                             else previous_server))
                    if not copied[0] and server_counts is None:
                        current = None
                    # Retrying delivery must not make an old observation look fresh.
                    if current is not None and current != pending:
                        pending, observed_at = current, datetime.now(timezone.utc).isoformat()
                    if item != shown or (pending is not None and pending != counters):
                        if progress(item, sum(pending[:4]) if pending else None, force=True,
                                    observed_at=observed_at):
                            counters, shown = pending, item
                    continue
                tail = (tail + [line])[-20:]
                text = line.removeprefix(tool + ": ")
                if text != line and not text.startswith(PG_NOTICES):
                    _record_item(item, time.monotonic() - item_started)
                    item, item_started, counters = tool + ":" + text[:160], time.monotonic(), None
                    pending, observed_at = None, datetime.now(timezone.utc).isoformat()
                    if progress(item, observed_at=observed_at):
                        shown = item
        _record_item(item, time.monotonic() - item_started)
    finally:
        stop_tool(process)
    if output:
        copier.join()
    if failed:
        raise failed[0]
    if process.wait():
        # The tool's own last lines go to this child's error log, never to the job.
        print("\n".join(tail), file=sys.stderr, flush=True)
        raise subprocess.CalledProcessError(process.returncode, tool)


def stop_tool(process):
    """Stop a pg_dump or pg_restore that is still running. SIGTERM first: the tool then
    cancels its running server statement (a COPY, an index build) and exits; SIGKILL only
    after PG_STOP_SECONDS."""
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(PG_STOP_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def stops_with_parent():
    """On Linux, a ``preexec_fn`` that has the kernel send the new pg_dump or pg_restore
    SIGTERM when this process ends, even by SIGKILL, which no handler sees. The tool then
    stops writing; ``recover --operation`` reclaims what the run left behind."""
    if not sys.platform.startswith("linux"):
        return None
    import ctypes

    prctl = ctypes.CDLL(None, use_errno=True).prctl
    parent = os.getpid()

    def preexec():
        prctl(PR_SET_PDEATHSIG, int(signal.SIGTERM))
        if os.getppid() != parent:  # this process ended before the request took effect
            os._exit(1)

    return preexec


# prctl option that names the signal a child receives when its parent ends.
PR_SET_PDEATHSIG = 1
# Seconds a stopped pg_dump or pg_restore has to cancel its statement and exit.
PG_STOP_SECONDS = 5
# Every other line pg_dump/pg_restore --verbose writes starts one unit of work.
PG_NOTICES = ("warning:", "error:", "detail:", "hint:")
# How often the server's progress views are read while one item runs.
PG_PROGRESS_SECONDS = 5
# The longest items of this run, slowest first, for the result.
_SLOWEST_ITEMS = []


def _record_item(item, seconds):
    _SLOWEST_ITEMS.append([item, round(seconds, 1)])
    _SLOWEST_ITEMS.sort(key=lambda entry: -entry[1])
    del _SLOWEST_ITEMS[5:]


class ServerProgress:
    """Rows and blocks the backup's own sessions have processed in ``database``: COPY
    bytes and tuples, and index build blocks, tuples and phase (pg_stat_progress_*).
    A failed reading is retried within a finite connection outage, never counted as work."""

    QUERY = (
        "SELECT (SELECT coalesce(sum(c.bytes_processed + c.tuples_processed), 0)"
        " FROM pg_stat_progress_copy c JOIN pg_stat_activity a USING (pid)"
        " WHERE c.datname=%(db)s AND a.application_name='iirp_backup'),"
        " coalesce(sum(i.blocks_done), 0), coalesce(sum(i.tuples_done), 0),"
        " string_agg(i.phase, ',' ORDER BY i.pid),"
        " (SELECT coalesce(jsonb_agg(x), '[]'::jsonb) FROM"
        " (SELECT pid,state,wait_event_type,wait_event FROM pg_stat_activity"
        " WHERE datname=%(db)s AND application_name='iirp_backup'"
        " AND pid<>pg_backend_pid() ORDER BY pid LIMIT 5) x)"
        " FROM pg_stat_progress_create_index i JOIN pg_stat_activity a USING (pid)"
        " WHERE i.datname=%(db)s AND a.application_name='iirp_backup'")

    def __init__(self, database, restore=False):
        self.database, self.restore, self.conn, self.stack = database, restore, None, ExitStack()
        self.retry = ConnectionRetry("server_progress")

    def connect(self):
        try:
            self.conn = self.stack.enter_context(
                connection("postgres", autocommit=True, restore=self.restore))
            self.conn.execute("SET statement_timeout='5s'")
        except psycopg.Error as exc:
            self.unavailable(exc)
            if not transient_connection_error(exc):
                self.disconnect()
                raise

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *_exc):
        self.disconnect()

    def disconnect(self):
        try:
            self.stack.close()
        finally:
            self.conn = None

    def unavailable(self, exc):
        self.record_diagnostics({"error": type(exc).__name__})
        if transient_connection_error(exc):
            self.disconnect()
            self.retry.failed(exc)

    def read(self):
        if self.conn is None:
            self.connect()
        if self.conn is None:
            return None
        try:
            row = self.conn.execute(self.QUERY, {"db": self.database}).fetchone()
        except psycopg.Error as exc:
            self.unavailable(exc)
            return None
        self.retry.succeeded()
        self.record_diagnostics({"sessions": row[4]})
        return tuple(int(value) for value in row[:3]) + (row[3],)

    def record_diagnostics(self, details):
        if _OPERATION is not None:
            _OPERATION["database_activity"] = {
                **details, "observed_at": datetime.now(timezone.utc).isoformat()}
            # Waiting is evidence, never advancing work: do not touch progress.updated_at.
            _journal_write(_OPERATION)


def digest(path, stage=None):
    """SHA-256 of ``path``; with ``stage``, count every byte read."""
    h = hashlib.sha256()
    advanced = byte_progress(stage) if stage else None
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            h.update(chunk)
            if advanced:
                advanced(len(chunk))
    return h.hexdigest()


def object_path(root, entry):
    path = (root / entry["relative_path"]).resolve()
    expected = f"objects/{entry['sha256'][:2]}/{entry['sha256']}"
    if entry["relative_path"] != expected or not path.is_relative_to(root.resolve()):
        raise ValueError("备份包含无效来源对象路径。")
    return path


def pack_directory(root):
    return root / "object-pool" / "packs"


def report_damage(errors):
    """Name damaged packs and objects (``packs.PackError``) on the error output and in the
    operation journal, which a failed job's result carries: never skipped silently."""
    for error in errors:
        print(str(error), file=sys.stderr, flush=True)
    if _OPERATION is not None and errors:
        shown = _OPERATION.setdefault("damaged", [])
        shown.extend(error.record() for error in errors[:max(0, DAMAGE_SHOWN - len(shown))])
        _OPERATION["damaged_count"] = _OPERATION.get("damaged_count", 0) + len(errors)
        _journal_write(_OPERATION)


def pool_index(root):
    """sha256 -> name of the pack holding it, over the packs in ``root``'s pool; a later
    (newer) pack wins. A pack whose index is damaged is reported and its objects count as
    missing, so a new backup writes them again."""
    known, directory = {}, pack_directory(root)
    for path in sorted(directory.iterdir()) if directory.is_dir() else []:
        if path.is_symlink() or not packs.NAME.fullmatch(path.name):
            continue
        try:
            known.update(dict.fromkeys(packs.read_index(path), path.name))
        except packs.PackError as exc:
            report_damage([exc])
    return known


def pack_objects(root, entries, *, target=None, **options):
    """Yield each of ``entries`` once read and hashed in its pack in ``root``'s pool, pack by
    pack, each in file order; ``target(entry)`` is where to write it (``packs.read_objects``)."""
    by_pack = {}
    for entry in entries:
        by_pack.setdefault(entry["pack"], {})[entry["sha256"]] = entry
    for name, wanted in sorted(by_pack.items()):
        if not packs.NAME.fullmatch(name):
            raise ValueError("备份包含无效原文包名。")
        write = (lambda sha, wanted=wanted: target(wanted[sha])) if target else None
        for sha in packs.read_objects(pack_directory(root) / name, wanted, target=write, **options):
            yield wanted[sha]


def backup_objects(directory, manifest, stage, target=None, *, counted):
    """Yield each object of a backup once its content is checked, or with ``target``, once
    written to ``target(entry)``. Format 4 reads the packs in the pool beside the backup;
    earlier formats read the backup's own files (hard links into a pool of single files).
    Bytes are reported under ``counted``, the caller's per-object stage, so the stage log
    keeps one entry per step instead of two per object."""
    if manifest.get("format_version") == 4:
        yield from pack_objects(directory.parent, manifest["objects"], target=target,
                                progress=byte_progress(counted))
        return
    for entry in ordered_objects(directory, manifest["objects"], stage):
        path = object_path(directory, entry)
        if target:
            destination = target(entry)
            packs.copy_file(path, destination, bounded=False, progress=byte_progress(counted))
            shutil.copystat(path, destination)
        elif (path.is_symlink() or digest(path, counted) != entry["sha256"]
              or path.stat().st_size != entry["byte_size"]):
            raise ValueError("来源备份文件校验失败。")
        yield entry


def publish_packs(root, written):
    """Read each new pack back from the disk, hashing every object, then move it into the
    pool; returns sha256 -> pack over them. A pack that does not read back stays in
    staging, which a failure rolls back."""
    located, directory = {}, pack_directory(root)
    if not written:
        return located
    make_directories(directory)
    for path in written:
        index = packs.read_index(path)
        for number, _sha in enumerate(packs.read_objects(
                path, index, from_disk=True, progress=byte_progress("backup_pack_verified")), 1):
            progress("backup_pack_verified", number, len(index))
        path.chmod(0o400)
        share(path)
        path.replace(directory / path.name)
        located.update(dict.fromkeys(index, path.name))
    sync_directory(directory)
    return located


def backup():
    with maintenance_lock(), operation():
        recover_interrupted()
        directory = _backup()
        _prune_backups()
        # The directory stays the last line, after retention progress.
        print(directory)
        return directory


def _backup():
    runtime = settings().runtime_dir
    root = usable_backups_dir()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + _OPERATION["id"][:12]
    directory = root / stamp
    owned_directory("backup_directory", directory)
    progress("backup_capacity", force=True)
    require_capacity(0, "backup", root)
    progress("backup_snapshot", force=True)
    with connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        snapshot = conn.execute("SELECT pg_export_snapshot()").fetchone()[0]
        revision = conn.execute(
            "SELECT string_agg(version_num, ',' ORDER BY version_num) FROM alembic_version"
        ).fetchone()[0]
        rows = source_objects(conn)
        count = conn.execute("SELECT count(*) FROM job").fetchone()[0]
        policy = conn.execute(
            "SELECT sec_enabled, version FROM collection_policy WHERE id=1"
        ).fetchone()
        business_counts = {}
        strategies = []
        if conn.execute("SELECT to_regclass('batch')").fetchone()[0]:
            for table in (
                "batch",
                "request_scope",
                "transaction_event",
                "event_set",
                "analysis_request",
                "analysis_result",
            ):
                business_counts[table] = conn.execute(
                    sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
                ).fetchone()[0]
            strategies = [
                list(row)
                for row in conn.execute(
                    "SELECT key,enabled,version FROM collection_strategy ORDER BY key"
                ).fetchall()
            ]
        fingerprints = table_fingerprints(conn)
        estimated_dump = conn.execute("SELECT pg_database_size(current_database())").fetchone()[0]
        known = pool_index(root)
        missing_sizes = [size for sha, _rel, size in rows if sha not in known]
        required = temporary_bytes("backup", estimated_dump, sum(missing_sizes), len(missing_sizes))
        progress("backup_capacity", force=True)
        capacity = require_capacity(required, "一致备份", root)
        capacity.update(require_limit(required))
        pg_command(
            "pg_dump",
            make_url(settings().database_url).database,
            "--format=custom",
            "--no-owner",
            "--no-acl",
            *["--exclude-table-data=" + table for table in excluded_table_data()],
            "--snapshot",
            snapshot,
            output=directory / "database.dump",
        )
    objects = [{"sha256": sha, "relative_path": rel, "byte_size": size} for sha, rel, size in rows]
    staging = root / (".pool-staging-" + _OPERATION["id"])
    # Journal one private namespace before writing any temporary source. Keeping
    # every published object's former temporary path made each journal rewrite
    # grow with history (quadratic total I/O). Recovery still owns exactly this
    # invocation's scratch space; published immutable pool objects are preserved.
    owned_directory("pool_staging_directory", staging)
    # Objects earlier packs hold are read and hashed there first. A damaged one is reported
    # and written again from its source, never referenced.
    located, damaged = {}, []
    reused = [entry for entry in objects if entry["sha256"] in known]
    for entry in reused:
        entry["pack"] = known[entry["sha256"]]
    for number, entry in enumerate(pack_objects(
            root, reused, damaged=damaged, progress=byte_progress("backup_pool_verified")), 1):
        located[entry["sha256"]] = entry["pack"]
        progress("backup_pool_verified", number, len(reused))
    progress("backup_pool_verified", len(reused), len(reused), force=True)
    report_damage(damaged)
    # Each source file is hashed; the ones no pack holds go into this backup's new packs.
    writer = packs.PackWriter(staging, stamp, bounded=backup_location.configured(),
                              progress=byte_progress("backup_source_verified"))
    for object_number, entry in enumerate(ordered_objects(runtime, objects, "backup_source"), 1):
        sha, size = entry["sha256"], entry["byte_size"]
        source = object_path(runtime, entry)
        try:
            if sha not in located:
                require_capacity(size + 4096, "备份原文复制", root)
                located[sha] = writer.add(sha, size, source)
            elif digest(source, "backup_source_verified") != sha or source.stat().st_size != size:
                raise ValueError("source differs")
        except (FileNotFoundError, IsADirectoryError, ValueError) as exc:
            raise ValueError("源文件缺失或校验失败；备份未完成。") from exc
        progress("backup_source_verified", object_number, len(objects))
    progress("backup_source_verified", len(objects), len(objects), force=True)
    publish_packs(root, writer.close())
    for entry in objects:
        entry["pack"] = located[entry["sha256"]]
    with (directory / "database.dump").open("rb") as dump:
        os.fsync(dump.fileno())
    share(directory / "database.dump")
    staging.rmdir()
    names = sorted({entry["pack"] for entry in objects})
    manifest = {
        "format_version": 4,
        "capacity": capacity,
        "database_size_bytes": estimated_dump,
        "table_fingerprint_version": FINGERPRINT_VERSION,
        "table_fingerprints": fingerprints,
        "business_counts": business_counts,
        "strategies": strategies,
        "created_at": stamp,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "migration": revision,
        "app_version": "0.1.0",
        "database_sha256": digest(directory / "database.dump", "backup_dump_hash"),
        "job_count": count,
        "policy": list(policy) if policy else None,
        "packs": [{"name": name, "bytes": (pack_directory(root) / name).stat().st_size}
                  for name in names],
        "pool_bytes": pool_bytes(root),
        "objects": objects,
        "restore_verified_at": None,
    }
    atomic_json(directory / "manifest.json", manifest)
    return directory


# The restored files go to the runtime disk, the live database's own. Unpaced, the copy
# created about 2,000 files a second and raised the live database's IO pressure (full, over
# 60 s) past 20%; copying them and reading them back are held to these rates.
RESTORE_FILES_PER_SECOND = 400
RESTORE_BYTES_PER_SECOND = 16 * 1024**2


class Pace:
    """Sleeps so that the files and bytes counted with ``advance`` stay within ``files`` and
    ``size`` a second, from the first call on."""

    def __init__(self, files=RESTORE_FILES_PER_SECOND, size=RESTORE_BYTES_PER_SECOND):
        self.rates, self.done, self.started = (files, size), [0, 0], None

    def advance(self, size):
        if self.started is None:
            self.started = time.monotonic()
        self.done[0] += 1
        self.done[1] += size
        due = max(done / rate for done, rate in zip(self.done, self.rates))
        ahead = due - (time.monotonic() - self.started)
        if ahead > 0:
            time.sleep(ahead)


def require_restore_server():
    """Fail at once when a restore server is configured but unusable: its directory was
    missing at start (``./iirp`` then leaves restore-db out) or it does not answer. One
    attempt, no retries, and never the live server instead."""
    if not settings().restore_database_url:
        return
    directory = backup_location.restore_server_dir()
    if directory is None or not directory.is_dir():
        raise UserError("maintenance.restore_server_missing")
    try:
        with connection("postgres", autocommit=True, restore=True):
            pass
    except psycopg.OperationalError:
        raise UserError("maintenance.restore_server_unavailable") from None


def restore_verify(directory, *, discard=False):
    with maintenance_lock(), operation():
        return _restore_verify(directory, discard=discard)


def _restore_verify(directory, *, discard=False, objects_verified=False):
    """Restore into a scratch database and verify it against the manifest.

    ``objects_verified`` is set only for a backup this operation has just hashed
    and published. Its objects are then not hashed again before restoring: the
    restored copies are hashed after copying, so damage is still detected.
    """
    if (
        directory.is_symlink()
        or directory.resolve().parent != backups_dir().resolve()
    ):
        raise ValueError("仅接受本项目备份目录，恢复不会更改其他项目文件")
    directory = directory.resolve()
    for filename in ("manifest.json", "database.dump"):
        path = directory / filename
        if path.is_symlink() or not path.is_file():
            raise ValueError("备份不完整或包含符号链接；未创建恢复数据库。")
    manifest = json.loads((directory / "manifest.json").read_text())
    require_restore_server()
    if (manifest.get("format_version") not in {1, 2, 3, 4}
            or manifest.get("table_fingerprint_version", 1) not in {1, 2}):
        raise ValueError("不支持该备份格式；请使用匹配版本，不覆盖目标。")
    if digest(directory / "database.dump", "restore_dump_hash") != manifest["database_sha256"]:
        raise ValueError("数据库备份哈希错误；未创建恢复数据库。")
    if not objects_verified:
        verified = backup_objects(directory, manifest, "restore_backup",
                                  counted="restore_backup_verified")
        for number, _entry in enumerate(verified, 1):
            progress("restore_backup_verified", number, len(manifest["objects"]))
        progress("restore_backup_verified", len(manifest["objects"]), len(manifest["objects"]),
                 force=True)
    # Never accepts a target database name: cannot overwrite the live database.
    name = "iirp_v1_test_restore_" + _OPERATION["id"][:12]
    dest = settings().runtime_dir / "restores" / name
    estimate = int(
        manifest.get("database_size_bytes", (directory / "database.dump").stat().st_size * 5)
    )
    progress("restore_capacity", force=True)
    sizes = (estimate, sum(entry["byte_size"] for entry in manifest["objects"]),
             len(manifest["objects"]))
    # The restored files go to the runtime disk; the scratch databases to the restore
    # server's disk, which may be this one.
    shared = backup_location.restore_disk_shared()
    capacity = require_capacity(
        restore_bytes(*sizes, RESTORE_PARTS if shared else ("files",)), "独立恢复")
    if not shared:
        capacity["restore_server"] = require_capacity(
            restore_bytes(*sizes, ("databases",)), "独立恢复", backup_location.restore_server_dir())
    owned_directory("restore_directory", dest)
    # CREATE DATABASE can wait on checkpoint/fsync. This is private, journaled
    # scratch space, so it must not hold the source job row and block renewal.
    with publication_guard():
        pass
    progress("restore_database_create", force=True)
    with connection("postgres", autocommit=True, restore=True) as conn:
        database_entry = _track("restore_database", name, ownership="pending", server="restore")
        try:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        except psycopg.errors.DuplicateDatabase:
            # Even a random-name collision never grants ownership of that DB.
            for resource in _OPERATION["resources"]:
                if resource["kind"] == "restore_database" and resource["value"] == name:
                    resource["released"] = True
            _journal_write(_OPERATION)
            raise
        if database_entry is not None:
            oid = conn.execute("SELECT oid FROM pg_database WHERE datname=%s", (name,)).fetchone()[0]
            database_entry["ownership"] = {"database_oid": oid}
            _journal_write(_OPERATION)
    with publication_guard():
        pass
    pg_command(
        "pg_restore",
        name,
        "--no-owner",
        "--no-acl",
        "--exit-on-error",
        "--dbname",
        name,
        directory / "database.dump",
        restore=True,
    )
    def restored(entry):
        path = object_path(dest, entry)
        path.parent.mkdir(parents=True, exist_ok=True)
        require_capacity(entry["byte_size"], "恢复原文复制")
        return path

    # Straight from the packs into the restore directory: no unpacked copy in between.
    copied = backup_objects(directory, manifest, "restore_copy", restored,
                            counted="restore_objects_copied")
    pace = Pace()
    for object_number, entry in enumerate(copied, 1):
        pace.advance(entry["byte_size"])
        progress("restore_objects_copied", object_number, len(manifest["objects"]))
    progress("restore_objects_copied", len(manifest["objects"]), len(manifest["objects"]), force=True)
    durable_objects(dest, manifest["objects"])
    with connection(name, restore=True) as conn:
        # Fingerprint ranges are separate statements; read them all from one snapshot.
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        revision = conn.execute(
            "SELECT string_agg(version_num, ',' ORDER BY version_num) FROM alembic_version"
        ).fetchone()[0]
        job_count = conn.execute("SELECT count(*) FROM job").fetchone()[0]
        rows = source_objects(conn)
        if manifest.get("table_fingerprints"):
            # Recomputed the way the backup recorded them: manifests without a version, from
            # before version 2, hold version-1 fingerprints.
            restored_fingerprints = table_fingerprints(
                conn, excluded=(), version=manifest.get("table_fingerprint_version", 1))
            if not restored_facts_match(restored_fingerprints, manifest["table_fingerprints"]):
                raise ValueError("恢复库事实内容哈希与一致快照不匹配。")
        policy = conn.execute(
            "SELECT sec_enabled, version FROM collection_policy WHERE id=1"
        ).fetchone()
        if (
            revision != manifest["migration"]
            or job_count != manifest["job_count"]
            or (list(policy) if policy else None) != manifest["policy"]
        ):
            raise ValueError("恢复库的版本、任务或用户策略与快照不一致。")
        if len(rows) != len(manifest["objects"]):
            raise ValueError("恢复库来源清单数量不一致。")
        restored_objects = [{"sha256": sha, "relative_path": rel, "byte_size": size} for sha, rel, size in rows]
        pace = Pace()
        for number, entry in enumerate(ordered_objects(dest, restored_objects, "restore_verify"), 1):
            pace.advance(entry["byte_size"])
            path = object_path(dest, entry)
            if (digest(path, "restore_objects_verified") != entry["sha256"]
                    or path.stat().st_size != entry["byte_size"]):
                raise ValueError("恢复副本来源引用校验失败。")
            progress("restore_objects_verified", number, len(restored_objects))
        progress("restore_objects_verified", len(restored_objects), len(restored_objects), force=True)
        for table, expected_count in manifest.get("business_counts", {}).items():
            actual_count = conn.execute(
                sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
            ).fetchone()[0]
            if actual_count != expected_count:
                raise ValueError("恢复业务表计数与一致快照不匹配")
        if manifest.get("strategies"):
            actual_strategies = [
                list(row)
                for row in conn.execute(
                    "SELECT key,enabled,version FROM collection_strategy ORDER BY key"
                ).fetchall()
            ]
            if actual_strategies != manifest["strategies"]:
                raise ValueError("恢复来源策略与快照不匹配")
        # Restored state is readable first; then prevent accidental execution of restored jobs.
        conn.execute("UPDATE collection_policy SET sec_enabled=false, next_run_at=NULL")
        conn.execute(
            "UPDATE job SET status='CANCELLED', lease_token=NULL, lease_until=NULL WHERE status='CANCEL_REQUESTED'"
        )
        conn.execute(
            "UPDATE job SET status='PAUSED', requested_action='pause', lease_token=NULL, lease_until=NULL WHERE status IN ('QUEUED','RUNNING','RETRY_WAIT','PAUSE_REQUESTED')"
        )
        if conn.execute("SELECT to_regclass('batch')").fetchone()[0]:
            conn.execute(
                "UPDATE collection_strategy SET enabled=false,next_run_at=NULL,options=options || jsonb_build_object('user_controlled',true,'restored_paused',true)"
            )
            conn.execute("UPDATE batch SET status='CANCELLED' WHERE status='CANCEL_REQUESTED'")
            conn.execute(
                "UPDATE batch SET status='PAUSED',requested_action='pause' WHERE status IN ('QUEUED','RUNNING','RETRY_WAIT','PAUSE_REQUESTED')"
            )
            conn.execute("UPDATE batch_job SET active=false")
    report = {
        "database": name,
        "capacity": capacity,
        "runtime_directory": str(dest),
        "migration": revision,
        "job_count": job_count,
        "source_objects_verified": len(rows),
        "fact_hashes_verified": len(manifest.get("table_fingerprints", {})),
        "backup": directory.name,
        "object_bytes": sum(entry["byte_size"] for entry in manifest["objects"]),
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "safe_restore": "已核对原始策略，再关闭副本调度并暂停未完成工作；主库不变。",
    }
    atomic_json(dest / "restore-report.json", report)
    if discard:
        # Rollback of our own disposable copy is permitted after cancellation;
        # never hold the job row lock during a potentially slow database drop.
        for entry in reversed(_OPERATION["resources"]):
            if entry["kind"] in {"restore_database", "restore_directory"}:
                _remove_owned_resource(entry, _OPERATION["id"])
                entry["released"] = True
                _journal_write(_OPERATION)
        report["verification_copy_discarded"] = True
        # Only the report remains next to where the copy was.
        atomic_json(dest.with_name(dest.name + "-report.json"), report)
    manifest["restore_verified_at"] = report["verified_at"]
    manifest["restore_verification"] = report
    atomic_json(directory / "manifest.json", manifest)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def readable_backups():
    """``completed_backups``, or what keeps a backup directory from another machine unread."""
    try:
        return completed_backups()
    except PermissionError as exc:
        raise SystemExit(f"The backup directory cannot be read ({exc}). It must be readable by the "
                         "group IIRP_BACKUP_HOST_GID (deploy/.env, default 1000).") from None


def restorable(name):
    """The complete backup ``name`` (a directory in the backup directory, or its path)."""
    directory = backups_dir() / Path(name).name
    found = {path.name: path for _created, path, _summary in readable_backups()}
    if directory.name not in found or Path(name) not in (Path(directory.name), directory):
        listed = "\n  ".join(sorted(found, reverse=True)) or "(none)"
        raise SystemExit(f"No complete backup {name}. Complete backups in {backups_dir()}, newest "
                         f"first:\n  {listed}")
    return found[directory.name]


def list_backups():
    """The complete backups, newest first, with when each passed its restore check."""
    entries = readable_backups()
    for created, directory, summary in entries:
        print(f"{directory.name}  completed {created:%Y-%m-%d %H:%M} UTC, restore check "
              f"{summary.get('restore_verified_at') or 'not passed'}")
    print(f"{len(entries)} complete backups in {backups_dir()}"
          + ("; restore one with ./iirp restore NAME" if entries else ""))


def unknown_revisions(manifest):
    """The backup's migration revisions this code does not have: its web service could not start
    on that database."""
    from alembic.script import ScriptDirectory
    from alembic.util import CommandError
    from iirp.extensions import alembic_config

    script, unknown = ScriptDirectory.from_config(alembic_config()), []
    for revision in manifest["migration"].split(","):
        try:
            script.get_revision(revision)
        except CommandError:
            unknown.append(revision)
    return unknown


# Tables, views and sequences outside the server's own schemas: none in a new installation's
# database before its first start.
RELATIONS = ("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
             " WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')"
             " AND n.nspname NOT LIKE 'pg\\_%' AND c.relkind IN ('r', 'p', 'v', 'm', 'S')")


def restore(name):
    """Restore the backup ``name`` as this installation's own data: only into a database that
    holds nothing yet, so it never replaces one in use.

    The source files come first, each hashed as it is unpacked, and are flushed; the database
    follows in one transaction. A run that stops anywhere leaves the database empty, and running
    it again starts over.
    """
    with maintenance_lock(), operation():
        directory = restorable(name)
        manifest = _read_manifest(directory)
        if manifest.get("format_version") not in {1, 2, 3, 4}:
            raise SystemExit(f"{directory.name} has a format this version does not read; use the "
                             "version that made it, or a newer one.")
        if unknown := unknown_revisions(manifest):
            raise SystemExit(f"{directory.name} was made by a version with migrations this one "
                             f"does not have ({', '.join(unknown)}); check out that version, or a "
                             "newer one, first. Nothing was changed.")
        with connection() as conn:
            if conn.execute(RELATIONS).fetchone()[0]:
                raise SystemExit("This installation's database already holds data, and a restore "
                                 "never replaces it. Restore into a new installation, before its "
                                 "first ./iirp start (docs/RUNBOOK.zh-CN.md). Nothing was changed.")
        objects, runtime = manifest["objects"], settings().runtime_dir
        require_capacity(temporary_bytes(
            "backup", manifest.get("database_size_bytes", 0),
            sum(entry["byte_size"] for entry in objects), len(objects)), "restore")
        if digest(directory / "database.dump", "restore_dump_hash") != manifest["database_sha256"]:
            raise SystemExit(f"The dump of {directory.name} is damaged; restore another backup. "
                             "Nothing was changed.")

        def target(entry):
            path = object_path(runtime, entry)
            path.parent.mkdir(parents=True, exist_ok=True)
            return path

        for number, _entry in enumerate(backup_objects(
                directory, manifest, "restore_copy", target, counted="restore_objects_copied"), 1):
            progress("restore_objects_copied", number, len(objects))
        durable_objects(runtime, objects)
        database = make_url(settings().database_url).database
        pg_command("pg_restore", database, "--no-owner", "--no-acl", "--single-transaction",
                   "--exit-on-error", "--dbname", database, directory / "database.dump")
        with connection() as conn:
            restored = conn.execute("SELECT (SELECT string_agg(version_num, ',' ORDER BY version_num)"
                                    " FROM alembic_version), (SELECT count(*) FROM job),"
                                    " (SELECT count(*) FROM source_object)").fetchone()
        if restored != (manifest["migration"], manifest["job_count"], len(objects)):
            raise SystemExit("The restored database differs from the backup's manifest.")
        print(f"Restored {directory.name}: {len(objects)} source files and the database.")


def _read_manifest(directory):
    return json.loads((directory / "manifest.json").read_text())


def completed_backups(root=None):
    """Complete backups in ``root`` (default: the backup directory), newest first, as
    (completed_at, directory, manifest summary).

    Manifests are read one at a time and their object lists dropped: several
    large manifests held at once exceeded the web container's memory. Callers
    needing the objects re-read one manifest with ``_read_manifest``.
    """
    root = root or backups_dir()
    result = []
    if not root.exists():
        return result
    for directory in root.iterdir():
        if not directory.is_dir() or directory.is_symlink() or directory.name == "object-pool":
            continue
        manifest = {}
        try:
            if (directory / "manifest.json").is_symlink():
                continue
            manifest = _read_manifest(directory)
            if not isinstance(manifest, dict):
                continue
            manifest.pop("objects", None)
            created = datetime.fromisoformat(
                manifest.get("completed_at", "").replace("Z", "+00:00")
            )
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # Legacy manifests use the sortable UTC directory stamp.
            try:
                created = datetime.strptime(manifest["created_at"][:16], "%Y%m%dT%H%M%SZ").replace(
                    tzinfo=timezone.utc
                )
            except (UnboundLocalError, ValueError, KeyError, TypeError):
                continue
        if (
            created.tzinfo is None
            or created > datetime.now(timezone.utc) + timedelta(minutes=5)
            or not (directory / "database.dump").is_file()
            or (directory / "database.dump").is_symlink()
        ):
            continue
        result.append((created, directory, manifest))
    return sorted(result, reverse=True, key=lambda entry: (entry[0], entry[1].name))


def prune_backups():
    with maintenance_lock(), operation():
        return _prune_backups()


def backup_bytes(directories):
    """Bytes the given backups take together: their dumps and manifests, each pack they
    reference once, and each single file of the earlier pool once (hard-linked)."""
    total, sizes = 0, {}
    for directory in directories:
        for name in ("database.dump", "manifest.json"):
            if (directory / name).is_file():
                total += (directory / name).stat().st_size
        manifest = _read_manifest(directory)
        if manifest.get("format_version") == 4:
            sizes.update((pack["name"], pack["bytes"]) for pack in manifest["packs"])
        else:
            sizes.update((entry["sha256"], entry["byte_size"]) for entry in manifest["objects"])
    return total + sum(sizes.values())


def pool_bytes(root):
    """Bytes of every pack in ``root``'s pool, referenced or not yet deleted."""
    directory = pack_directory(root)
    return sum(path.stat().st_size for path in directory.iterdir()
               if packs.NAME.fullmatch(path.name)) if directory.is_dir() else 0


def require_limit(required):
    """A configured backup directory stays within IIRP_BACKUP_MAX_BYTES: a backup that
    would pass it fails before writing, and the health check warns well before."""
    if not backup_location.configured():
        return {}
    limit = settings().backup_max_bytes
    used = backup_bytes([directory for _created, directory, _summary in completed_backups()])
    if used + required > limit:
        raise OSError(f"备份目录预计需要 {used + required} 字节，超过上限 {limit} 字节；未删除已有备份。")
    return {"backup_bytes_before": used, "backup_max_bytes": limit}


def retained_backups(entries):
    """The newest backup and the newest KEEP_BACKUPS restore-verified backups.

    A backup published by an interrupted run is complete but unverified; it must
    never displace a verified restore point. Without enough verified backups,
    the newest unverified ones fill the KEEP_BACKUPS places.
    """
    verified = [entry for entry in entries if verified_timestamp(entry)]
    keep = {directory for _created, directory, _summary in entries[:1] + verified[:KEEP_BACKUPS]}
    for _created, directory, _summary in entries:
        if len(keep) >= KEEP_BACKUPS:
            break
        keep.add(directory)
    return keep


def within_limit(entries, keep):
    """In a configured backup directory, drop the oldest kept backups, never the newest one
    or the newest restore-verified one, until the kept ones fit IIRP_BACKUP_MAX_BYTES."""
    if not backup_location.configured():
        return keep
    verified = [entry for entry in entries if verified_timestamp(entry)]
    protected = {entry[1] for entry in entries[:1] + verified[:1]}
    for _created, directory, _summary in reversed(entries):
        try:
            if backup_bytes(keep) <= settings().backup_max_bytes:
                break
        except (OSError, ValueError, KeyError, TypeError):
            # A kept manifest became unreadable: keep what retention keeps.
            break
        if directory in keep and directory not in protected:
            keep = keep - {directory}
    return keep


def _prune_backups():
    """Delete complete backups outside ``retained_backups`` and ``within_limit``.

    A pack is deleted only once no backup references it (``prune_packs``); a single
    file of the earlier pool only once no kept backup references or links it.
    Directories without a complete manifest and dump are never deletion targets.
    Caller holds the maintenance lock.
    """
    progress("backup_retention", force=True)
    entries = completed_backups()
    keep = within_limit(entries, retained_backups(entries))
    removed = []
    pool_removed = 0
    for _created, directory, _manifest in entries:
        if directory in keep:
            continue
        if _OPERATION is None:
            # Public direct calls only report candidates; actual deletion belongs
            # to managed_backup's lock + per-invocation rollback journal.
            continue
        trash = directory.parent / (".trash-" + _OPERATION["id"]) / directory.name
        if trash.parent.is_symlink() or trash.parent.resolve() != trash.parent:
            raise ValueError("拒绝使用符号链接保留删除暂存目录")
        if trash.exists() or trash.is_symlink():
            raise FileExistsError("保留删除暂存目标已存在；不会覆盖已有目录")
        source_stat = directory.stat()
        entry = _track("retention_trash", trash.resolve(), ownership={
            "device": source_stat.st_dev, "inode": source_stat.st_ino,
        })
        if not trash.parent.exists():
            trash.parent.mkdir()
            share(trash.parent)
        with publication_guard():
            if trash.exists() or trash.is_symlink():
                raise FileExistsError("保留删除暂存目标已存在；不会覆盖已有目录")
            directory.replace(trash)
        _remove_owned_resource(entry, _OPERATION["id"])
        entry["released"] = True
        _journal_write(_OPERATION)
        with suppress(OSError):
            trash.parent.rmdir()  # This run's own, empty again.
        removed.append(directory.name)
    packs_removed = prune_packs(backups_dir()) if _OPERATION is not None else 0
    # Remove only pool objects no completed backup references. A still-linked
    # orphan is kept; pool cleanup never touches runtime/objects or restores.
    referenced = set()
    try:
        for directory in keep:
            referenced.update(entry["sha256"] for entry in _read_manifest(directory).get("objects", []))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        # A kept manifest became unreadable: keep every pool object this time.
        return {"removed": removed, "kept": sorted(directory.name for directory in keep),
                "pool_removed": pool_removed, "packs_removed": packs_removed}
    pool = backups_dir() / "object-pool" / "objects"
    for number, obj in enumerate(pool.glob("*/*") if pool.exists() else [], 1):
        progress("backup_retention", number)
        # Name first: kept objects are almost the whole pool, and a cold stat of
        # each one is a random disk read.
        if (
            _OPERATION is None
            or obj.name in referenced
            or obj.is_symlink()
            or not obj.is_file()
            or obj.stat().st_nlink > 1
        ):
            continue
        if len(obj.name) == 64 and all(char in "0123456789abcdef" for char in obj.name):
            with publication_guard():
                obj.unlink()
            flushed(obj)
            pool_removed += 1
    return {"removed": removed, "kept": sorted(directory.name for directory in keep),
            "pool_removed": pool_removed, "packs_removed": packs_removed}


def pack_references(root):
    """Pack name -> how many manifests in ``root`` name it, read just before packs are
    deleted. Every directory with a manifest counts, complete or not; None when one cannot
    be read, as then no pack is known to be unreferenced."""
    counts = {}
    for directory in sorted(root.iterdir()):
        if (directory.name == "object-pool" or directory.is_symlink() or not directory.is_dir()
                or not (directory / "manifest.json").exists()):
            continue
        try:
            names = {pack["name"] for pack in _read_manifest(directory).get("packs", [])}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None
        for name in names:
            counts[name] = counts.get(name, 0) + 1
    return counts


def prune_packs(root):
    """Delete up to PACK_REMOVALS packs in ``root``'s pool that no manifest references, each
    counted against the flush budget; the rest wait for the next run."""
    directory, counts, removed = pack_directory(root), pack_references(root), 0
    for path in sorted(directory.iterdir()) if counts is not None and directory.is_dir() else []:
        if removed >= PACK_REMOVALS:
            break
        if path.is_symlink() or not packs.NAME.fullmatch(path.name) or counts.get(path.name):
            continue
        with publication_guard():
            path.unlink()
        flushed(path)
        removed += 1
        progress("backup_packs_removed", removed)
    return removed


def verified_timestamp(entry):
    created, _directory, manifest = entry
    try:
        stamp = datetime.fromisoformat(manifest["restore_verified_at"].replace("Z", "+00:00"))
        if (
            stamp.tzinfo is None
            or stamp < created
            or stamp > datetime.now(timezone.utc) + timedelta(minutes=5)
        ):
            return None
        return stamp
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def backup_integrity(entry):
    _created, directory, _summary = entry
    try:
        manifest = _read_manifest(directory)
        if (digest(directory / "database.dump", "existing_backup_hash")
                != manifest["database_sha256"]):
            return False
        for number, _obj in enumerate(backup_objects(
                directory, manifest, "existing_backup", counted="existing_backup_verified"), 1):
            progress("existing_backup_verified", number, len(manifest["objects"]))
        return True
    except InterruptedError:
        # Progress checks carry lease/control failures. They must stop the run,
        # never be mistaken for an unreadable historical backup and skipped.
        raise
    except packs.PackError as exc:
        # This run then checks its own backup by restoring it; the damage is named.
        report_damage([exc])
        return False
    except (OSError, TypeError, KeyError, ValueError):
        return False


def _disk_digest(path):
    """Hash what the disk holds: drop cached pages (clean after syncfs) before reading."""
    with path.open("rb") as stream:
        if hasattr(os, "posix_fadvise"):
            os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        h = hashlib.sha256()
        advanced = byte_progress("move_dump_hash")
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
            advanced(len(chunk))
    return h.hexdigest()


def bounded(path):
    """Writes at ``path`` go to the configured backup directory: kept within the flush budget
    (``packs.Output``). The runtime disk is forced to disk only to publish."""
    return backup_location.configured() and path.is_relative_to(backups_dir())


def _copy_file(source, target):
    """Copy in order through a partial file that takes ``target``'s name once complete."""
    partial = target.with_name(target.name + ".partial")
    try:
        partial.unlink(missing_ok=True)
        packs.copy_file(source, partial, bounded=bounded(target),
                        progress=byte_progress("move_copy"))
        share(partial)
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def _wanted(entries):
    """sha256 -> (backup number in ``entries``, byte_size, relative_path, pack or None) over
    every object of ``entries``; one manifest is read at a time."""
    wanted = {}
    for number, (_created, directory, _summary) in enumerate(entries):
        for entry in _read_manifest(directory)["objects"]:
            wanted.setdefault(entry["sha256"], (number, entry["byte_size"],
                                                entry["relative_path"], entry.get("pack")))
    return wanted


def _move_objects(entries, source, target, staging, wanted):
    """Put every object in ``wanted`` into packs in ``target``'s pool; returns sha256 -> pack.
    Packs already there (an earlier attempt's) are read from disk and reused; a damaged one
    is reported and its objects are packed again. Single files of the earlier format are
    packed; packs are copied whole. Each new pack is read back from disk before it is used."""
    known, located, damaged = pool_index(target), {}, []
    reused = [{"sha256": sha, "pack": known[sha]} for sha in wanted if sha in known]
    for number, entry in enumerate(pack_objects(
            target, reused, damaged=damaged, from_disk=True,
            progress=byte_progress("move_reused")),
                                   1):
        located[entry["sha256"]] = entry["pack"]
        progress("move_reused", number, len(reused))
    report_damage(damaged)
    copies = sorted({pack for sha, (*_rest, pack) in wanted.items() if pack and sha not in located})
    written = []
    for number, name in enumerate(copies, 1):
        if not packs.NAME.fullmatch(name):
            raise ValueError("备份包含无效原文包名。")
        packs.copy_file(pack_directory(source) / name, staging / name, bounded=bounded(staging),
                        progress=byte_progress("move_packs_copied"))
        written.append(staging / name)
        progress("move_packs_copied", number, len(copies))
    stem = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + _OPERATION["id"][:12]
    writer = packs.PackWriter(staging, stem, bounded=bounded(staging),
                              progress=byte_progress("move_packed"))
    single = {}
    for sha, (backup, size, relative, pack) in wanted.items():
        if sha not in located and not pack:
            single.setdefault(backup, []).append(
                {"sha256": sha, "relative_path": relative, "byte_size": size})
    number = 0
    for backup, objects in sorted(single.items()):
        directory = entries[backup][1]
        # Single files are read in their order on the disk, as a backup reads its sources.
        for entry in ordered_objects(directory, objects, "move_source"):
            try:
                located[entry["sha256"]] = writer.add(entry["sha256"], entry["byte_size"],
                                                      object_path(directory, entry))
            except (FileNotFoundError, ValueError) as exc:
                raise ValueError(f"{entry['relative_path']} of {directory.name} differs from "
                                 "its manifest; the originals are unchanged") from exc
            number += 1
            progress("move_packed", number, sum(map(len, single.values())))
    published = publish_packs(target, written + writer.close())
    return {sha: located.get(sha) or published[sha] for sha in wanted}


def _manifest_format(directory):
    try:
        return _read_manifest(directory).get("format_version")
    except (OSError, ValueError, AttributeError):
        return None


def _prefixed_files(objects):
    """Files in ``objects/<prefix>/``, the earlier format's layout; never through a link."""
    if objects.is_symlink() or not objects.is_dir():
        return
    for prefix in sorted(objects.iterdir()):
        if not prefix.is_symlink() and prefix.is_dir():
            yield from (path for path in sorted(prefix.iterdir())
                        if path.is_file() and not path.is_symlink())


def _remove_empty(objects, *parents):
    for path in [*(sorted(objects.iterdir()) if objects.is_dir() else []), objects, *parents]:
        try:
            path.rmdir()
        except OSError:
            pass


def _remove_leftovers(target, names, wanted):
    """Delete what an interrupted move of the earlier format left in ``target``. In each
    directory named after a backup being moved that holds no format-4 manifest: its manifest
    first (no longer a backup then), the object files the moved manifests name, and partial
    copies; a whole dump stays for ``_move_copy`` to check and reuse. In the pool: the single
    files those manifests name once nothing links them, and partial copies. Nothing else is
    touched; returns how many files were deleted."""
    removed = []

    def remove(path):
        path.unlink()
        flushed(path)
        removed.append(path)
        progress("move_leftovers_removed", len(removed))

    for name in names:
        directory = target / name
        if directory.is_symlink() or not directory.is_dir() or _manifest_format(directory) == 4:
            continue
        for path in (directory / file for file in ("manifest.json", "manifest.json.partial")):
            if path.is_file() and not path.is_symlink():
                remove(path)
        for path in _prefixed_files(directory / "objects"):
            if path.name in wanted:
                remove(path)
        if (directory / "database.dump.partial").is_file():
            remove(directory / "database.dump.partial")
        _remove_empty(directory / "objects", directory)
    pool = target / "object-pool" / "objects"
    for path in _prefixed_files(pool):
        sha = path.name.removesuffix(".partial")
        if sha in wanted and (sha != path.name or path.stat().st_nlink == 1):
            remove(path)
    _remove_empty(pool)
    return len(removed)


def _move_copy(directory, target, located):
    """Copy one backup's dump into ``target`` and hash it from disk, then publish its
    manifest naming the packs in ``target`` that hold its objects (format 4). The manifest
    goes last: until then ``target`` holds no complete backup of it."""
    manifest = _read_manifest(directory)
    dest = target / directory.name
    dump = dest / "database.dump"
    make_directories(dest)
    if not dump.is_file() or dump.stat().st_size != (directory / "database.dump").stat().st_size:
        _copy_file(directory / "database.dump", dump)
    if _disk_digest(dump) != manifest["database_sha256"]:
        dump.unlink()
        raise ValueError(f"the copied dump of {directory.name} differs; the originals are unchanged")
    for entry in manifest["objects"]:
        entry["pack"] = located[entry["sha256"]]
    names = sorted({entry["pack"] for entry in manifest["objects"]})
    manifest.update(format_version=4, pool_bytes=pool_bytes(target), packs=[
        {"name": name, "bytes": (pack_directory(target) / name).stat().st_size} for name in names])
    atomic_json(dest / "manifest.json", manifest)


def _move_remove(directory, pool):
    """Delete a moved backup's own files: those its manifest lists, its dump and manifest,
    and pool files no other backup links; directories only once empty. A format-4 backup's
    objects are in packs, deleted once no backup references them (``prune_packs``)."""
    manifest = _read_manifest(directory)
    objects = manifest["objects"] if manifest.get("format_version") != 4 else []
    for entry in objects:
        object_path(directory, entry).unlink(missing_ok=True)
        flushed(directory)
    for name in ("database.dump", "manifest.json"):
        (directory / name).unlink(missing_ok=True)
    prefixes = {entry["sha256"][:2] for entry in objects}
    for entry in objects:
        pooled = object_path(pool, entry)
        if pooled.is_file() and not pooled.is_symlink() and pooled.stat().st_nlink == 1:
            pooled.unlink()
            flushed(pooled)
    for path in ([directory / "objects" / prefix for prefix in prefixes] + [directory / "objects", directory]
                 + [pool / "objects" / prefix for prefix in prefixes] + [pool / "objects"]):
        try:
            path.rmdir()
        except OSError:
            pass


def move_backups(back=False):
    """Move the complete backups in runtime/backups to the configured backup directory, or
    back with ``back``, their objects in packs there (format 4). Every object is hashed from
    the target disk; the originals are deleted only after all of them matched, so a failure
    leaves them as they were, and a rerun reuses the packs already written. Without a time
    limit: a first move writes every source file once."""
    if not backup_location.configured():
        raise ValueError("IIRP_BACKUP_DIR is not set; there is nowhere to move backups")
    backup_location.require_usable()
    volume = settings().runtime_dir / "backups"
    source, target = (backups_dir(), volume) if back else (volume, backups_dir())
    target.mkdir(exist_ok=True)
    entries = completed_backups(source)
    if entries:
        required = backup_bytes([entry[1] for entry in entries])
        require_capacity(required, "备份搬迁", target)
        if not back:
            require_limit(required)
    with operation():
        wanted = _wanted(entries)
        leftovers = _remove_leftovers(target, [entry[1].name for entry in entries], wanted)
        staging = target / (".pool-staging-" + _OPERATION["id"])
        owned_directory("pool_staging_directory", staging)
        located = _move_objects(entries, source, target, staging, wanted)
        del wanted
        for _created, directory, _summary in reversed(entries):
            _move_copy(directory, target, located)
        staging.rmdir()
        for _created, directory, _summary in entries:
            _move_remove(directory, source / "object-pool")
        prune_packs(source)
        _remove_empty(pack_directory(source), source / "object-pool")
    return {"from": str(source), "to": str(target), "moved": [entry[1].name for entry in entries],
            "leftovers_removed": leftovers}


def managed_backup():
    _STAGE_LOG.clear()
    _SLOWEST_ITEMS.clear()
    # Failed at once behind a short source expiry, a weekly backup would be a week late.
    with maintenance_lock(SCHEDULED_WAIT_SECONDS if MANAGED_JOB else 0), operation():
        usable_backups_dir()
        recover_interrupted()
        entries = completed_backups()
        candidates = sorted(
            [(stamp, entry) for entry in entries if (stamp := verified_timestamp(entry))],
            key=lambda pair: pair[0], reverse=True,
        )
        # Only a verified backup newer than six days can skip this run's restore
        # check, so older ones are not hashed: the outcome would be the same.
        threshold = datetime.now(timezone.utc) - timedelta(days=6)
        verified = True
        for stamp, entry in candidates:
            if stamp <= threshold:
                break
            if backup_integrity(entry):
                verified = False
                break
        directory = _backup()
        if verified:
            _restore_verify(directory, discard=True, objects_verified=True)
        retention = _prune_backups()
        manifest = json.loads((directory / "manifest.json").read_text())
        return {
            "backup_path": str(directory),
            "completed_at": manifest["completed_at"],
            "restore_verified_at": manifest["restore_verified_at"],
            "verified": verified,
            "retention": retention,
            "stage_seconds": stage_seconds(),
            "slowest_items": _SLOWEST_ITEMS,
            "damaged": _OPERATION.get("damaged", []),
        }


def stopped(_signum, _frame):
    raise InterruptedError("父进程已请求停止维护")


# Signals that stop a command-line run; it exits with 128 + the signal number.
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


class Stopped(BaseException):
    """A command-line run received one of STOP_SIGNALS. Not an ``OSError``: handlers of
    unreadable files never take it for one. ``pg_command`` stops its tool and
    ``operation()`` rolls the run back, as for a stopped managed run."""

    def __init__(self, signum):
        super().__init__(signum)
        self.signum = signum


def stop_on_signals():
    def stop(signum, _frame):
        # The rollback runs to its end: further stop signals are ignored meanwhile.
        for number in STOP_SIGNALS:
            signal.signal(number, signal.SIG_IGN)
        raise Stopped(signum)

    for number in STOP_SIGNALS:
        signal.signal(number, stop)


def background_file_io():
    """Prefer interactive work during source hashing/copying on a shared disk.

    This affects this maintenance process and its children, not the PostgreSQL
    server or application workers. Query planning remains independently bounded.
    """
    if sys.platform.startswith("linux"):
        executable = shutil.which("ionice")
        if executable:
            try:
                subprocess.run([executable, "-c", "3", "-p", str(os.getpid())],
                               capture_output=True, check=False, timeout=3)
            except subprocess.TimeoutExpired:
                # A loaded host may not start ionice in time; the run itself, a rollback
                # included, goes on at the normal I/O class. The line reaches the command
                # line, or a managed run's child-error.log if the run fails.
                print("ionice did not start within 3 s; file I/O stays best-effort",
                      file=sys.stderr, flush=True)
        try:
            os.nice(5)
        except OSError:
            pass


if __name__ == "__main__":
    background_file_io()
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["create", "verify", "managed", "recover", "move",
                                            "restore"])
    parser.add_argument("--back", action="store_true", help="move: to runtime/backups")
    parser.add_argument("directory", nargs="?", type=Path)
    parser.add_argument("--job", help=argparse.SUPPRESS)
    parser.add_argument("--operation", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.job:
        MANAGED_JOB = json.loads(args.job)
        signal.signal(signal.SIGTERM, stopped)
        from iirp.storage.maintenance import parent_watchdog

        parent_watchdog({**MANAGED_JOB, "operation_id": args.operation})
    elif args.command in {"create", "verify", "managed", "move", "restore"}:
        # Stopping a command-line run stops its pg_dump or pg_restore and rolls back what
        # the run created, as stopping a managed run does.
        stop_on_signals()
    OPERATION_ID = args.operation
    if args.command == "recover":
        recovered = recover_operation(args.operation)
        print(json.dumps(recovered, ensure_ascii=False))
        raise SystemExit(1 if recovered.get("failures") else 0)
    try:
        if args.command == "create":
            backup()
        elif args.command == "managed":
            print(json.dumps(managed_backup(), ensure_ascii=False))
        elif args.command == "move":
            # Stopping it rolls back its staged packs; the originals stay.
            with maintenance_lock():
                print(json.dumps(move_backups(back=args.back), ensure_ascii=False))
        elif args.command == "restore":
            restore(str(args.directory)) if args.directory else list_backups()
        elif args.directory:
            # The restored copy (all sources + database) is discarded after a passing
            # verification; a failure rolls it back. The report is kept in the manifest.
            restore_verify(args.directory, discard=True)
        else:
            parser.error("verify 需要指定本项目备份目录。")
    except Stopped as stop:
        raise SystemExit(128 + stop.signum) from None
