"""Persistent at-least-once work with fenced commits and durable user intent."""

import contextvars
import hashlib
import json
import logging
import threading
import time
import uuid
from datetime import timedelta

from sqlalchemy import (
    DateTime,
    String,
    case,
    cast,
    column,
    exists,
    func,
    literal_column,
    or_,
    select,
    text,
    true,
    values,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import aliased

from iirp.db import session
from iirp.guest import GUEST_TIER, REQUEST
from iirp.jobs.isolation import isolated
from iirp.jobs.job_memory import note_outcome
from iirp.jobs.profiles import development_budget
from iirp.messages import NotFoundError, UserError, msg
from iirp.models import (
    ACTIVE,
    TERMINAL,
    Coverage,
    Job,
    Policy,
    SourceBudget,
    Subscription,
    WorkerHeartbeat,
    now,
)

# A job working through one long step renews its lease this often (the lease lasts 30 s).
RENEW_SECONDS = 10
# A job whose lease ran out this many times in a row at the same point (the same done count
# and checkpoint) fails instead of being claimed again; the count is kept in its checkpoint.
LEASE_LOSSES = 3
LEASE_LOST = "_queue_lease_lost"
# Database errors in a row at the same point (``iirp.jobs.transient``).
DB_RETRY = "_queue_db_retry"
# The states of a job that holds a lease; every other state clears it.
LEASED = ("RUNNING", "PAUSE_REQUESTED", "CANCEL_REQUESTED")
# Checkpoint entries the queue keeps when a job replaces its checkpoint.
QUEUE_KEYS = ("_queue_sec_class", "_queue_sec_claimed_at", LEASE_LOST, DB_RETRY)

TITLES = {
    "fixture_check": msg("job.title.fixture_check"),
    "market_probe": msg("job.title.market_probe"),
    "sec_probe": msg("job.title.sec_probe"),
    "sec_identity": msg("job.title.sec_lookup"),
}


def job_title(kind):
    """The title of a job kind that an installed optional feature runs."""
    from iirp.extensions import jobs

    return jobs()[kind][2]


def ensure_defaults():
    with session() as s, s.begin():
        s.execute(
            insert(Policy)
            .values(id=1, sec_enabled=False, version=1, updated_at=now())
            .on_conflict_do_nothing()
        )


def _wake_database_retry(job):
    """A manual request on a locked job makes only a database retry due early."""
    if job.status == "RETRY_WAIT" and DB_RETRY in (job.checkpoint or {}):
        job.available_at = now()


def enqueue(s, kind, target, trigger="manual"):
    key = hashlib.sha256(json.dumps([kind, target], sort_keys=True).encode()).hexdigest()
    # The advisory lock also serializes the no-existing-row case.
    s.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int(key[:15], 16)})
    job = s.scalar(
        select(Job).where(Job.idempotency_key == key, Job.status.in_(ACTIVE)).with_for_update()
    )
    reused = job is not None
    if job is None:
        if s.scalar(select(func.count()).select_from(Job).where(Job.status.in_(ACTIVE))) >= 50:
            raise UserError("job.queue_full", max=50)
        job = Job(
            kind=kind,
            title=TITLES.get(kind) or job_title(kind),
            target=target,
            idempotency_key=key,
            trigger=trigger,
            priority=10 if trigger == "manual" else 30,
            progress_total=8 if kind == "fixture_check" else 1,
        )
        s.add(job)
        s.flush()
    # An explicit per-job pause/cancel is never undone by another collection click.
    if job.requested_action not in ("pause", "cancel"):
        sub = s.get(Subscription, (job.id, trigger))
        if sub:
            sub.active = True
        else:
            s.add(Subscription(job_id=job.id, source=trigger))
        if trigger == "manual":
            job.priority = 10
            _wake_database_retry(job)
            job.checkpoint = {k: v for k, v in job.checkpoint.items() if k != "control_notice"}
            if job.requested_action == "policy_pause":
                job.control_version += 1
                job.requested_action = None
                job.status = "QUEUED"
                job.lease_token = job.lease_until = None
    s.flush()
    return job, reused


