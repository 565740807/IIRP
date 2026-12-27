"""Database errors a job waits out instead of failing.

A statement cancelled by the 5 s statement timeout or the 0.5 s lock timeout, a serialization
failure or deadlock, or a dropped connection says the database was busy (a slow disk, a long
checkpoint), not that the work is wrong; the same work usually succeeds minutes later. A job
handler that owns its errors (an optional feature's direct handler) ends such a run with
``wait_or_fail``: the job waits in RETRY_WAIT and continues from its last committed checkpoint
when claimed again. Timeouts stay as they are; only the job's next attempt is put off.

Waits grow (``WAITS``, with up to a fifth added at random so jobs that failed together do not
come back together), so retries during a long stretch of disk contention stay few; the error
after the last wait at the same point (the same done count) fails the job with
``job.interrupted`` as before, and its feature's own delay after a failure applies. The count
lives in the job's checkpoint (``RETRY``, kept like the queue's other entries); progress
starts it again, and an explicit retry or resume clears it. A manual request for the same work
while it waits makes it due at once (``queue.enqueue``), keeping the count. Like Celery's
``autoretry_for`` with ``retry_backoff`` and ``max_retries``, or Dramatiq's Retries middleware.

An idle-window participant gives its lease back before it waits, so the other participants go on
meanwhile; claimed again, it asks for the lease under the window's usual rules
(``lease_again``) and, refused, waits for its turn in RETRY_WAIT, still the same job with its
checkpoint and its count, instead of ending and starting over.

Any other error fails the job at once, as before.
"""

import logging
import random

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from iirp.db import session, statement_head
from iirp.jobs.queue import DB_RETRY as RETRY
from iirp.jobs.queue import fenced
from iirp.messages import msg
from iirp.models import Job, now

# Seconds to wait before the first, second and third retry at the same point.
WAITS = (120, 600, 1800)
JITTER = 0.2
# Lock timeout, serialization failure, deadlock, and the server shutting down or not yet
# accepting connections; and the statement timeout (57014 also covers a cancel by hand, which
# is not retried).
STATES = {"55P03", "40001", "40P01", "57P01", "57P02", "57P03"}
TIMEOUT = "57014"
# The least wait before an idle-window participant asks for the lease again.
LEASE_POLL = 60


def passing(exc) -> bool:
    """Whether ``exc`` is a database error that passes: a timeout, a conflict between
    transactions, or a lost connection (SQLSTATE class 08, or one SQLAlchemy invalidated)."""
    if not isinstance(exc, DBAPIError):
        return False
    state = getattr(exc.orig, "sqlstate", None) or ""
    if state == TIMEOUT:
        return "statement timeout" in str(exc.orig)
    return exc.connection_invalidated or state in STATES or state.startswith("08")


def resumed(job) -> bool:
    """Whether ``job`` was claimed again after waiting out a database error."""
    return RETRY in (job.checkpoint or {})


def lease_again(job, key) -> str | None:
    """For the job of idle-window participant ``key`` claimed again after a database error (it
    gave the lease back while it waited): the lease's token when it may go on now; else None,
    with the job put back in RETRY_WAIT for its turn (the claim's own wait, at least
    ``LEASE_POLL``), its checkpoint and count kept."""
    from iirp.jobs import idle

    with session() as s, s.begin():
        at = now()
        claim = idle.claim(s, key, blocked=idle.rules(s, at, idle.busy(s, job.id)), at=at)
    if claim.token:
        return claim.token
    logging.info("job waits for the idle window id=%s kind=%s reason=%s seconds=%.0f",
                 job.id, job.kind, claim.reason, claim.wait)
    fenced(job, lock_links=False, status="RETRY_WAIT", error=msg("job.idle_wait"),
           retry_seconds=max(LEASE_POLL, round(claim.wait)))
    return None


def wait_or_fail(job, exc) -> bool:
    """End the run of ``job`` that raised ``exc``: True when it waits to be retried. False when
    it failed, or when a pause or cancel requested meanwhile took effect instead (or the lease
    was lost: then nothing is written)."""
    count = None
    if passing(exc):
        with session() as s:
            done, checkpoint = s.execute(select(Job.progress_done, Job.checkpoint)
                                         .where(Job.id == job.id)).one()
        last = (checkpoint or {}).get(RETRY) or {}
        count = last.get("count", 0) + 1 if last.get("done") == done else 1
    if count is None or count > len(WAITS):
        if count is not None:
            logging.warning("job failed after database errors id=%s kind=%s tries=%s statement=%s",
                            job.id, job.kind, count, statement_head(exc))
        fenced(job, status="FAILED", error=msg("job.interrupted", error=type(exc).__name__))
        return False
    wait = round(WAITS[count - 1] * (1 + random.uniform(0, JITTER)))
    head = statement_head(exc)

    def record(s, current):
        current.checkpoint = {**(current.checkpoint or {}),
                              RETRY: {"count": count, "done": done, "statement": head}}

    logging.warning("job waits after a database error id=%s kind=%s retry=%s/%s seconds=%s "
                    "statement=%s", job.id, job.kind, count, len(WAITS), wait, head)
    return fenced(job, business_write=record, lock_links=False, status="RETRY_WAIT",
                  error=msg("job.database_wait", attempt=count, limit=len(WAITS)),
                  retry_seconds=wait)
