"""Automatic schedules: SEC polling cadence, the weekly backup and daily maintenance demands."""

import uuid
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import func, select, text, tuple_

from iirp import overview_snapshots, page_snapshots, stored_preferences
from iirp.analysis import seasonal_defaults
from iirp.analysis.calendar import ET, sessions
from iirp.clock import elapsed, local_time
from iirp.config import refresh
from iirp.db import session
from iirp.jobs.isolation import FAILURES, isolated
from iirp.jobs.providers import sec_configured
from iirp.jobs.strategy_failures import clear_failures, record_failure
from iirp.market import company_size
from iirp.messages import msg
from iirp.models import (
    ACTIVE,
    Batch,
    BatchJob,
    CollectionStrategy,
    Filing,
    Job,
    RequestReceipt,
    RequestScope,
    now,
)


def sec_workday(day):
    from pandas.tseries.holiday import USFederalHolidayCalendar

    return day.weekday() < 5 and not len(USFederalHolidayCalendar().holidays(start=day, end=day))


def sec_poll_seconds(stamp):
    cadence = refresh()["sec"]
    current = stamp.astimezone(ET)
    if not sec_workday(current.date()):
        return cadence["non_business_seconds"]
    minute = current.hour * 60 + current.minute
    if not 360 <= minute < 1320:
        return cadence["night_seconds"]
    if not sessions(current.date(), current.date()) or minute < 570:
        return cadence["premarket_seconds"]
    return cadence["session_seconds"]


def _has_running(s, key, kind=None):
    query = select(Batch.id).where(
        Batch.policy_key == key,
        Batch.requested_action.is_(None),
        Batch.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT")),
    )
    if kind:
        query = query.where(Batch.kind == kind)
    return s.scalar(query.limit(1)) is not None


def _maintenance_batch(s, policy, request_id):
    from iirp.jobs.batches import add_job
    from iirp.market.yahoo import digest

    params = {
        "kind": "maintenance",
        "purpose": msg("maintenance.purpose.backup" if policy == "backup" else "maintenance.purpose.clean"),
    }
    key = digest(params)
    batch = Batch(
        request_id=request_id,
        scope_key=key,
        kind="maintenance",
        title=params["purpose"],
        params=params,
        trigger="automatic",
        policy_key=policy,
    )
    s.add(batch)
    s.flush()
    s.add(RequestReceipt(request_id=request_id, batch_id=batch.id, scope_key=key))
    scope = RequestScope(batch_id=batch.id, symbol="maintenance")
    s.add(scope)
    s.flush()
    add_job(
        s,
        scope,
        "maintenance_backup" if policy == "backup" else "maintenance_clean",
        {"round": request_id},
        50,
    )