def _guests_demand(job_id, *, others):
    """SQL: whether a guest waits for the job (a ``guest`` subscription, or a link from an open
    or paused guest's batch); ``others``: whether anyone else does (another active subscription,
    or a link from another open or paused batch). A paused batch's links are inactive until it
    resumes, and then it wants the job again."""
    from iirp.models import Batch, BatchJob, RequestScope

    guests = Subscription.source == "guest"
    linked = (select(BatchJob.job_id).join(RequestScope, RequestScope.id == BatchJob.scope_id)
              .join(Batch, Batch.id == RequestScope.batch_id)
              .where(BatchJob.job_id == job_id, or_(
                  BatchJob.active.is_(True)
                  & Batch.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT", "PARTIAL")),
                  Batch.requested_action.in_(("pause", "resume")))))
    subscribed = select(Subscription.job_id).where(Subscription.job_id == job_id,
                                                   Subscription.active.is_(True))
    if others:
        return exists(subscribed.where(~guests)) | exists(linked.where(Batch.trigger != "guest"))
    return exists(subscribed.where(guests)) | exists(linked.where(Batch.trigger == "guest"))


def guests_only(s, job_id) -> bool:
    """Whether only guests wait for the job: the owner asking for the same work asks anew
    rather than taking it as already on its way."""
    return bool(s.scalar(select(_guests_demand(job_id, others=False)
                                & ~_guests_demand(job_id, others=True))))


def adopt(s, job, source, priority):
    """The owner joins a job a guest's request made or a guest's batch links
    (``iirp.guest.requests``): from now on it ranks at the owner's ``priority`` and is served
    as the owner's (``source`` subscription: a page or a person holds the lane as for their own
    job, the claim does not hold it at the guests' rank, and cancelling the guest's batch leaves
    it running). One the guest's batch paused or stopped (the owner turned collection off)
    runs again, as the owner's own request would start a job at once. Other jobs are left as
    they are."""
    if REQUEST.get() is not None or not s.scalar(select(_guests_demand(job.id, others=False))):
        return
    job.priority = min(job.priority, priority)
    if job.requested_action in ("batch_pause", "batch_cancel") and job.status in (
            "PAUSED", "CANCELLED"):
        job.requested_action, job.status = None, "QUEUED"
        job.control_version += 1
        job.lease_token = job.lease_until = None
    if (held := s.get(Subscription, (job.id, source))) is not None:
        held.active = True
    else:
        s.add(Subscription(job_id=job.id, source=source))


def create_job(kind, target, trigger="manual"):
    # An advisory-lock wait includes earlier contenders, not just one holder.
    # Retry only server-confirmed transaction rejection, after the entire failed
    # transaction has rolled back. Never retry inside enqueue: tick owns its
    # enclosing policy transaction. Connection/commit uncertainty still escapes.
    for attempt in range(3):
        try:
            with session() as s, s.begin():
                return enqueue(s, kind, target, trigger)
        except OperationalError as error:
            state = getattr(error.orig, "sqlstate", None)
            if state not in {"55P03", "40001", "40P01"} or attempt == 2:
                raise
            logging.warning("job creation rolled back kind=%s sqlstate=%s retry=%s", kind, state, attempt + 1)
            time.sleep(0.05 * (attempt + 1))


