"""Filing documents that failed on SEC server errors are fetched again the same day.

SEC sometimes answers 5xx or drops connections for an hour or more. A document job spends
its three attempts within a few minutes, so such an outage leaves it FAILED with nothing
to fetch it later. The SEC schedule puts that same job back in the queue ``RETRY_AFTER``
after its failure, with three new attempts through the shared SEC rate limit. An outage during
the weekly check fails documents by the hundred, and every kind of job shares one bounded queue
(``jobs.queue.enqueue``): only ``PLACES`` documents may wait at once, as when the planner queues
them, and the rest are put back as those finish, so other jobs keep a place.
A failure on a 4xx answer stays failed: the source answered that the document is not there.
"""

from datetime import timedelta

from sqlalchemy import func, select

from iirp.models import ACTIVE, Job

# The waits after a failure before the first and the second retry: past a short outage,
# then past a long one. A job is put back at most this many times, so one document gets
# at most six more attempts, all within a day of its first failure.
RETRY_AFTER = (timedelta(minutes=30), timedelta(hours=3))
# Only failures this recent are put back; older ones stay for a manual retry.
RETRY_WINDOW = timedelta(hours=24)
# Documents active at once with those put back (the planner's own limit for its work).
PLACES = 32
# Job checkpoint keys: whether the final attempt failed on a server error, and when the
# job was put back.
SERVER_ERROR = "sec_server_error"
RETRIES = "sec_server_retries"


def server_error_mark(job, response):
    """The checkpoint a ``sec_document`` job ends FAILED with, else None for other kinds."""
    if job.kind != "sec_document":
        return None
    return {**(job.checkpoint or {}), SERVER_ERROR: bool(response.get("server_error"))}


def retry_server_errors(s, current):
    """Put back documents that failed on server errors and have waited long enough, the
    earliest failures first, while fewer than ``PLACES`` documents are active.

    Reads the recent failures through ``ix_job_kind_status_finished``. A job whose key
    already has an active equivalent is left alone.
    """
    from iirp.jobs.signals import signal_job

    failed = s.scalars(select(Job).where(
        Job.kind == "sec_document", Job.status == "FAILED",
        Job.finished_at > current - RETRY_WINDOW, Job.requested_action.is_(None),
    ).order_by(Job.finished_at, Job.id).with_for_update(skip_locked=True)).all()
    if not failed:
        return
    places = PLACES - s.scalar(select(func.count()).select_from(Job).where(
        Job.kind == "sec_document", Job.status.in_(ACTIVE)))
    for job in failed:
        if places <= 0:
            return
        checkpoint = job.checkpoint or {}
        retries = checkpoint.get(RETRIES, [])
        if (not checkpoint.get(SERVER_ERROR) or len(retries) >= len(RETRY_AFTER)
                or job.finished_at > current - RETRY_AFTER[len(retries)]):
            continue
        if s.scalar(select(Job.id).where(Job.idempotency_key == job.idempotency_key,
                                         Job.status.in_(ACTIVE)).limit(1)):
            continue
        job.checkpoint = {**checkpoint, RETRIES: [*retries, current.isoformat()]}
        job.status, job.error, job.attempts = "QUEUED", None, 0
        job.available_at, job.finished_at, job.updated_at = current, None, current
        job.control_version += 1
        places -= 1
        signal_job(s, job.id)

