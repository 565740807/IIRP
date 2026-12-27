"""Delete old finished automatic jobs and batches that nothing still needs.

A job is deleted when all of these hold:

- it SUCCEEDED more than ``[retention] automatic_days`` (config/collection-defaults.toml)
  ago;
- it was requested automatically: the job itself is automatic, or it is linked to
  batches, and no manual subscription or manual batch links it (a page's own requests,
  subscribed as ``page``, are automatic);
- every batch that links it has finished (SUCCEEDED, FAILED or CANCELLED), so no
  planner reads its links again;
- no source observation and no job dependency points at it (saved source files
  keep the job that fetched them);
- it is not the newest successful job of its kind, which the status views read
  as "last checked".

Its finished batch links and automatic subscription rows go with it.

Settled automatic batches (SUCCEEDED, PARTIAL, FAILED or CANCELLED) whose last change
is older than the same period are deleted with their scopes, receipts and links, unless
a job they link is not finished, an analysis request or a later batch points at them,
planning is signalled for them, or they are the newest batch of their kind (the status
views read it). A job left without links that its batches made (it carries the default
trigger) becomes automatic, so job retention reads it as such. A run reads ``BATCH_SCAN``
batches per window oldest first and deletes them one by one in short transactions: each
locks the batch with SKIP LOCKED, checks it again in a new statement (as for jobs) and
deletes at most ``LINKS`` of its job links (a history round links tens of thousands of
jobs), until the last deletes its scopes, receipts and row. A run stops after
``MAX_BATCHES`` deletions or ``MAX_BATCH_SCAN`` reads; an unfinished run continues at
the next housekeeping pass, else the next runs a day later. Batches kept for a reason
are few, so every run reads from the oldest.

A run walks successful jobs in completion order from where the previous run
stopped. It reads ``SCAN`` rows per statement, short enough for the statement
timeout when pages are read cold from disk, and deletes the eligible ones of each
window in one transaction; it saves its cursor after every window, stops after
``MAX_SCAN`` rows or ``MAX_PER_RUN`` deletions and continues at the next
housekeeping pass. A statement that still hits the timeout ends the run where the
last window finished; the next run continues from there with half the window
(at least ``MIN_SCAN``), which grows back after a run without a timeout. A run that reaches the
cutoff waits a day and then reads only jobs that aged past it since, so retained
jobs are not read again every day. Every ``RESTART`` the walk starts again from
the oldest job, so a job whose batch has finished since it was last read is
deleted then.

Each transaction locks its rows with SKIP LOCKED, tries the work-key lock that
``add_job`` takes before it reuses completed work (a job whose key is busy is
skipped), and then checks the conditions again in a new statement. A planner that
links an old job meanwhile either committed first (the job is kept) or waits for
this short transaction and then creates new work. Leases are untouched, since only
finished jobs are deleted.
"""

import time
from datetime import datetime, timedelta

from sqlalchemy import and_, delete, exists, literal_column, or_, select, text, true, tuple_, update
from sqlalchemy.exc import OperationalError

from iirp.db import session
from iirp.jobs.profiles import profiles
from iirp.market.yahoo import digest
from iirp.models import (
    ACTIVE,
    AnalysisRequest,
    Batch,
    BatchJob,
    BatchPlanSignal,
    Job,
    JobDependency,
    MaintenanceRun,
    RequestReceipt,
    RequestScope,
    SourceObservation,
    Subscription,
    is_settled_automatic_batch,
    now,
)

SCAN = 100
MIN_SCAN = 25
MAX_SCAN = 20000
MAX_PER_RUN = 5000
INTERVAL = timedelta(days=1)
RESTART = timedelta(days=7)
KIND = "job_prune"
FINISHED_BATCHES = ("SUCCEEDED", "FAILED", "CANCELLED")
BATCH_KIND = "batch_prune"
BATCH_SCAN = 20
LINKS = 100
MAX_BATCH_SCAN = 4000
MAX_BATCHES = 2000


def retention_days():
    return profiles()["retention"]["automatic_days"]


def _batch_links(*conditions):
    return exists(
        select(BatchJob.job_id)
        .join(RequestScope, RequestScope.id == BatchJob.scope_id)
        .join(Batch, Batch.id == RequestScope.batch_id)
        .where(BatchJob.job_id == Job.id, *conditions)
    )


