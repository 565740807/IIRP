"""Carry a pause, cancel, resume or retry through a batch's scopes and jobs.

A long-term price update has some eight hundred scopes and a history round links thousands of
jobs to one scope, so the work is cut into slices of ``SLICE`` links (or scopes without any),
each its own transaction. The first transaction (``iirp.jobs.batches.control_batch``) saves what
was asked in the batch's ``requested_action`` with the first slice; a batch that fits in one slice
is finished in it. The request then carries on for ``REQUEST_SECONDS``, and what is left, after a
lock conflict or a process that stopped, is the planner's (``iirp.jobs.planner``).

Until the last slice commits the batch keeps ``requested_action``. That column alone keeps a
planner from planning the batch and its links from counting as demand, so a batch part way through
reads as pausing, cancelling or waiting, never as done. Every slice may run twice.
"""
from sqlalchemy import exists, literal_column, or_, select, text, update

from iirp.jobs.batches import add_job, advisory, others_waiting
from iirp.models import (
    ACTIVE,
    Batch,
    BatchJob,
    Job,
    RequestScope,
    now,
)

SLICE = 200
REQUEST_SECONDS = 2.0
# Where a pass starts; ``carry`` returns where the next slice does, None after the last one.
START = ("", None)
DONE = object()
# While these are under way the batch's status is QUEUED.
RESTARTS = ("resume", "retry_failed")
SETTLED = ("PAUSED", "CANCELLED")
STOPPED = {"pause": ("PAUSED", "PAUSE_REQUESTED"), "cancel": ("CANCELLED", "CANCEL_REQUESTED")}


def _literal(states):
    """States written out, so the partial indexes of unfinished and stopped jobs apply."""
    return [literal_column(f"'{state}'") for state in states]


def _take(s, batch, after):
    """The next slice after ``after`` (a scope, and the last job done in it or None for all of
    them): its scopes, their links as (scope, job) ids, and where the one after it starts."""
    scope_id, job_id = after
    later = RequestScope.id > scope_id if job_id is None else RequestScope.id >= scope_id
    ids = s.scalars(select(RequestScope.id).where(RequestScope.batch_id == batch.id, later)
                    .order_by(RequestScope.id).limit(SLICE)).all()
    links = select(BatchJob.scope_id, BatchJob.job_id).where(BatchJob.scope_id.in_(ids))
    if job_id is not None:
        links = links.where(or_(BatchJob.scope_id != scope_id, BatchJob.job_id > job_id))
    links = s.execute(links.order_by(BatchJob.scope_id, BatchJob.job_id).limit(SLICE + 1)).all()
    following = (ids[-1], None) if len(ids) == SLICE else None
    if len(links) > SLICE:
        links = links[:SLICE]
        following = tuple(links[-1])
        ids = ids[:ids.index(following[0]) + 1]
    # Scopes before jobs, in id order, as job completions lock them.
    scopes = s.scalars(select(RequestScope).where(RequestScope.id.in_(ids))
                       .order_by(RequestScope.id).with_for_update()
                       .execution_options(populate_existing=True)).all()
    return scopes, links, following


def carry(s, batch, after=START):
    """Do the next slice of what the batch's ``requested_action`` asks, in the caller's
    transaction, which holds the batch row. Returns where the next slice starts, or None."""
    s.flush()
    scopes, links, following = _take(s, batch, after)
    {"resume": _resume, "retry_failed": _retry}.get(batch.requested_action, _stop)(
        s, batch, scopes, links)
    s.flush()
    return following


def _link(s, links, active):
    if links:
        s.execute(update(BatchJob).where(
            BatchJob.scope_id.in_({scope_id for scope_id, _ in links}),
            BatchJob.job_id.in_([job_id for _, job_id in links]),
            BatchJob.active.is_(not active)).values(active=active)
            .execution_options(synchronize_session=False))


def _without(scope, key):
    if key in (scope.checkpoint or {}):
        scope.checkpoint = {name: value for name, value in scope.checkpoint.items() if name != key}


