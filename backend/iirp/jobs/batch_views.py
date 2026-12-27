"""Read-only batch views: per-scope progress, batch lists and their jobs."""

import base64
import json
from collections import defaultdict
from datetime import datetime

from sqlalchemy import DateTime, and_, case, cast, func, literal, or_, select, text, tuple_

from iirp import stored_preferences
from iirp.db import session
from iirp.jobs.tallies import job_counts
from iirp.market.cache import coverage_for
from iirp.messages import NotFoundError, UserError, msg
from iirp.models import (
    ACTIVE,
    AnalysisRequest,
    Batch,
    BatchJob,
    Job,
    RequestScope,
    Security,
    now,
)


def linked_jobs(s, scope_id):
    return s.scalars(
        select(Job).join(BatchJob, BatchJob.job_id == Job.id).where(BatchJob.scope_id == scope_id)
    ).all()


def scope_progress(scope, jobs, *, active_job_ids=None, planning_error=None,
                   planning_retry_at=None, batch_status=None):
    from iirp.jobs.auto_update import STAGE_OTHER, STAGES

    stamp = now()

    def executing(job):
        return bool(
            job.status == "RUNNING" and job.lease_token and job.lease_until
            and job.lease_until > stamp
        )

    active = sorted(
        (
            j for j in jobs
            if j.status in ACTIVE and (active_job_ids is None or j.id in active_job_ids)
        ),
        key=lambda j: (not executing(j), j.priority, j.created_at),
    )
    job = active[0] if active else None
    stage = STAGES.get(job.kind, STAGE_OTHER) if job else None
    if job and not executing(job):
        source = ("SEC" if job.kind in {"sec_discover", "sec_document", "sec_identity"}
                  else "Yahoo" if job.kind in {"market_identity", "market_history", "market_quote"}
                  else msg("stage.source.local"))
        stage = (msg("stage.waiting_retry", stage=stage) if job.status == "RETRY_WAIT"
                 else msg("stage.waiting_channel", source=source, stage=stage))
    progress_times = [j.finished_at for j in jobs if j.finished_at and j.status == "SUCCEEDED"]
    checkpoint = scope.checkpoint or {}
    planning_error = planning_error or checkpoint.get("planning_conflict")
    # Diagnostics survive control actions, but only the durable planner schedule
    # authorizes a retry. A shared job's activity belongs to its active demands.
    control_stage = {
        "PAUSE_REQUESTED": msg("batch.control.pause_requested"),
        "CANCEL_REQUESTED": msg("batch.control.cancel_requested"),
        "PAUSED": msg("batch.control.paused"),
        "CANCELLED": msg("batch.control.cancelled"),
    }.get(batch_status)
    retry_at = planning_retry_at.isoformat() if planning_retry_at and not control_stage else None
    planning_reason = (
        "batch.planning.timeout" if planning_error and planning_error.get("sqlstate") == "57014"
        else "batch.planning.conflict" if planning_error and planning_error.get("sqlstate") in {"55P03", "40001", "40P01"}
        else "batch.planning.error" if planning_error
        else None
    )
    activity_status = scope.status
    if scope.status in ("RUNNING", "QUEUED", "WAITING", "RETRY_WAIT"):
        activity_status = (
            "RUNNING" if job and executing(job)
            else job.status if job and job.status != "RUNNING"
            else "WAITING"
        )
    return {
        "activity_status": batch_status if control_stage else activity_status,
        "stage": control_stage or (msg(planning_reason) if planning_error and retry_at
                                  # Collection progress describes active work only; a finished scope
                                  # reports its own outcome rather than a stale estimate.
                                  else (job and checkpoint.get("progress_message")) or (
                                      stage if job else msg("batch.scope_done") if scope.status == "READY"
                                      else scope.wait_reason or msg("batch.waiting_jobs"))),
        "current_target": {
            k: v
            for k, v in job.target.items()
            if k
            in (
                "symbol",
                "accession",
                "form",
                "start_date",
                "end_date",
                "filing_date",
                "accepted_at",
            )
        }
        if job and not control_stage
        else {},
        "acquired_sessions": checkpoint.get("acquired_sessions"),
        "expected_sessions": checkpoint.get("expected_sessions"),
        "discovered": checkpoint.get("discovered_count"),
        "parsed": checkpoint.get("parsed_count"),
        "pending": checkpoint.get("unscheduled_documents"),
        "last_progress_at": max(progress_times).isoformat() if progress_times else None,
        "retry_at": None if control_stage else retry_at or (
            job.available_at.isoformat() if job and job.status == "RETRY_WAIT" else None),
        "planning_error": planning_error,
        "history_boundary_reached": checkpoint.get("history_boundary_reached", False),
        "event_count": checkpoint.get("event_count"),
        "ready_events": checkpoint.get("ready_events"),
        "required_ranges": checkpoint.get("required_ranges"),
    }