def _history_waiting(s, batch):
    """Terminal gaps release the scheduler; durable work and user controls do not."""
    from iirp.jobs.batches import BUSINESS_KINDS, advisory
    from iirp.jobs.signals import signal_job
    from iirp.market.yahoo import digest

    if batch.status in ("SUCCEEDED", "CANCELLED"):
        return False
    if batch.requested_action or batch.status in ("PAUSED", "PAUSE_REQUESTED", "CANCEL_REQUESTED"):
        return True
    jobs = list(s.scalars(select(Job).join(BatchJob, BatchJob.job_id == Job.id)
        .join(RequestScope, RequestScope.id == BatchJob.scope_id)
        .where(RequestScope.batch_id == batch.id, BatchJob.active.is_(True),
               Job.status.in_(("FAILED", "PARTIAL", "QUEUED", "RUNNING", "RETRY_WAIT",
                               "PAUSED", "PAUSE_REQUESTED", "CANCEL_REQUESTED")))))
    def can_retry(job):
        if job.attempts >= 3 or job.requested_action:
            return False
        if job.status == "FAILED":
            return job.kind in {"sec_document", "sec_discover"}
        return (job.kind == "sec_discover" and job.status == "PARTIAL"
                and job.checkpoint.get("sec_scan", {}).get("reason") in {
                    "index_not_current_to_end", "index_not_ready"})

    retryable = [job for job in jobs if can_retry(job)]
    # Exception failures and unpublished indexes share ordinary planner capacity.
    # Leave the batch pending when another planner owns that reservation.
    if retryable and not s.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"),
            {"key": int(digest(["planner_capacity"])[:15], 16)}):
        return True
    capacity = max(0, 32 - s.scalar(select(func.count()).select_from(Job).where(
        Job.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT")),
        Job.kind.in_(BUSINESS_KINDS), Job.priority != 0))) if retryable else 0
    for job in retryable:
        if capacity <= 0:
            return True
        # Reuse the original work key, attempt counter and subscriptions. The
        # same lock as add_job/control prevents a competing equivalent retry.
        advisory(s, ["work", job.idempotency_key])
        s.refresh(job, with_for_update=True)
        if not can_retry(job):
            continue
        if s.scalar(select(Job.id).where(Job.idempotency_key == job.idempotency_key,
                Job.id != job.id, Job.status.in_(ACTIVE)).limit(1)):
            continue
        job.status, job.finished_at = "RETRY_WAIT", None
        delay = (3600 if job.kind == "sec_discover" else 60) * 2 ** max(0, job.attempts - 1)
        job.available_at = now() + timedelta(seconds=delay)
        signal_job(s, job.id)
        capacity -= 1
    if batch.status in ("QUEUED", "RUNNING", "RETRY_WAIT"):
        return True  # Includes discovery/document work not yet planned.
    return any(job.status in ("QUEUED", "RUNNING", "RETRY_WAIT", "PAUSED", "PAUSE_REQUESTED", "CANCEL_REQUESTED")
               for job in jobs)


def _reconciled(s, batch):
    """Whether a round left its window reconciled.

    A partial round still did when every index scan succeeded and no filing dated
    inside the window is left unparsed: a failed re-check of an already parsed
    filing leaves nothing missing. Filings that are still unparsed, including
    ones the source no longer serves, keep the round incomplete.
    """
    from datetime import date

    if batch.status == "SUCCEEDED":
        return True
    if batch.status != "PARTIAL":
        return False
    linked = (select(Job.id).join(BatchJob, BatchJob.job_id == Job.id)
              .join(RequestScope, RequestScope.id == BatchJob.scope_id)
              .where(RequestScope.batch_id == batch.id, BatchJob.active.is_(True)))
    scanned = s.scalar(linked.where(Job.kind == "sec_discover").limit(1))
    unfinished = s.scalar(linked.where(Job.kind != "sec_document",
                                       Job.status != "SUCCEEDED").limit(1))
    if not scanned or unfinished:
        return False
    start, end = (date.fromisoformat(batch.params[key]) for key in ("start_date", "end_date"))
    unparsed = select(Filing.accession).where(
        Filing.visible.is_(True), Filing.current_version.is_(None),
        Filing.filing_date.between(start, end))
    return s.scalar(unparsed.limit(1)) is None


def _record_history_round(s, options, batch):
    """Keep attempted ranges separate from success so terminal gaps remain visible."""
    from datetime import date

    if batch.status == "CANCELLED":
        return
    initial = not (options.get("history_start") or options.get("history_attempted_start"))
    for prefix in (("history", "history_attempted") if batch.status == "SUCCEEDED" else ("history_attempted",)):
        for suffix, combine in (("start", min), ("end", max)):
            key, value = f"{prefix}_{suffix}", batch.params[f"{suffix}_date"]
            options[key] = str(combine(date.fromisoformat(options[key]), date.fromisoformat(value))) if options.get(key) else value
    week = batch.created_at.astimezone(ET).strftime("%G-W%V")
    if initial or batch.params.get("intent") == "refresh":
        options["sec_weekly_attempted"] = max(options.get("sec_weekly_attempted", ""), week)
        if _reconciled(s, batch):
            options["sec_weekly"] = max(options.get("sec_weekly", ""), week)
            previous = options.get("sec_weekly_completed_at")
            completed = max(batch.updated_at, datetime.fromisoformat(previous)) if previous else batch.updated_at
            options["sec_weekly_completed_at"] = completed.isoformat()