def _stop(s, batch, scopes, links):
    """Let go of the jobs and stop those no other batch wants."""
    settled, asked = STOPPED[batch.requested_action]
    _link(s, links, False)
    demand = exists(select(BatchJob.job_id)
                    .join(RequestScope, RequestScope.id == BatchJob.scope_id)
                    .join(Batch, Batch.id == RequestScope.batch_id)
                    .where(BatchJob.job_id == Job.id, BatchJob.active.is_(True),
                           Batch.requested_action.is_(None),
                           Batch.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT", "PARTIAL"))))
    jobs = s.scalars(select(Job).where(
        Job.id.in_([job_id for _, job_id in links]), Job.status.in_(_literal(ACTIVE)), ~demand)
        .order_by(Job.id).with_for_update(of=Job)
        .execution_options(populate_existing=True)).all()
    running = set()
    for job in jobs:
        others = others_waiting(s, job.id) if batch.trigger == "guest" else None
        if others == "subscribed":
            continue  # A guest's batch never stops what others wait for.
        # A job only the owner's paused batch still wants pauses, not stops: the
        # batch's resume queues it again.
        pause = batch.requested_action == "pause" or others == "paused"
        if job.lease_token:
            running.add(job.id)
        action = "batch_pause" if pause else "batch_cancel"
        status = ((asked if others != "paused" else "PAUSE_REQUESTED") if job.lease_token
                  else "PAUSED" if pause else "CANCELLED")
        if (job.requested_action, job.status) != (action, status):
            job.requested_action, job.status = action, status
            job.control_version += 1
    # A scope with a job still to acknowledge the request settles with the batch.
    waiting = {scope_id for scope_id, job_id in links if job_id in running}
    for scope in scopes:
        _without(scope, "planning_conflict")
        if scope.id in waiting and scope.status in ACTIVE:
            scope.status = asked
        elif scope.status in ACTIVE and scope.status != asked:
            scope.status = settled


def _resume(s, batch, scopes, links):
    for scope in scopes:
        if scope.status == "PAUSED":
            scope.status = "QUEUED"
    s.flush()
    _link(s, links, True)
    for job in s.scalars(select(Job).where(
            Job.id.in_([job_id for _, job_id in links]), Job.status == literal_column("'PAUSED'"),
            Job.requested_action == "batch_pause").order_by(Job.id).with_for_update()
            .execution_options(populate_existing=True)):
        job.status, job.requested_action = "QUEUED", None
        job.control_version += 1
        job.lease_token = job.lease_until = None


def _retry(s, batch, scopes, links):
    held = {scope.id: scope for scope in scopes}
    for scope in scopes:
        scope.status, scope.wait_reason = "QUEUED", None
        _without(scope, "compute_restarts")
    s.flush()
    failed = {job.id: job for job in s.scalars(select(Job).where(
        Job.id.in_([job_id for _, job_id in links]), Job.status.in_(("FAILED", "PARTIAL")))
        .execution_options(populate_existing=True))}
    for scope_id, job_id in links:
        job = failed.get(job_id)
        if job is None or job.status not in ("FAILED", "PARTIAL"):
            continue
        if job.kind == "research_compute" and job.target.get("shared_compute") == 1:
            # Serialize reactivation with a new subscriber's
            # admission, including the no-active-job snapshot.
            advisory(s, ["work", job.idempotency_key])
        equivalent = s.scalar(select(Job).where(
            Job.idempotency_key == job.idempotency_key, Job.status.in_(ACTIVE)))
        if equivalent:
            add_job(s, held[scope_id], equivalent.kind, equivalent.target, equivalent.priority)
        else:
            job.status, job.error, job.requested_action = "QUEUED", None, None
            job.available_at, job.attempts = now(), 0
            job.control_version += 1


def pending(s, batch_id):
    """Whether a running job still has to acknowledge the batch's pause or cancel.

    The few leased jobs asked to stop come first, from the partial index of stopped
    jobs; then the batches their links belong to.
    """
    asked = s.scalars(select(Job.id).where(Job.lease_token.is_not(None), Job.requested_action.in_(
        ("batch_pause", "batch_cancel")))).all()
    return bool(asked) and batch_id in s.scalars(
        select(RequestScope.batch_id).join(BatchJob, BatchJob.scope_id == RequestScope.id)
        .where(BatchJob.job_id.in_(asked))).all()


def settle(s, batch, waiting):
    """Every slice is done: a stopped batch settles unless a running job still has to
    acknowledge (``waiting``); one starting again takes part in planning from now on."""
    if batch.requested_action in RESTARTS:
        batch.requested_action = None
    elif not waiting:
        settled, asked = STOPPED[batch.requested_action]
        batch.status = settled
        # The few scopes that had a running job.
        s.execute(update(RequestScope).where(
            RequestScope.batch_id == batch.id, RequestScope.status == asked)
            .values(status=settled))
    s.flush()


def relaxed(s):
    """A slice lost in a crash is done again, so its commit need not wait for the disk."""
    s.execute(text("SET LOCAL synchronous_commit = off"))
