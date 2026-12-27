"""Counts of database incidents for the system health check, kept outside the database.

Lock timeouts (SQLSTATE 55P03) and statement timeouts (57014) raised through the shared
engine, and a worker losing its singleton ownership, are appended as one line holding the
epoch second to a file per kind under ``runtime/logs/incidents``, which web and worker share.
They happen exactly when the database is slow or unreachable, so the database cannot hold
them, and the worker event log rotates too fast under such a burst to count from.

A file past ``MAX_BYTES`` (about 23,000 lines) becomes ``<kind>.log.1``, replacing the older
copy. A count is exact while the two files reach back over its window, else a lower bound.
"""

import fcntl
import os
import time

from iirp.config import settings

MAX_BYTES = 256 * 1024
# Incident kind → the window its health count covers, in hours.
WINDOWS = {"lock_timeouts": 24, "statement_timeouts": 24, "ownership_losses": 7 * 24}


def _path(kind):
    return settings().runtime_dir / "logs" / "incidents" / f"{kind}.log"


def record(kind, at=None):
    """Append one incident. Never raises: callers are already handling a failure."""
    try:
        path = _path(kind)
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            # One short appended write: lines of concurrent writers never interleave.
            os.write(descriptor, f"{int(time.time() if at is None else at)}\n".encode())
            if os.fstat(descriptor).st_size > MAX_BYTES:
                _rotate(descriptor, path)
        finally:
            os.close(descriptor)
    except OSError:
        pass


def _rotate(descriptor, path):
    """One writer moves the full file aside; a writer still holding a moved file skips it."""
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    if os.path.samestat(os.fstat(descriptor), os.stat(path)):
        os.replace(path, path.with_name(path.name + ".1"))


def count(kind, at=None):
    """Incidents of ``kind`` in its window, and whether the files reach back over all of it."""
    at = time.time() if at is None else at
    cutoff = at - WINDOWS[kind] * 3600
    path = _path(kind)
    older = path.with_name(path.name + ".1")
    total, oldest = 0, None
    for source in (older, path):
        try:
            lines = source.read_bytes().split()
        except FileNotFoundError:
            continue
        for line in lines:
            try:
                stamp = int(line)
            except ValueError:
                continue
            oldest = stamp if oldest is None else min(oldest, stamp)
            total += cutoff < stamp <= at
    complete = not older.exists() or (oldest is not None and oldest <= cutoff)
    return {"kind": kind, "count": total, "hours": WINDOWS[kind], "complete": complete}