def _history_candidates(s, options, *, daily=False):
    """Read automatic rounds once, in stable creation order, after the saved cursor."""
    query = select(Batch).where(
        Batch.kind == "sec_history", Batch.policy_key == "sec", Batch.trigger == "automatic",
        Batch.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT", "PAUSED", "PAUSE_REQUESTED", "PARTIAL", "FAILED")),
    )
    query = query.where(Batch.params["daily_indexes"].astext == "true" if daily
                        else Batch.params["daily_indexes"].astext.is_distinct_from("true"))
    cursor = options.get("sec_daily_checked_through" if daily else "history_checked_through")
    if cursor:
        query = query.where(tuple_(Batch.created_at, Batch.id) >
                            tuple_(datetime.fromisoformat(cursor[0]), cursor[1]))
    return list(s.scalars(query.order_by(Batch.created_at, Batch.id)))


def _sec_schedule(s, policy, current, request_id):
    from datetime import date

    from iirp.jobs.auto_update import ensure_fresh_in_session
    from iirp.jobs.batches import _create, product_preferences, scope_range
    from iirp.sec.planning import _sec_recent_days
    from iirp.sec.retries import retry_server_errors

    ensure_fresh_in_session(s, {"sources": ["sec"], "reason": "scheduler"})
    saved = stored_preferences.saved(s)
    preferences = {**product_preferences(), **(saved.values if saved else {})}
    options = dict(policy.options)
    policy.next_run_at = elapsed(current, timedelta(seconds=sec_poll_seconds(current)))
    retry_server_errors(s, current)
    from iirp.sec.reconcile import schedule_missing_days

    if schedule_missing_days(s, options, preferences, current, request_id):
        policy.options = options
        return
    pending_id = options.pop("history_pending_batch", None)
    pending = s.get(Batch, pending_id) if pending_id else None
    # A pending round can be older than the cursor and must always be checked.
    if pending:
        if _history_waiting(s, pending):
            policy.options = {**options, "history_pending_batch": pending.id}
            return
        _record_history_round(s, options, pending)
    for batch in _history_candidates(s, options):
        if not pending or batch.id != pending.id:
            if _history_waiting(s, batch):
                policy.options = {**options, "history_pending_batch": batch.id}
                return
            _record_history_round(s, options, batch)
        options["history_checked_through"] = [batch.created_at.isoformat(), batch.id]
    if not preferences.get("automatic_history", True):
        policy.options = options
        return
    first, _ = scope_range({"kind": "sec_history", "history_months": preferences["history_months"]})
    local = current.astimezone(ET)
    end = _sec_recent_days(local.date() - timedelta(days=1), 1)[0]
    starts = [options[key] for key in ("history_start", "history_attempted_start") if options.get(key)]
    ends = [options[key] for key in ("history_end", "history_attempted_end") if options.get(key)]
    previous_first, previous_end = min(starts, default=None), max(ends, default=None)
    start, target_end, intent = first, end, "fetch"
    weekly_key = local.strftime("%G-W%V")
    due = not previous_first
    if previous_end and end > date.fromisoformat(previous_end):
        # Recent missing days precede any earlier extension requested in preferences.
        start = max(first, date.fromisoformat(previous_end) + timedelta(days=1))
        due = True
    elif previous_first and first < date.fromisoformat(previous_first):
        target_end = min(end, date.fromisoformat(previous_first) - timedelta(days=1))
        due = True
    elif max(options.get("sec_weekly", ""), options.get("sec_weekly_attempted", "")) != weekly_key:
        due, intent = True, "refresh"
    if due and start <= target_end:
        batch, _ = _create(s, {
            "kind": "sec_history", "request_id": request_id + ":history",
            "purpose": msg("sec.purpose.history" if intent == "fetch" else "sec.purpose.weekly"),
            "start_date": str(start), "end_date": str(target_end),
            "history_months": preferences["history_months"], "intent": intent,
        }, trigger="automatic", policy_key="sec")
        options["history_pending_batch"] = batch.id
    policy.options = options


def _market_steps(s):
    market_policy = s.get(CollectionStrategy, "market")
    if market_policy and market_policy.enabled:
        schedule_indices(s)