def _batch_activity_status():
    # RUNNING is the durable planner state, not evidence that a worker is
    # executing this demand. Read active shared links and a live fenced lease.
    executing = (
        select(RequestScope.batch_id)
        .join(BatchJob, BatchJob.scope_id == RequestScope.id)
        .join(Job, Job.id == BatchJob.job_id)
        .where(
            BatchJob.active.is_(True),
            Job.status == "RUNNING",
            Job.lease_token.is_not(None),
            Job.lease_until > func.now(),
        )
    )
    return case(
        ((Batch.status == "RUNNING") & Batch.id.not_in(executing), "WAITING"),
        else_=Batch.status,
    )


def batch_dismissed():
    """Whether the reader dismissed this batch and it has not changed since (jobs.batches)."""
    saved = stored_preferences.table()
    mark = (
        select(saved.c["values"]["dismissed_tasks"].op("->>")(Batch.id))
        .where(saved.c.id == 1)
        .scalar_subquery()
    )
    return func.coalesce(cast(mark, DateTime(timezone=True)) >= Batch.updated_at, False)


# Links read by one statement of a batch's detail: a history round links thousands of jobs to
# one scope, each a random read on a cold disk.
LINKS = 500
JOB_COLUMNS = (Job.id, Job.kind, Job.status, Job.priority, Job.target, Job.created_at,
               Job.available_at, Job.finished_at, Job.lease_token, Job.lease_until)


def _scope_jobs(s, batch_id):
    """Each scope's jobs, without their results, and the ids of those it still waits for."""
    jobs, waited = defaultdict(list), defaultdict(set)
    after = None
    while True:
        page = (select(BatchJob.scope_id, BatchJob.job_id, BatchJob.active)
                .join(RequestScope, RequestScope.id == BatchJob.scope_id)
                .where(RequestScope.batch_id == batch_id)
                .order_by(BatchJob.scope_id, BatchJob.job_id).limit(LINKS))
        if after is not None:
            page = page.where(tuple_(BatchJob.scope_id, BatchJob.job_id) > tuple_(*after))
        links = s.execute(page).all()
        found = {job.id: job for job in s.execute(
            select(*JOB_COLUMNS).where(Job.id.in_({link.job_id for link in links})))}
        for scope_id, job_id, active in links:
            if job_id not in found:
                continue  # Retention removed the link and its job since the page was read.
            jobs[scope_id].append(found[job_id])
            if active:
                waited[scope_id].add(job_id)
        if len(links) < LINKS:
            return jobs, waited
        after = links[-1][:2]