def control(job_id, action):
    with session() as s, s.begin():
        key = s.scalar(select(Job.idempotency_key).where(Job.id == job_id))
        if key is None:
            raise NotFoundError("job.not_found")
        s.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int(key[:15], 16)})
        job = s.get(Job, job_id, with_for_update=True)
        if action == "pause":
            if job.status in TERMINAL or job.requested_action == "cancel":
                return job
            job.requested_action = "pause"
            job.status = "PAUSE_REQUESTED" if job.lease_token else "PAUSED"
        elif action == "cancel":
            if job.status in TERMINAL:
                return job
            manual = s.get(Subscription, (job.id, "manual"))
            automatic = s.get(Subscription, (job.id, "automatic"))
            if manual is not None:
                manual.active = False
                if automatic and automatic.active:
                    job.checkpoint = {
                        **job.checkpoint,
                        "control_notice": msg("job.manual_cancelled_shared"),
                    }
                    job.trigger = "automatic"
                    job.updated_at = now()
                    return job
            if automatic:
                automatic.active = False
            job.requested_action = "cancel"
            job.status = "CANCEL_REQUESTED" if job.lease_token else "CANCELLED"
            if job.status == "CANCELLED":
                job.finished_at = now()
        elif action == "resume":
            if job.status in ("QUEUED", "RUNNING"):
                return job
            if job.status != "PAUSED":
                raise UserError("job.wait_for_pause")
            job.requested_action = None
            job.status = "QUEUED"
            job.lease_token = job.lease_until = None
            # Resumed by hand, its database errors are counted afresh.
            job.checkpoint = {k: v for k, v in (job.checkpoint or {}).items() if k != DB_RETRY}
            sub = s.get(Subscription, (job.id, "manual"))
            if sub:
                sub.active = True
            else:
                s.add(Subscription(job_id=job.id, source="manual"))
        elif action == "retry":
            sub = s.get(Subscription, (job.id, "manual"))
            if sub:
                sub.active = True
            else:
                s.add(Subscription(job_id=job.id, source="manual"))
            if job.status in ("QUEUED", "RUNNING", "RETRY_WAIT"):
                _wake_database_retry(job)
                return job
            if job.status not in ("FAILED", "PARTIAL"):
                raise UserError("job.retry_failed_only")
            # A newer active equivalent may exist; reuse it instead of violating uniqueness.
            equivalent = s.scalar(
                select(Job).where(
                    Job.idempotency_key == job.idempotency_key, Job.status.in_(ACTIVE)
                )
            )
            if equivalent:
                sub = s.get(Subscription, (equivalent.id, "manual"))
                if sub:
                    sub.active = True
                else:
                    s.add(Subscription(job_id=equivalent.id, source="manual"))
                return equivalent
            job.status, job.requested_action, job.error = "QUEUED", None, None
            job.attempts = 0
            job.checkpoint = {k: v for k, v in job.checkpoint.items()
                              if k not in (LEASE_LOST, DB_RETRY)}
            job.available_at, job.finished_at = now(), None
        else:
            raise UserError("job.action_invalid")
        job.control_version += 1
        job.updated_at = now()
        return job


def update_policy(enabled):
    with session() as s, s.begin():
        p = s.get(Policy, 1, with_for_update=True)
        if p.sec_enabled == enabled:
            return p
        p.sec_enabled, p.updated_at = enabled, now()
        p.version += 1
        p.next_run_at = now() if enabled else None
        jobs = s.scalars(
            select(Job).where(Job.kind == "sec_probe", Job.status.in_(ACTIVE)).with_for_update()
        ).all()
        for job in jobs:
            auto = s.get(Subscription, (job.id, "automatic"))
            if not auto:
                continue
            auto.active = enabled
            manual = s.get(Subscription, (job.id, "manual"))
            if (
                not enabled
                and not (manual and manual.active)
                and job.requested_action not in ("pause", "cancel")
            ):
                job.requested_action = "policy_pause"
                job.control_version += 1
                job.status = "PAUSE_REQUESTED" if job.lease_token else "PAUSED"
            if (
                enabled
                and job.requested_action == "policy_pause"
                and job.status in ("PAUSED", "PAUSE_REQUESTED")
            ):
                job.requested_action, job.status = None, "QUEUED"
                job.lease_token = job.lease_until = None
                job.control_version += 1
        return p


def _probe_policy(s):
    p = s.get(Policy, 1, with_for_update=True)
    if p.sec_enabled and (p.next_run_at is None or p.next_run_at <= now()):
        try:
            enqueue(s, "sec_probe", {}, "automatic")
        except ValueError:
            p.next_run_at = now() + timedelta(seconds=30)
            return
        p.next_run_at = now() + timedelta(
            minutes=development_budget().scheduled_probe_interval_minutes
        )


def tick():
    """The automatic SEC probe; a failure backs off alone and the round continues."""
    with session() as s, s.begin():
        isolated(s, "probe_policy", _probe_policy)


def recover(s):
    """Every claim recovers expired leases across all installed lanes.

    Unknown kinds remain untouched until their owner is installed again.
    """
    from iirp.jobs.registry import registered_kinds

    expired = s.scalars(
        select(Job)
        .where(Job.status.in_(LEASED),
               Job.lease_token.is_not(None), Job.lease_until < now(),
               Job.kind.in_(registered_kinds()))
        .with_for_update(skip_locked=True)
    ).all()
    from iirp.jobs.signals import signal_job

    for job in expired:
        if job.requested_action in ("cancel", "batch_cancel"):
            job.status, job.finished_at = "CANCELLED", now()
        elif job.requested_action in ("pause", "policy_pause", "batch_pause"):
            job.status = "PAUSED"
        elif lost_again(job):
            job.status, job.finished_at = "FAILED", now()
            job.error = msg("job.lease_lost", count=LEASE_LOSSES)
        else:
            job.status = "QUEUED"
        job.lease_token = job.lease_until = None
        job.updated_at = now()
        signal_job(s, job.id)