def _newest_of_kind():
    newer = Job.__table__.alias("newer")
    return (
        select(newer.c.id)
        .where(newer.c.kind == Job.kind, newer.c.status == "SUCCEEDED",
               newer.c.finished_at.is_not(None))
        .order_by(newer.c.finished_at.desc(), newer.c.id.desc())
        .limit(1)
        .scalar_subquery()
    )


def prunable(cutoff):
    """Every deletion condition, as one SQL expression on ``Job``."""
    linked = exists(select(BatchJob.job_id).where(BatchJob.job_id == Job.id))
    return and_(
        Job.status == "SUCCEEDED",
        Job.finished_at < cutoff,
        or_(Job.trigger == "automatic", linked),
        ~exists(select(Subscription.job_id).where(
            Subscription.job_id == Job.id, Subscription.source == "manual")),
        ~_batch_links(or_(Batch.trigger == "manual", Batch.status.not_in(FINISHED_BATCHES))),
        ~exists(select(SourceObservation.id).where(SourceObservation.job_id == Job.id)),
        ~exists(select(JobDependency.job_id).where(
            or_(JobDependency.job_id == Job.id, JobDependency.prerequisite_id == Job.id))),
        Job.id != _newest_of_kind(),
    )


def _work_locks(s, rows):
    """Try the work-key locks that add_job holds while it reuses completed work."""
    keys = {row.id: int(digest(["work", row.idempotency_key])[:15], 16) for row in rows}
    held = set(s.scalars(text(
        "SELECT key FROM unnest(CAST(:keys AS bigint[])) AS key "
        "WHERE pg_try_advisory_xact_lock(key)"), {"keys": sorted(set(keys.values()))}))
    return [job_id for job_id, key in keys.items() if key in held]


def _delete_window(ids, cutoff):
    with session() as s, s.begin():
        rows = s.execute(select(Job.id, Job.idempotency_key).where(Job.id.in_(ids))
                         .with_for_update(skip_locked=True)).all()
        locked = _work_locks(s, rows) if rows else []
        if not locked:
            return 0
        # The locks stop new references; this new statement sees any made before.
        doomed = s.scalars(select(Job.id).where(Job.id.in_(locked), prunable(cutoff))).all()
        if not doomed:
            return 0
        s.execute(delete(BatchJob).where(BatchJob.job_id.in_(doomed)))
        s.execute(delete(Subscription).where(Subscription.job_id.in_(doomed)))
        return s.execute(delete(Job).where(Job.id.in_(doomed))).rowcount


def _resume(last, current):
    """Where this run starts reading, and when the walk it continues started."""
    details = last.details if last else {}
    started = details.get("walk_started")
    if not details.get("after") or not started or (
            not details.get("more") and datetime.fromisoformat(started) <= current - RESTART):
        return None, current
    finished_at, job_id = details["after"]
    return (datetime.fromisoformat(finished_at), job_id), datetime.fromisoformat(started)


def _timed_out(exc):
    return getattr(exc.orig, "sqlstate", None) == "57014"


def _read_window(position, cutoff, size):
    """The next ``size`` old successful jobs after ``position``, and which are prunable."""
    with session() as s:
        query = select(Job.id, Job.finished_at).where(
            Job.status == "SUCCEEDED", Job.finished_at < cutoff)
        if position is not None:
            query = query.where(tuple_(Job.finished_at, Job.id) > position)
        window = s.execute(query.order_by(Job.finished_at, Job.id).limit(size)).all()
        eligible = set(s.scalars(select(Job.id).where(
            Job.id.in_([row.id for row in window]), prunable(cutoff)))) if window else set()
    return window, eligible


def _save(run_id, details, started, status="RUNNING"):
    details["seconds"] = round(time.monotonic() - started, 3)
    with session() as s, s.begin():
        s.execute(update(MaintenanceRun).where(MaintenanceRun.id == run_id)
                  .values(status=status, details=dict(details)))