def batch_view(s, batch, *, activity_status=None):
    items = []
    scopes = s.scalars(select(RequestScope).where(RequestScope.batch_id == batch.id)
                       .order_by(RequestScope.symbol)).all()
    linked, waited = _scope_jobs(s, batch.id)
    securities = {row.id: row for row in s.scalars(select(Security).where(
        Security.id.in_({scope.security_id for scope in scopes if scope.security_id})))}
    for scope in scopes:
        jobs = linked[scope.id]
        security = securities.get(scope.security_id)
        # A long-term update lists every kept series over ten years; reading all their bars for
        # each task-list poll would take minutes, and the scope status already says enough.
        coverage = (
            coverage_for(s, security, scope.start_date, scope.end_date)
            if security and batch.kind not in ("market_quotes", "event_dates") and not batch.params.get("long_prices")
            else {
                "start_date": scope.start_date.isoformat() if scope.start_date else None,
                "end_date": scope.end_date.isoformat() if scope.end_date else None,
                "status": scope.status,
                "reasons": [scope.wait_reason] if scope.wait_reason else [],
            }
        )
        items.append(
            {
                "id": scope.id,
                "symbol": msg("scope.maintenance") if scope.symbol == "maintenance" else scope.symbol,
                "security_id": scope.security_id,
                "status": scope.status,
                "wait_reason": scope.wait_reason,
                "coverage": coverage,
                "jobs_done": sum(j.status == "SUCCEEDED" for j in jobs),
                "jobs_total": len(jobs),
                "progress": scope_progress(
                    scope, jobs, planning_error=batch.planning_error,
                    planning_retry_at=batch.planning_retry_at, batch_status=batch.status,
                    active_job_ids=waited[scope.id],
                ),
            }
        )
    return {
        **_batch_fields(batch),
        "analysis_id": s.scalar(
            select(AnalysisRequest.id).where(AnalysisRequest.batch_id == batch.id)
        ),
        "activity_status": activity_status
        or (
            s.scalar(select(_batch_activity_status()).where(Batch.id == batch.id))
            if batch.status == "RUNNING"
            else batch.status
        ),
        "price_range": batch.params.get("price_range"),
        "items": items,
    }


def _batch_fields(batch):
    return {
        "id": batch.id,
        "kind": batch.kind,
        "title": batch.title,
        "status": batch.status,
        "params": batch.params,
        "created_at": batch.created_at,
        "updated_at": batch.updated_at,
        "parent_id": batch.parent_id,
        "requested_action": batch.requested_action,
        # Updating all long-term series runs at automatic priority but was asked for by the user.
        "trigger": "manual" if batch.params.get("refresh") == "all" else batch.trigger,
        "policy_key": batch.policy_key,
    }


def _current_stages(s, batches):
    """The step each task-list row shows: the first ticker with a running job, else the first
    ticker, and that ticker's leading active job; two grouped reads for the whole page."""
    stamp = now()
    executing = and_(Job.status == "RUNNING", Job.lease_token.is_not(None), Job.lease_until > stamp)
    running = (
        select(BatchJob.job_id)
        .join(Job, Job.id == BatchJob.job_id)
        .where(BatchJob.scope_id == RequestScope.id, BatchJob.active.is_(True), executing)
        .exists()
    )
    scopes = {
        scope.batch_id: scope
        for scope in s.scalars(
            select(RequestScope)
            .where(RequestScope.batch_id.in_([batch.id for batch in batches]))
            .distinct(RequestScope.batch_id)
            .order_by(RequestScope.batch_id, running.desc(), RequestScope.symbol)
        )
    }
    # Only the leading active job decides the step (same order as scope_progress).
    leading = dict(
        s.execute(
            select(BatchJob.scope_id, Job)
            .join(Job, Job.id == BatchJob.job_id)
            .where(BatchJob.scope_id.in_([scope.id for scope in scopes.values()]),
                   BatchJob.active.is_(True), Job.status.in_(ACTIVE))
            .distinct(BatchJob.scope_id)
            .order_by(BatchJob.scope_id, case((executing, 0), else_=1), Job.priority, Job.created_at,
                      Job.id)
        ).tuples().all()
    ) if scopes else {}
    stages = {}
    for batch in batches:
        scope = scopes.get(batch.id)
        if scope is None:
            stages[batch.id] = None
            continue
        job = leading.get(scope.id)
        stages[batch.id] = scope_progress(
            scope, [job] if job else [], planning_error=batch.planning_error,
            planning_retry_at=batch.planning_retry_at, batch_status=batch.status,
        )["stage"]
    return stages