def lost_again(job) -> bool:
    """Count a lost lease in the job's checkpoint: True once it was lost ``LEASE_LOSSES``
    times in a row with the same done count and checkpoint, a run that starts over and
    stops at the same point every time."""
    saved = {key: value for key, value in (job.checkpoint or {}).items() if key != LEASE_LOST}
    point = hashlib.sha256(json.dumps(
        [job.progress_done, {key: value for key, value in saved.items() if key not in QUEUE_KEYS}],
        sort_keys=True, default=str).encode()).hexdigest()[:16]
    last = (job.checkpoint or {}).get(LEASE_LOST) or {}
    count = last.get("count", 0) + 1 if last.get("point") == point else 1
    job.checkpoint = {**saved, LEASE_LOST: {"count": count, "point": point}}
    # Every lost lease is logged: a step that outlasts the lease shows up before it repeats.
    logging.warning("job lease lost id=%s kind=%s attempts=%s done=%s in_a_row=%s",
                    job.id, job.kind, job.attempts, job.progress_done, count)
    return count >= LEASE_LOSSES


def _manual_batch_links():
    """Jobs linked to an open manual batch."""
    from iirp.models import Batch, BatchJob, RequestScope, is_open_manual_batch
    return (select(BatchJob.job_id)
        .join(RequestScope, RequestScope.id == BatchJob.scope_id)
        .join(Batch, Batch.id == RequestScope.batch_id)
        .where(BatchJob.active.is_(True), is_open_manual_batch(Batch)))


def _manual_links():
    """Jobs serving manual demand: linked to an open manual batch, or a stock quote refresh a
    page or a person asked for and not finished yet. Finished refreshes keep their
    subscription, so the read starts from the unfinished ones."""
    return _manual_batch_links().union(
        select(Subscription.job_id).join(Job, Job.id == Subscription.job_id).where(
            Job.kind == "market_stock_quotes", Job.status.in_(ACTIVE),
            Job.requested_action.is_(None),
            Subscription.source.in_(("manual", "page")), Subscription.active.is_(True)))


def _last_sec_kind(s):
    """The kind of the most recently finished automatic SEC discovery or document job.

    One backward probe of ``ix_job_kind_status_finished`` per kind and status,
    then the newest of those; ordering all finished jobs would scan the table.
    Stock quote subscriptions never hold SEC jobs, so only manual
    batch links are excluded.
    """
    from iirp.models import BatchJob
    lanes = values(column("kind", String), column("status", String), name="lanes").data(
        [(kind, status) for kind in ("sec_discover", "sec_document")
         for status in (*ACTIVE, *TERMINAL)])
    manual = exists(_manual_batch_links().where(BatchJob.job_id == Job.id).correlate(Job))
    newest = (select(Job.kind, Job.finished_at)
              .where(Job.kind == lanes.c.kind, Job.status == lanes.c.status,
                     Job.finished_at.is_not(None), ~manual)
              .order_by(Job.finished_at.desc()).limit(1).lateral("newest"))
    return s.scalar(select(newest.c.kind).select_from(lanes).join(newest, true())
                    .order_by(newest.c.finished_at.desc()).limit(1))