def prune_jobs(limit=MAX_PER_RUN, scan_limit=MAX_SCAN):
    """One bounded run of the walk over old successful jobs."""
    started = time.monotonic()
    current = now()
    cutoff = current - timedelta(days=retention_days())
    with session() as s:
        last_run = latest_run(s)
    position, walk_started = _resume(last_run, current)
    size = min(SCAN, (last_run.details.get("scan") if last_run else None) or SCAN)
    details = {"deleted": 0, "scanned": 0, "more": True,
               "after": [position[0].isoformat(), position[1]] if position else None,
               "walk_started": walk_started.isoformat(), "cutoff": cutoff.isoformat(),
               "scan": size, "timed_out": False, "seconds": 0}
    with session() as s, s.begin():
        # Saved first, so a run that stops early still leaves its cursor for the next.
        run = MaintenanceRun(kind=KIND, status="RUNNING", details=dict(details))
        s.add(run)
        # Its own records follow the same retention.
        s.execute(delete(MaintenanceRun).where(MaintenanceRun.kind == KIND,
                                               MaintenanceRun.created_at < cutoff))
        s.flush()
        run_id = run.id
    deleted = scanned = 0
    while deleted < limit and scanned < scan_limit:
        try:
            window, eligible = _read_window(position, cutoff, size)
            rows = [row for row in window if row.id in eligible][:limit - deleted]
            if rows:
                deleted += _delete_window([row.id for row in rows], cutoff)
        except OperationalError as exc:
            if not _timed_out(exc):
                raise
            # Cold pages: keep what finished and read smaller windows from here next run.
            details.update(timed_out=True, scan=max(MIN_SCAN, size // 2))
            break
        # At the deletion limit, rows after the last one taken are read again next run.
        last = rows[-1] if rows and deleted >= limit else window[-1] if window else None
        if last is not None:
            position = (last.finished_at, last.id)
        scanned += len(window)
        done = len(window) < size and deleted < limit
        details.update(deleted=deleted, scanned=scanned, more=not done,
                       after=[position[0].isoformat(), position[1]] if position else None)
        if done:
            details["scan"] = min(SCAN, size * 2)
            break
        if deleted >= limit or scanned >= scan_limit:
            break
        _save(run_id, details, started)
    _save(run_id, details, started, status="SUCCEEDED")
    return details


def latest_run(s, kind=KIND):
    return s.scalar(select(MaintenanceRun).where(MaintenanceRun.kind == kind)
                    .order_by(MaintenanceRun.created_at.desc()).limit(1))


def prune_due(kind=KIND):
    with session() as s:
        last = latest_run(s, kind)
    return last is None or bool(last.details.get("more")) or last.created_at <= now() - INTERVAL


def _newest_batch_of_kind():
    newer = Batch.__table__.alias("newer")
    return (select(newer.c.id).where(newer.c.kind == Batch.kind)
            .order_by(newer.c.created_at.desc()).limit(1).scalar_subquery())


def batch_prunable(cutoff, settled=None, analyses=True):
    """Every deletion condition of a batch, as one SQL expression on ``Batch``; ``settled``:
    which batches, by default settled automatic ones (the newest of a kind kept for the status
    views; a guest's, ``iirp.guest.cleanup``, is not). ``analyses=False`` leaves out that it
    holds no analyses, for a caller that deletes them first (``iirp.guest.cleanup``)."""
    child = Batch.__table__.alias("child")
    # Read from the unfinished jobs, a few, rather than from each batch's links: a history
    # round links tens of thousands of finished jobs. Literal states, so that a generic plan
    # also knows how few they are.
    busy = (select(RequestScope.batch_id)
            .join(BatchJob, BatchJob.scope_id == RequestScope.id)
            .join(Job, Job.id == BatchJob.job_id)
            .where(Job.status.in_([literal_column(f"'{state}'") for state in ACTIVE])))
    return and_(
        is_settled_automatic_batch(Batch) if settled is None else settled,
        Batch.updated_at < cutoff,
        Batch.id.not_in(busy),
        ~exists(select(AnalysisRequest.id).where(AnalysisRequest.batch_id == Batch.id))
        if analyses else true(),
        ~exists(select(child.c.id).where(child.c.parent_id == Batch.id)),
        ~exists(select(BatchPlanSignal.batch_id).where(BatchPlanSignal.batch_id == Batch.id)),
        Batch.id != _newest_batch_of_kind() if settled is None else true(),
    )


def _delete_batch(batch_id, cutoff, settled=None):
    """Delete one prunable batch (``batch_prunable``); 1 if it went. Each transaction locks
    the batch (SKIP LOCKED), checks it again and deletes at most ``LINKS`` of its job links;
    the one that finds none left deletes its scopes, receipts and row."""
    while True:
        with session() as s, s.begin():
            if s.scalar(select(Batch.id).where(Batch.id == batch_id)
                        .with_for_update(skip_locked=True)) is None:
                return 0
            # The row is locked; this new statement sees any reference made before.
            if s.scalar(select(Batch.id).where(Batch.id == batch_id,
                                               batch_prunable(cutoff, settled))) is None:
                return 0
            scopes = select(RequestScope.id).where(RequestScope.batch_id == batch_id)
            links = s.execute(select(BatchJob.scope_id, BatchJob.job_id)
                              .where(BatchJob.scope_id.in_(scopes)).limit(LINKS)).all()
            jobs = [job_id for _, job_id in links]
            # By scope and job, so each deletion reads only its own links.
            for scope_id in {scope_id for scope_id, _ in links}:
                s.execute(delete(BatchJob).where(
                    BatchJob.scope_id == scope_id,
                    BatchJob.job_id.in_([job_id for key, job_id in links if key == scope_id])))
            if jobs:
                # Jobs a batch made carry the default trigger; once no batch links them,
                # their trigger is what tells job retention they were asked for
                # automatically.
                s.execute(update(Job).where(
                    Job.id.in_(set(jobs)), Job.trigger != "automatic",
                    ~exists(select(BatchJob.job_id).where(BatchJob.job_id == Job.id)))
                    .values(trigger="automatic"))
            if len(jobs) < LINKS:
                s.execute(delete(RequestScope).where(RequestScope.batch_id == batch_id))
                s.execute(delete(RequestReceipt).where(RequestReceipt.batch_id == batch_id))
                s.execute(delete(Batch).where(Batch.id == batch_id))
                return 1


def _batch_window(position, cutoff):
    """The next settled automatic batches older than ``cutoff``, and which are prunable."""
    with session() as s:
        query = select(Batch.id, Batch.updated_at).where(
            is_settled_automatic_batch(Batch), Batch.updated_at < cutoff)
        if position is not None:
            query = query.where(tuple_(Batch.updated_at, Batch.id) > position)
        window = s.execute(query.order_by(Batch.updated_at, Batch.id).limit(BATCH_SCAN)).all()
        if not window:
            return window, []
        eligible = s.scalars(select(Batch.id).where(
            Batch.id.in_([row.id for row in window]), batch_prunable(cutoff))).all()
    return window, eligible


def prune_batches(limit=MAX_BATCHES, scan_limit=MAX_BATCH_SCAN):
    """One bounded run over old settled automatic batches."""
    started = time.monotonic()
    cutoff = now() - timedelta(days=retention_days())
    details = {"deleted": 0, "scanned": 0, "more": True, "cutoff": cutoff.isoformat(),
               "timed_out": False, "seconds": 0}
    with session() as s, s.begin():
        # Saved first with more to do, so a run that stops early is due again at once.
        run = MaintenanceRun(kind=BATCH_KIND, status="RUNNING", details=dict(details))
        s.add(run)
        s.execute(delete(MaintenanceRun).where(MaintenanceRun.kind == BATCH_KIND,
                                               MaintenanceRun.created_at < cutoff))
        s.flush()
        run_id = run.id
    position = None
    while True:
        try:
            window, eligible = _batch_window(position, cutoff)
            for batch_id in eligible:
                details["deleted"] += _delete_batch(batch_id, cutoff)
        except OperationalError as exc:
            if not _timed_out(exc):
                raise
            details.update(timed_out=True, more=True)
            break
        details["scanned"] += len(window)
        if len(window) < BATCH_SCAN:
            details["more"] = False
            break
        position = (window[-1].updated_at, window[-1].id)
        if details["deleted"] >= limit or details["scanned"] >= scan_limit:
            break
    _save(run_id, details, started, status="SUCCEEDED")
    return details


def prune_tick():
    """Old batches, then old jobs (some of which the batches linked), each when due."""
    batches = prune_batches() if prune_due(BATCH_KIND) else None
    jobs = prune_jobs() if prune_due() else None
    return {"batches": batches, "jobs": jobs} if batches or jobs else None