def batch_summaries(s, rows):
    """Task-list rows: totals and the current step from grouped reads, without per-ticker detail."""
    ids = [batch.id for batch, *_ in rows]
    scopes = {
        batch_id: (total, ready)
        for batch_id, total, ready in s.execute(
            select(
                RequestScope.batch_id,
                func.count(),
                func.count().filter(RequestScope.status == "READY"),
            )
            .where(RequestScope.batch_id.in_(ids))
            .group_by(RequestScope.batch_id)
        )
    }
    # Kept by the database as jobs and links change (``iirp.jobs.tallies``): reading every
    # linked job is a random read each, and a history round links tens of thousands.
    jobs = job_counts(s, ids)
    reasons = dict(
        s.execute(
            select(RequestScope.batch_id, RequestScope.wait_reason)
            .where(RequestScope.batch_id.in_(ids), RequestScope.wait_reason.is_not(None))
            .distinct(RequestScope.batch_id)
            .order_by(RequestScope.batch_id, RequestScope.symbol)
        ).all()
    )
    analyses = dict(
        s.execute(
            select(AnalysisRequest.batch_id, AnalysisRequest.id)
            .where(AnalysisRequest.batch_id.in_(ids))
        ).all()
    )
    stages = _current_stages(s, [batch for batch, *_ in rows]) if rows else {}
    summaries = []
    for batch, count, activity_status, dismissed in rows:
        scopes_total, scopes_ready = scopes.get(batch.id, (0, 0))
        jobs_total, jobs_done = jobs.get(batch.id, (0, 0))
        summaries.append({
            **_batch_fields(batch),
            "analysis_id": analyses.get(batch.id),
            "activity_status": activity_status,
            "history_count": count,
            "scopes_total": scopes_total,
            "scopes_ready": scopes_ready,
            "jobs_done": jobs_done,
            "jobs_total": jobs_total,
            "stage": stages[batch.id],
            "wait_reason": reasons.get(batch.id),
            "dismissed": dismissed,
        })
    return summaries


KIND_GROUPS = {
    "sec": ("sec_latest", "sec_history", "sec_filing", "sec_entity"),
    "prices": ("market_history", "market_quotes"),
    "events": ("event_dates",),
    "maintenance": ("maintenance",),
}


def _grouped_page(activity, dismissed, visible, chosen):
    """A category's rows with repeated automatic work grouped: the newest batch of each group
    and the group's size."""
    key = case(
        ((Batch.trigger == "automatic") & Batch.policy_key.is_not(None), func.concat(
            Batch.policy_key, ":", Batch.kind, ":", func.coalesce(Batch.params["purpose"].astext, ""),
            ":", func.coalesce(Batch.params["tickers"].astext, ""),
            ":", func.coalesce(Batch.params["issuer_id"].astext, ""),
            ":", func.coalesce(Batch.params["owner_id"].astext, ""))),
        else_=Batch.id,
    )
    ranking = select(
        Batch.id.label("batch_id"),
        activity.label("activity_status"),
        dismissed.label("dismissed"),
        func.row_number()
        .over(partition_by=key, order_by=[Batch.created_at.desc(), Batch.id.desc()])
        .label("position"),
        func.count().over(partition_by=key).label("history_count"),
    ).where(visible, chosen).subquery()
    return (
        select(Batch, ranking.c.history_count, ranking.c.activity_status, ranking.c.dismissed)
        .join(ranking, Batch.id == ranking.c.batch_id)
        .where(ranking.c.position == 1)
    )