def claim(allowed_kinds=None, *, prefer_latest=False):
    if allowed_kinds is None:
        from iirp.jobs.registry import registered_kinds
        allowed_kinds = registered_kinds()
    with session() as s, s.begin():
        recover(s)
        from iirp.models import Batch, BatchJob, Filing, JobDependency, RequestScope

        prerequisite = aliased(Job)
        blocked = exists(
            select(JobDependency.job_id)
            .join(prerequisite, prerequisite.id == JobDependency.prerequisite_id)
            .where(JobDependency.job_id == Job.id, prerequisite.status != "SUCCEEDED")
        )
        # Shared cooldown is waiting, not another attempt for every filing.
        sec_blocked = exists(select(SourceBudget.provider).where(
            SourceBudget.provider == "sec", SourceBudget.next_allowed_at > now() + timedelta(seconds=2)
        ))
        yahoo_blocked = exists(select(SourceBudget.provider).where(
            SourceBudget.provider == "yfinance", SourceBudget.next_allowed_at > now()
        ))
        from iirp.extensions import job_specs
        extra_sec = tuple(kind for kind, spec in job_specs().items() if spec.provider == "sec")
        query = select(Job).where(
            ~blocked,
            ~(Job.kind.in_(("sec_discover", "sec_document", "sec_identity", "sec_earnings", "sec_earnings_document", *extra_sec)) & sec_blocked),
            # The market lane's kinds, optional features' included, wait out the Yahoo cooldown.
            ~(Job.kind.in_(source_lanes()[1]) & yahoo_blocked),
        )
        # While manual work owns a provider lane, automatic work waits even if
        # that lane has another slot. Other provider lanes remain independent.
        manual_links = _manual_links()
        for lane in source_lanes():
            if allowed_kinds is not None and not set(lane).intersection(allowed_kinds):
                continue
            demand = aliased(Job)
            manual_waiting = exists(select(demand.id).where(
                demand.kind.in_(lane), demand.id.in_(manual_links),
                demand.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT")),
                demand.requested_action.is_(None), demand.available_at <= now(),
            ))
            query = query.where(~Job.kind.in_(lane) | Job.id.in_(manual_links) | ~manual_waiting)
        # A job a guest's batch links and the owner waits for too (a page or a person,
        # ``iirp.jobs.queue.adopt``) ranks as the owner's: the guest's link does not hold it
        # back. Looked up by key, and only on a guest's link.
        owner_waits = (select(func.count()).select_from(Subscription)
                       .where(Subscription.job_id == Job.id, Subscription.active.is_(True),
                              Subscription.source.in_(("manual", "page")))
                       .correlate(Job).scalar_subquery() > 0)
        # Only active subscriptions determine priority; pause removes that demand.
        tier = func.coalesce(
            select(func.min(case(
                # Guests' work (``iirp.guest.requests``) after the owner's and the daily updates.
                (Batch.trigger == "guest", case((owner_waits, func.least(GUEST_TIER, Job.priority)),
                                                else_=GUEST_TIER)),
                ((Batch.trigger == "manual") & Batch.kind.in_(("sec_latest", "market_quotes")), -20),
                # Updating all long-term series on request: after the home quotes, before backfill.
                (Batch.params["refresh"].astext == "all", 5),
                (Batch.params["long_prices"].astext == "true", 60),
                (Batch.trigger == "manual", -10),
                (Batch.kind.in_(("sec_latest", "market_quotes")), 0),
                ((Batch.kind == "sec_history") & Batch.params["issuer_id"].astext.is_(None) & Batch.params["owner_id"].astext.is_(None), 30),
                (Batch.policy_key.in_(("backup", "maintenance")), 50),
                (Batch.trigger == "manual", 10), else_=30,
            )))
            .select_from(BatchJob)
            .join(RequestScope, RequestScope.id == BatchJob.scope_id)
            .join(Batch, Batch.id == RequestScope.batch_id)
            .where(BatchJob.job_id == Job.id, BatchJob.active.is_(True),
                   Batch.requested_action.is_(None),
                   Batch.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT", "PARTIAL")))
            .correlate(Job).scalar_subquery(),
            Job.priority,
        )
        filing_recency = (
            select(func.coalesce(Filing.accepted_at, cast(Filing.filing_date, DateTime(timezone=True))))
            .where(Filing.accession == Job.target["accession"].astext)
            .correlate(Job).scalar_subquery()
        )
        sec_preferred = None
        if prefer_latest:
            running = set(s.scalars(select(Job.kind).where(
                Job.kind.in_(("sec_discover", "sec_document")), ~Job.id.in_(manual_links),
                Job.status == "RUNNING", Job.lease_token.is_not(None), Job.lease_until > now())))
            if "sec_discover" in running and "sec_document" not in running:
                sec_preferred = "sec_document"
            elif "sec_document" in running:
                sec_preferred = "sec_discover"
            else:
                last_kind = _last_sec_kind(s)
                sec_preferred = "sec_document" if last_kind == "sec_discover" else "sec_discover"
        if allowed_kinds is not None:
            query = query.where(Job.kind.in_(allowed_kinds))
        # A preferred lane with no claimable work cannot set the history turn:
        # otherwise an endless latest discovery stream can hide quarterly scans.
        if sec_preferred and s.scalar(
            query.with_only_columns(Job.id)
            .where(Job.kind == sec_preferred,
                   Job.status.in_(("QUEUED", "RETRY_WAIT")),
                   Job.requested_action.is_(None), Job.available_at <= now())
            .limit(1)
        ) is None:
            sec_preferred = ("sec_document" if sec_preferred == "sec_discover"
                             else "sec_discover")
        # Alternate latest and aged history within the preferred SEC kind.
        # A bounded planner can enqueue the next historical document only after
        # earlier ones finish. Requiring each new wave to wait an hour leaves a
        # full document queue idle behind a continuous latest discovery stream.
        history_wait = timedelta(minutes=2)
        # The tier alone would starve old quarterly scans and documents while
        # latest work keeps arriving; filing recency would starve old documents
        # even after lifting their tier. Manual demand retains its negative tier.
        effective_tier = tier
        history_first = Job.priority * 0 + 1
        if sec_preferred:
            # Claim-time class is stored with the job. Current batch links can
            # change later, so they cannot classify an earlier shared claim.
            # Keep the stamp key literal so PostgreSQL can use the partial
            # expression index under prepared/generic plans. This is a fixed
            # internal key, never derived from request data.
            claimed_stamp = literal_column("job.checkpoint ->> '_queue_sec_claimed_at'")
            last_served = s.scalar(
                select(Job.checkpoint["_queue_sec_class"].astext)
                .where(Job.kind == sec_preferred,
                       Job.checkpoint["_queue_sec_class"].astext.in_(("latest", "history")),
                       claimed_stamp.is_not(None))
                .order_by(claimed_stamp.desc())
                .limit(1)
            )
            # If there is no claimable latest job of this kind, an empty
            # latest turn must not let another kind's tier-0 work starve it.
            latest_links = (
                select(BatchJob.job_id)
                .join(RequestScope, RequestScope.id == BatchJob.scope_id)
                .join(Batch, Batch.id == RequestScope.batch_id)
                .where(BatchJob.active.is_(True), Batch.trigger == "automatic",
                       Batch.kind == "sec_latest", Batch.requested_action.is_(None),
                       Batch.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT", "PARTIAL")))
            )
            latest_of_kind = s.scalar(
                query.with_only_columns(Job.id)
                .where(Job.kind == sec_preferred, Job.id.in_(latest_links),
                       Job.status.in_(("QUEUED", "RETRY_WAIT")),
                       Job.requested_action.is_(None), Job.available_at <= now())
                .limit(1)
            )
            if last_served == "latest" or latest_of_kind is None:
                aged_history = ((Job.kind == sec_preferred) & (tier >= 30)
                                & (Job.created_at <= now() - history_wait))
                effective_tier = case((aged_history, 0), else_=tier)
                history_first = case((aged_history, 0), else_=1)
        job = s.scalar(
            query.where(
                Job.status.in_(("QUEUED", "RETRY_WAIT")),
                Job.requested_action.is_(None),
                Job.available_at <= now(),
            )
            .order_by(
                effective_tier,
                history_first,
                # On a history turn, take the oldest waiting job before filing
                # recency; otherwise fresh filings could starve old ones.
                case((history_first == 0, Job.created_at), else_=None).asc().nulls_last(),
                # Bounded SEC lanes give discovery and document publication turns.
                # Manual/shared-manual tier still wins before this preference.
                case((Job.kind == sec_preferred, 0), else_=1) if sec_preferred else Job.priority * 0,
                case(((Job.kind == "sec_discover") & (Job.target["mode"].astext == "latest")
                      & Job.target["cursor"].astext.is_(None), 0), else_=1),
                case((Job.kind == "sec_document", filing_recency), else_=None).desc().nulls_last(),
                case(((Job.kind == "sec_discover") & (Job.target["mode"].astext == "latest")
                      & Job.target["cursor"].astext.is_(None), Job.target["end_date"].astext), else_=None).desc().nulls_last(),
                case(((Job.kind == "sec_discover") & (Job.target["mode"].astext == "latest")
                      & Job.target["cursor"].astext.is_(None), Job.created_at), else_=None).desc().nulls_last(),
                Job.priority - func.floor(func.extract("epoch", now() - Job.created_at) / 60),
                Job.created_at,
            )
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if job is None:
            return None
        if job.kind in ("sec_discover", "sec_document"):
            demand = s.execute(
                select(Batch.trigger, Batch.kind)
                .select_from(BatchJob)
                .join(RequestScope, RequestScope.id == BatchJob.scope_id)
                .join(Batch, Batch.id == RequestScope.batch_id)
                .where(BatchJob.job_id == job.id, BatchJob.active.is_(True),
                       Batch.requested_action.is_(None),
                       Batch.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT", "PARTIAL")))
                .order_by(case((Batch.trigger == "manual", 0),
                               (Batch.kind == "sec_latest", 1), else_=2))
                .limit(1)
            ).first()
            demand_class = ("manual" if demand and demand.trigger == "manual" else
                            "latest" if demand and demand.kind == "sec_latest" else
                            "history" if demand and demand.kind == "sec_history" else "other")
            job.checkpoint = {**(job.checkpoint or {}),
                              "_queue_sec_class": demand_class,
                              "_queue_sec_claimed_at": now().isoformat()}
        job.status, job.lease_token = "RUNNING", str(uuid.uuid4())
        job.lease_until = now() + timedelta(seconds=30)
        job.heartbeat_at = job.updated_at = now()
        job.started_at = job.started_at or now()
        job.attempts += 1
        s.flush()
        return job


# Provider lanes, not all background work, yield to a manual request.
SOURCE_LANES = (
    ("sec_discover", "sec_document", "sec_identity", "sec_earnings", "sec_earnings_document"),
    ("market_identity", "market_history", "market_long_history", "market_quote", "market_stock_quotes", "market_earnings"),
)


def source_lanes():
    from iirp.extensions import job_specs

    extras = job_specs()
    return tuple((*kinds, *(kind for kind, spec in extras.items() if spec.lane == lane))
                 for lane, kinds in zip(("sec", "market"), SOURCE_LANES, strict=True))


class ManualPriorityYield(Exception):
    """A source child must stop before its automatic job is returned to the queue."""


def should_yield_to_manual(job):
    kinds = next((lane for lane in source_lanes() if job.kind in lane), None)
    if kinds is None:
        return False
    with session() as s:
        # A shared download serving manual demand is already foreground work.
        manual_ids = _manual_links().subquery()
        if s.scalar(select(manual_ids.c[0]).where(manual_ids.c[0] == job.id).limit(1)):
            return False
        return s.scalar(select(Job.id).where(Job.id.in_(select(manual_ids.c[0])),
            Job.kind.in_(kinds), Job.id != job.id,
            Job.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT")),
            Job.requested_action.is_(None), Job.available_at <= now(),
        ).limit(1)) is not None


def fenced(
    job,
    *,
    done=None,
    checkpoint=None,
    result=None,
    source=None,
    coverage=None,
    status=None,
    error=None,
    retry_seconds=None,
    acknowledge_control=True,
    business_write=None,
    lock_links=True,
):
    """Every visible result and file reference commits under the same lease+control fence.

    A business write first locks the batches and scopes subscribed to the job.
    ``lock_links=False`` is only for a write that touches nothing but the job row.
    """
    from iirp.jobs.scope_locks import mark, traced

    linked = business_write is not None and lock_links
    with traced(job) as trace, session() as s, s.begin():
        if linked:
            mark(s, "commit", job.kind)
        if linked and job.kind == "research_compute":
            from iirp.analysis.shared_compute import lock_subscribers
            lock_subscribers(s, job.id)
        if linked:
            from iirp.models import BatchJob, RequestScope
            # Planners and completions both lock scope -> job. Reading a stale
            # JSON checkpoint then replacing it could otherwise lose a cursor.
            trace.waiting()
            trace.locked(list(s.scalars(select(RequestScope)
                .join(BatchJob, BatchJob.scope_id == RequestScope.id)
                .where(BatchJob.job_id == job.id, BatchJob.active.is_(True))
                .order_by(RequestScope.id).with_for_update(of=RequestScope))))
        current = s.get(Job, job.id, with_for_update=(
            {"key_share": True} if job.kind == "research_compute" else True
        ))
        if (
            not current
            or current.lease_token != job.lease_token
            or not current.lease_until
            or current.lease_until <= now()
        ):
            note_outcome(job.id, "LEASE_LOST")
            return False
        if current.requested_action:
            if not acknowledge_control:
                return False
            current.status = (
                "CANCELLED" if current.requested_action in ("cancel", "batch_cancel") else "PAUSED"
            )
            current.lease_token = current.lease_until = None
            current.updated_at = now()
            if current.status == "CANCELLED":
                current.finished_at = now()
            from iirp.jobs.signals import signal_job
            signal_job(s, current.id)
            note_outcome(job.id, current.status)
            return False
        if current.control_version != job.control_version:
            note_outcome(job.id, "LEASE_LOST")
            return False
        current.heartbeat_at = current.updated_at = now()
        current.lease_until = now() + timedelta(seconds=30)
        if source:
            from iirp.storage.objects import register_object

            register_object(s, source)
        if business_write is not None:
            business_write(s, current)
        if coverage:
            s.execute(
                insert(Coverage)
                .values(**coverage)
                .on_conflict_do_update(
                    index_elements=[Coverage.provider, Coverage.target], set_=coverage
                )
            )
        if done is not None:
            current.progress_done = done
        if checkpoint is not None:
            # Worker progress may replace its checkpoint; retain scheduler
            # history needed to rotate shared SEC demands on later claims.
            queue_stamp = {key: value for key, value in (current.checkpoint or {}).items()
                           if key in QUEUE_KEYS}
            current.checkpoint = {**checkpoint, **queue_stamp}
        if result is not None:
            current.result = result
        if status:
            current.status, current.error = status, error
            current.lease_token = current.lease_until = None
            if LEASE_LOST in (current.checkpoint or {}):
                # Ending or waiting on its own breaks a row of lost leases.
                current.checkpoint = {key: value for key, value in current.checkpoint.items()
                                      if key != LEASE_LOST}
            if status in TERMINAL:
                current.finished_at = now()
            if retry_seconds is not None:
                current.available_at = now() + timedelta(seconds=retry_seconds)
        if current.lease_token is None:
            from iirp.jobs.signals import signal_job
            signal_job(s, current.id)
            note_outcome(job.id, current.status)
        return True


def renewing(job, work, keep=None):
    """``work()`` in a thread while this one renews the job's lease every ``RENEW_SECONDS``,
    for a step longer than the lease with no write of its own to renew it. ``keep()``, when
    given, runs after each renewal for another lease the step holds (an idle-window
    participant's); its result is not checked: the next write fenced by that lease is.

    None when the lease is lost or a pause or cancel is requested meanwhile (the caller
    acknowledges it with ``fenced(job)``). The thread is waited for however this returns or
    raises, so its memory is released before the caller goes on.
    """
    outcome = {}

    def target():
        try:
            outcome["value"] = work()
        except BaseException as exc:
            outcome["error"] = exc

    thread = threading.Thread(target=contextvars.copy_context().run, args=(target,),
                              name=f"renewing-{job.kind}", daemon=True)
    thread.start()
    try:
        while thread.is_alive():
            thread.join(RENEW_SECONDS)
            if thread.is_alive() and not fenced(job, acknowledge_control=False):
                return None
            if thread.is_alive() and keep is not None:
                keep()
    finally:
        thread.join()
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]


def lease_valid(job):
    """Read-only preflight; facts still require the locking ``fenced`` commit.

    Provider supervisors can check control between heartbeats without writing a
    new lease on every response-file poll.
    """
    with session() as s:
        return s.scalar(select(Job.id).where(
            Job.id == job.id, Job.lease_token == job.lease_token,
            Job.lease_until > now(), Job.control_version == job.control_version,
            Job.requested_action.is_(None),
        )) is not None


def heartbeat(worker_id, *, connection=None, seen=None):
    seen = seen or now()
    statement = (
        insert(WorkerHeartbeat)
        .values(id=worker_id, last_seen=seen)
        .on_conflict_do_update(index_elements=[WorkerHeartbeat.id], set_={"last_seen": seen})
    )
    if connection is not None:
        connection.execute(statement)
    else:
        with session() as s, s.begin():
            s.execute(statement)
