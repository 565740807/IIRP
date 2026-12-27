"""Who holds a request scope when a job completion waits for it.

Planning and job completions both lock request scopes. Each names its
transaction in ``application_name`` (reset at commit or rollback), so a
completion that times out on a scope can tell from the row's locking
transaction whether planning, another completion or something else holds it.
"""
import logging
import time
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from iirp.db import LOCK_TIMEOUT, busy_statement, session

# The lock timeout is 500 ms. A wait of 200 ms is close to it; a hold of one
# second outlasts the timeout of every completion queued behind it.
SLOW_WAIT_SECONDS = 0.2
SLOW_HOLD_SECONDS = 1.0

PREFIX = "iirp:"

# A row locked by one transaction carries its id in xmax, and that transaction
# holds the exclusive lock on its own id. One holder of many scopes is listed once
# with the number of rows. A holder that ended before this query, or a row shared
# by several lockers (xmax is then a multixact id), leaves no running holder to
# find and is reported as unknown.
HOLDERS = text("""
SELECT a.application_name, extract(epoch FROM clock_timestamp() - a.xact_start), count(*)
FROM batch_job bj
JOIN request_scope r ON r.id = bj.scope_id
JOIN pg_locks l ON l.locktype = 'transactionid' AND l.transactionid = r.xmax
    AND l.mode = 'ExclusiveLock' AND l.granted
JOIN pg_stat_activity a ON a.pid = l.pid
WHERE bj.job_id = :job AND bj.active
GROUP BY a.pid, a.application_name, a.xact_start
ORDER BY 2 DESC
""")
SHOWN_HOLDERS = 5


class ScopeBusy(Exception):
    """A scope's planning needs an advisory lock another transaction holds.

    Planning holds the scope row; it does not wait for the lock behind it. The
    scope's transaction rolls back and a later planning round plans it.
    """


def try_advisory(s, value):
    """Take ``batches.advisory``'s lock for ``value`` without waiting, else raise ``ScopeBusy``."""
    from iirp.market.yahoo import digest
    key = int(digest(value)[:15], 16)
    if not s.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": key}):
        raise ScopeBusy(value)


def mark(s, role, detail):
    """Name the current transaction, e.g. ``iirp:plan:<batch>`` or ``iirp:commit:<kind>``."""
    s.execute(text("SELECT set_config('application_name', :name, true)"),
              {"name": f"{PREFIX}{role}:{detail}"[:63]})


def holders(job_id):
    """Read the scope holders on a fresh connection; see ``describe``."""
    try:
        with session() as s:
            # Bounded well below the connection's statement timeout: the lane
            # waits for this line before it retries the job.
            s.execute(text("SET LOCAL statement_timeout = '1s'"))
            rows = s.execute(HOLDERS, {"job": job_id}).all()
    except Exception:  # A diagnostic never replaces the timeout being reported.
        return "unavailable"
    return describe(rows)


def describe(rows):
    """``plan:<batch>/2.31s×1,commit:<kind>/0.84s×3``, oldest first, at most five and ``+N``.

    Each holder shows its transaction age and how many of the job's scopes it holds;
    a session keeps its route or job name (``web:/api/v1/…``, ``job:<kind>``) and
    ``other`` is a session outside IIRP.
    """
    names = [f"{name[len(PREFIX):] if (name or '').startswith(PREFIX) else 'other'}"
             f"/{float(age or 0):.2f}s×{count}" for name, age, count in rows]
    more = [f"+{len(names) - SHOWN_HOLDERS}"] if len(names) > SHOWN_HOLDERS else []
    return ",".join(names[:SHOWN_HOLDERS] + more) or "unknown"


class Trace:
    started = acquired = None

    def waiting(self):
        self.started = time.monotonic()

    def locked(self, scopes):
        """Start the hold once scopes are locked; a write with none is not traced."""
        if scopes:
            self.acquired = time.monotonic()
        else:
            self.started = None


@contextmanager
def traced(job):
    """Log a scope lock timeout with its holders, or a slow wait or hold, in one line.

    Enter it outside the session so the hold includes the commit and the
    holders are read on a fresh connection after the failed one rolled back.
    """
    trace = Trace()
    try:
        yield trace
    except DBAPIError as exc:
        state = getattr(exc.orig, "sqlstate", None)
        if trace.started is not None and trace.acquired is None and state == LOCK_TIMEOUT:
            logging.warning("scope lock timeout job=%s kind=%s wait=%.2fs statement=%s holders=%s",
                            job.id, job.kind, time.monotonic() - trace.started,
                            busy_statement(exc), holders(job.id))
        raise
    finally:
        if trace.acquired is not None:
            wait = trace.acquired - trace.started
            hold = time.monotonic() - trace.acquired
            if wait >= SLOW_WAIT_SECONDS or hold >= SLOW_HOLD_SECONDS:
                logging.warning("scope lock slow job=%s kind=%s wait=%.2fs hold=%.2fs",
                                job.id, job.kind, wait, hold)