def list_batches(category="all", cursor="", policy_key="", view="all", kind="all"):
    states = {
        "active": ["RUNNING", "PAUSE_REQUESTED", "CANCEL_REQUESTED", "QUEUED", "WAITING", "RETRY_WAIT"],
        "running": ["RUNNING", "PAUSE_REQUESTED", "CANCEL_REQUESTED"],
        "waiting": ["QUEUED", "WAITING", "RETRY_WAIT"],
        "attention": ["PAUSED", "FAILED", "PARTIAL"],
        "history": ["SUCCEEDED", "CANCELLED"],
    }
    if view not in {"all", "personal"}:
        raise UserError("batch.view_invalid")
    if category not in {"all", *states}:
        raise UserError("batch.category_invalid")
    if kind != "all" and kind not in KIND_GROUPS:
        raise UserError("batch.category_invalid")
    with session() as s:
        activity = _batch_activity_status()
        # Guests' work is theirs (``iirp.guest.requests``), not the owner's to act on.
        visible = (or_(Batch.trigger == "manual", Batch.params["refresh"].astext == "all")
                   if view == "personal" else Batch.trigger != "guest")
        if kind != "all":
            visible = and_(visible, Batch.kind.in_(KIND_GROUPS[kind]))
        # Unfinished work left untouched for a week is history, not something to act on, and so
        # is an item the reader dismissed until it changes again.
        recent = Batch.updated_at > func.now() - text("interval '7 days'")
        dismissed = batch_dismissed()
        def in_category(name):
            pending = and_(recent, ~dismissed)
            if name == "attention":
                return and_(activity.in_(states["attention"]), pending)
            if name == "history":
                set_aside = and_(activity.in_(states["attention"]), ~pending)
                return or_(activity.in_(states["history"]), set_aside)
            return activity.in_(states[name])
        # One pass over the visible batches counts every tab.
        tabs = [key for key in states if key != "active"]
        counted = s.execute(
            select(*(func.count().filter(in_category(key)) for key in tabs))
            .select_from(Batch).where(visible)
        ).one()
        counts = dict(zip(tabs, counted, strict=True))
        page_from = None
        if cursor:
            try:
                stamp, identifier = json.loads(base64.urlsafe_b64decode(cursor))
                boundary = datetime.fromisoformat(stamp)
                if boundary.tzinfo is None or not isinstance(identifier, str):
                    raise ValueError
            except (ValueError, TypeError, UnicodeError) as exc:
                raise UserError("batch.offset_invalid") from exc
            page_from = tuple_(Batch.created_at, Batch.id) < tuple_(boundary, identifier)
        limit = 50 if category == "all" else 15
        newest = [Batch.created_at.desc(), Batch.id.desc()]
        if category != "all" and not policy_key:
            query = _grouped_page(activity, dismissed, visible, in_category(category))
            if page_from is not None:
                query = query.where(page_from)
        else:
            # Each batch is its own row. Under the limit the server reads the state subqueries
            # only for the page's rows, after the sort, and the rows come from one scan.
            query = select(Batch, literal(1).label("history_count"), activity.label("activity_status"),
                           dismissed.label("dismissed")).where(visible)
            if category != "all":
                query = query.where(in_category(category))
            if policy_key:
                query = query.where(Batch.policy_key == policy_key)
            if page_from is not None:
                query = query.where(page_from)
        records = s.execute(query.order_by(*newest).limit(limit + 1)).all()
        next_cursor = None
        if len(records) > limit:
            last = records[limit - 1][0]
            next_cursor = base64.urlsafe_b64encode(
                json.dumps([last.created_at.isoformat(), last.id]).encode()
            ).decode()
        return {
            "items": batch_summaries(s, records[:limit]),
            "next_cursor": next_cursor,
            "counts": counts,
        }


def get_batch(batch_id):
    with session() as s:
        batch = s.get(Batch, batch_id)
        if not batch:
            raise NotFoundError("batch.not_found")
        return {"batch_id": batch.id, "reused": True, "batch": batch_view(s, batch)}


def batch_jobs(batch_id, cursor="", limit=50):
    from iirp.jobs.job_views import job_view

    if not 1 <= limit <= 100:
        raise UserError("batch.limit_invalid", min=1, max=100)
    with session() as s:
        if not s.get(Batch, batch_id):
            raise NotFoundError("batch.not_found")
        linked = select(BatchJob.job_id).join(RequestScope).where(RequestScope.batch_id == batch_id)
        query = select(Job).where(Job.id.in_(linked))
        if cursor:
            try:
                stamp, identifier = json.loads(base64.urlsafe_b64decode(cursor))
                boundary = datetime.fromisoformat(stamp)
                if boundary.tzinfo is None or not isinstance(identifier, str):
                    raise ValueError
            except (ValueError, TypeError, UnicodeError) as exc:
                raise UserError("batch.offset_invalid") from exc
            query = query.where(tuple_(Job.created_at, Job.id) > tuple_(boundary, identifier))
        rows = s.scalars(query.order_by(Job.created_at, Job.id).limit(limit + 1)).all()
        next_cursor = ""
        if len(rows) > limit:
            last = rows[limit - 1]
            next_cursor = base64.urlsafe_b64encode(
                json.dumps([last.created_at.isoformat(), last.id]).encode()
            ).decode()
        return {
            "items": [job_view(job) for job in rows[:limit]],
            "data": {"batch_id": batch_id, "next_cursor": next_cursor},
        }
