"""Where backups are kept, and whether that place can take a backup now.

``IIRP_BACKUP_DIR`` (``deploy/.env``: ``IIRP_BACKUP_HOST_DIR``, bind-mounted by
``deploy/compose.backup-dir.yaml``) keeps every backup, its dumps and its object pool,
on another disk than the database and the source files. Nothing falls back to the
primary disk: while the directory is missing, read-only or on the same disk as the
runtime directory, backups fail and the health check raises ``backup_location``.
Unset, backups stay in ``runtime_dir/backups`` and none of this applies.
"""

import os
from pathlib import Path

from iirp.config import settings

# Why the configured directory cannot take a backup; each has its own health message.
PROBLEMS = ("missing", "same_disk", "read_only")
# Share of IIRP_BACKUP_MAX_BYTES above which the health check warns.
NEAR_LIMIT = 0.9


class BackupLocationError(OSError):
    """The configured backup directory cannot take a backup; ``reason`` is one of PROBLEMS."""

    def __init__(self, reason):
        super().__init__(f"backup directory unusable: {reason}")
        self.reason = reason


def configured() -> bool:
    """Backups live in their own directory (another disk), not in the runtime directory."""
    return bool(settings().backup_dir)


def disk_id(path) -> int:
    return path.stat().st_dev


def problem() -> str | None:
    """Why the configured backup directory cannot take a backup now; None when it can.

    A bind mount whose host directory was missing when the container started is an
    empty directory Docker created on the primary disk (owned by root): the same-disk
    check comes first, as that directory is also not writable.
    """
    if not configured():
        return None
    config = settings()
    root = config.backups_dir
    try:
        if not root.is_dir():
            return "missing"
        if disk_id(root) == disk_id(config.runtime_dir):
            return "same_disk"
        if os.statvfs(root).f_flag & os.ST_RDONLY or not os.access(root, os.W_OK | os.X_OK):
            return "read_only"
    except OSError:
        return "missing"
    return None


def restore_server_dir():
    """Where the restore server keeps its data (``IIRP_RESTORE_SERVER_DIR``), or None."""
    return Path(settings().restore_server_dir) if settings().restore_server_dir else None


def restore_disk_shared() -> bool:
    """The restore check's scratch databases take their space on the runtime directory's
    disk: no restore server of its own is configured, or its data is on that disk. The
    restored files always go to the runtime directory."""
    directory = restore_server_dir()
    if directory is None:
        return True
    try:
        return disk_id(directory) == disk_id(settings().runtime_dir)
    except OSError:
        return True


def require_usable():
    """Raise BackupLocationError while the configured backup directory cannot take a backup."""
    reason = problem()
    if reason:
        raise BackupLocationError(reason)