def _long_prices(s):
    from iirp.market.long_prices import schedule

    schedule(s)


def _market_freshness(s):
    from iirp.jobs.auto_update import ensure_fresh_in_session

    ensure_fresh_in_session(s, {"sources": ["market"], "reason": "scheduler"})


def _run_policy(s, policy, current):
    request_id = f"auto:{policy.key}:{uuid.uuid4()}"
    if policy.key == "sec" and not sec_configured():
        # Stay enabled but idle: no SEC history round without a real contact.
        policy.next_run_at = elapsed(current, timedelta(minutes=5))
        return
    if policy.key == "sec":
        _sec_schedule(s, policy, current, request_id)
    elif policy.key == "market":
        # Prices are a 24-hour cache fetched on demand; home quotes
        # refresh while shown. Nothing is scheduled for this key.
        policy.next_run_at = None
    elif policy.key in ("backup", "maintenance"):
        if not _has_running(s, policy.key):
            _maintenance_batch(s, policy.key, request_id)
        policy.next_run_at = next_maintenance_run(policy.key, current)
    policy.last_run_at = current


def schedule_tick():
    """Each core and optional schedule is isolated: one failure backs off alone."""
    from iirp.extensions import schedules
    from iirp.jobs.batches import defaults
    from iirp.jobs.preferences import resume_switched

    with session() as s, s.begin():
        # First, while this transaction holds no lock: each batch resumes in its own.
        isolated(s, "resume_switched", lambda _s: resume_switched())
        isolated(s, "defaults", defaults)
        isolated(s, "market", _market_steps)
        isolated(s, "long_prices", _long_prices)
        isolated(s, "market_freshness", _market_freshness)
        isolated(s, "overview_snapshots", overview_snapshots.schedule)
        isolated(s, "page_snapshots", page_snapshots.schedule)
        isolated(s, "company_size", company_size.schedule)
        isolated(s, "seasonal_defaults", seasonal_defaults.schedule)
        for extension_schedule in schedules():
            # Each optional feature contributes at most one schedule function.
            isolated(s, f"extension:{extension_schedule.__module__}", extension_schedule)
        current = now()
        strategies = s.scalars(
            select(CollectionStrategy)
            .where(CollectionStrategy.enabled.is_(True), CollectionStrategy.next_run_at <= current)
            .with_for_update(skip_locked=True)
        ).all()
        for policy in strategies:
            name = f"policy:{policy.key}"
            before = FAILURES.get(name)
            delay = isolated(s, name, _run_policy, policy, current)
            if delay is None:
                policy.options = clear_failures(policy.options)
                continue
            # The rolled-back policy keeps its schedule state; only its next
            # attempt moves, durably, so a restart does not retry at once.
            policy.next_run_at = elapsed(current, timedelta(seconds=delay))
            # Each failed attempt stores a new entry; the same entry means the
            # step only waited out its backoff and did not run.
            if FAILURES.get(name) is not before:
                code = FAILURES[name].code
                policy.options = record_failure(policy.options, code, current)


def next_maintenance_run(key, current):
    """Backups run weekly, Sunday 03:30 ET: most data can be downloaded again, so a
    weekly copy with a restore check is enough. Maintenance runs daily at 04:30 ET."""
    day = current.astimezone(ET).date()
    if key == "backup":
        day += timedelta(days=(6 - day.weekday()) % 7)
    clock = time(3, 30) if key == "backup" else time(4, 30)
    due = local_time(day, clock, ET)
    if due.astimezone(timezone.utc) <= current.astimezone(timezone.utc):
        due = local_time(day + timedelta(days=7 if key == "backup" else 1), clock, ET)
    return due


def schedule_indices(s):
    """One durable request per index at its fixed weekly time, serialized across coordinators."""
    from sqlalchemy import text

    from iirp.market import membership_history
    from iirp.market.constituents import due_indices, enqueue
    from iirp.market.yahoo import digest

    key = int(digest(["index_constituents"])[0:15], 16)
    if not s.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": key}):
        return
    enqueue(s, due_indices(s))
    membership_history.enqueue(s)
