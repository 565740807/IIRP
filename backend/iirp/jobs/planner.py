"""Batch planning: turn each demand into provider and compute jobs as data arrives."""

import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import case, delete, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from iirp.db import busy_statement, engine, session
from iirp.jobs import batch_control
from iirp.jobs.batch_views import linked_jobs
from iirp.jobs.batches import BUSINESS_KINDS, add_job, defaults
from iirp.jobs.isolation import isolated
from iirp.jobs.registry import CORE_BATCHES
from iirp.jobs.scope_locks import SLOW_HOLD_SECONDS, ScopeBusy, mark
from iirp.jobs.timing import log_slow_call
from iirp.market.cache import coverage_for, current_cache
from iirp.market.yahoo import digest
from iirp.messages import msg
from iirp.models import (
    ACTIVE,
    AnalysisRequest,
    Batch,
    BatchJob,
    BatchPlanSignal,
    Job,
    RequestScope,
    Security,
    is_open_manual_batch,
    now,
)


def _plan_market(s, scope, batch, capacity):
    security = s.get(Security, scope.security_id)
    if security.status == "PENDING":
        job = add_job(
            s, scope, "market_identity", {"symbol": scope.symbol, "security_id": security.id}
        )
        scope.status = "FAILED" if job.status == "FAILED" else "RUNNING"
        scope.wait_reason = job.error
        return
    if batch.kind == "market_quotes":
        target = {
            "symbol": scope.symbol,
            "security_id": security.id,
            "start_date": str(scope.start_date),
            "end_date": str(scope.end_date),
            "round": batch.request_id,
        }
        if batch.params.get("history"):
            # The detail page's six months of daily bars (24-hour, kept with the quote).
            target["history"] = True
        saved_target = scope.checkpoint.get("quote_target")
        if not saved_target:
            shared = s.scalar(select(Job).where(Job.kind == "market_quote", Job.status.in_(ACTIVE),
                Job.target["security_id"].astext == security.id,
                Job.target["start_date"].astext == str(scope.start_date),
                Job.target["end_date"].astext == str(scope.end_date)).order_by(Job.created_at.desc()).limit(1))
            saved_target = shared.target if shared else target
            scope.checkpoint = {**scope.checkpoint, "quote_target": saved_target}
        job = add_job(s, scope, "market_quote", saved_target)
        scope.status = "READY" if job.status == "SUCCEEDED" else job.status
        scope.wait_reason = job.error
        return
    if security.status != "VERIFIED":
        scope.status, scope.wait_reason = "PARTIAL", msg("scope.identity_review_others")
        return
    from iirp.market.cache import ensure_prices, fetch_state

    ensured = ensure_prices(s, scope, security, scope.start_date, scope.end_date)
    status, reason = fetch_state(ensured)
    coverage = coverage_for(s, security, scope.start_date, scope.end_date)
    scope.checkpoint = {**scope.checkpoint, "acquired_sessions": coverage.get("valid_sessions", 0),
                        "expected_sessions": coverage.get("expected_sessions")}
    request = s.scalar(select(AnalysisRequest).where(AnalysisRequest.batch_id == batch.id))
    benchmark_reason = None
    if request and request.params.get("benchmark"):
        from iirp.analysis.benchmarks import plan_benchmark

        benchmark_reason = plan_benchmark(s, scope, request, scope.start_date, scope.end_date)
    sector_reason = None
    if request and request.params.get("sector_benchmark"):
        from iirp.analysis.sector_benchmarks import plan_sector
        sector_reason = plan_sector(s, scope, request, scope.start_date, scope.end_date)
    benchmark_reason = sector_reason or benchmark_reason
    scope.status, scope.wait_reason = status, reason
    if status == "READY":
        # Stock results do not wait for a benchmark; a paired result follows. They do wait
        # for a reference's session just closed (``long_prices.latest_job``): it takes one
        # short request, and computing before it would only be computed again. One waiting to
        # retry (the source backing off) is not waited for: the stock's result comes first.
        linked = [j for j in linked_jobs(s, scope.id) if j.status in ACTIVE]
        benchmark_fetching = any(j.kind in ("market_history", "market_identity", "market_long_history")
                                 for j in linked)
        latest_fetching = any(j.kind == "market_long_history" and j.status in ("QUEUED", "RUNNING")
                              for j in linked)
        if benchmark_fetching:
            scope.status = "RUNNING"
        elif benchmark_reason:
            scope.status, scope.wait_reason = "PARTIAL", benchmark_reason
        if not latest_fetching and _plan_compute(s, scope, batch, security) and not benchmark_fetching:
            scope.status = "PARTIAL" if benchmark_reason else "READY"
            scope.wait_reason = benchmark_reason


# Computations started again for one scope because its inputs changed (or a
# finished one left no usable result). Past this, the scope ends with a reason.
RESTART_LIMIT = 3


def _restarts_exhausted(scope, input_key, sector, *, rerun=False):
    """Count each computation for changed inputs; True once the limit is reached."""
    saved = scope.checkpoint or {}
    sector_id = (sector or {}).get("dataset_id")
    if not rerun and saved.get("compute_input") in (None, input_key):
        if saved.get("compute_input") is None:
            scope.checkpoint = {**saved, "compute_input": input_key, "compute_sector": sector_id}
        return False
    restarts = saved.get("compute_restarts", 0)
    if restarts < RESTART_LIMIT:
        scope.checkpoint = {**saved, "compute_input": input_key, "compute_sector": sector_id,
                            "compute_restarts": restarts + 1}
        return False
    if sector and sector.get("symbol") and saved.get("compute_sector") != sector_id:
        reason = msg("sector.prices_incomplete_stopped", symbol=sector["symbol"], count=restarts)
    else:
        reason = msg("scope.recompute_limit", count=restarts)
    scope.status, scope.wait_reason = "PARTIAL", reason
    return True


def _plan_compute(s, scope, batch, security, *, cache_only=False):
    from iirp.analysis.benchmarks import benchmark_snapshot

    request = s.scalar(select(AnalysisRequest).where(AnalysisRequest.batch_id == batch.id))
    dataset = current_cache(s, security.id)
    if not request or not dataset:
        return
    from iirp.analysis.sector_benchmarks import sector_snapshot
    benchmark = benchmark_snapshot(request.params, security, s)
    sector = sector_snapshot(request.params, security, s, scope=scope)
    if sector and sector["status"] == "sector_identity_pending":
        return False
    input_key = research_input_key(request, dataset, security, benchmark, sector)
    from iirp.analysis.pipeline import coalesce_compute, effective_input_params, reuse_result
    from iirp.analysis.shared_compute import lock_input
    if not lock_input(s, "research_compute", security.id, input_key):
        scope.status, scope.wait_reason = "QUEUED", msg("scope.waiting_shared_compute")
        return False

    if reuse_result(s, request, security, dataset, benchmark, input_key):
        return True
    if cache_only or _restarts_exhausted(scope, input_key, sector):
        return False
    from iirp.access import for_guest
    job = coalesce_compute(
        s, scope, {
            "analysis_id": request.id,
            "security_id": security.id,
            "dataset_id": dataset.id,
            "input_key": input_key,
            "benchmark": benchmark,
            "sector": sector,
            "params": {**request.params, **effective_input_params(request, security)},
            "calendar": security.calendar or "XNYS",
            # It reads the guests' caches (``jobs.handlers.execute_business``).
            **({"audience": "guest"} if for_guest() else {}),
        },
    )
    if job.status == "SUCCEEDED":
        if reuse_result(s, request, security, dataset, benchmark, input_key):
            return True
        if _restarts_exhausted(scope, input_key, sector, rerun=True):
            return False
        from iirp.analysis.shared_compute import restart_obsolete
        job = restart_obsolete(s, scope, "research_compute", {
            **job.target, "analysis_id": request.id,
        })
    if job.status in ACTIVE:
        scope.status = "RUNNING"
    elif job.status in ("FAILED", "PARTIAL"):
        # Complete price coverage is not a completed research result. Preserve
        # the explicit retry action when this input's computation has failed.
        scope.status, scope.wait_reason = "PARTIAL", job.error


def research_input_key(request, dataset, security, benchmark=None, sector=None):
    from sqlalchemy.orm import object_session

    from iirp.analysis.benchmarks import benchmark_snapshot
    from iirp.analysis.calendar import calendar_version
    from iirp.analysis.dependencies import benchmark_dependency, dataset_dependency, research_ranges
    from iirp.analysis.pipeline import effective_input_params
    from iirp.analysis.research import CALCULATION_VERSION

    db = object_session(request) or object_session(security)
    effective = effective_input_params(request, security)
    ranges = research_ranges(effective, security.calendar or "XNYS")
    prices = dataset_dependency(db, dataset, ranges) if db else dataset.id
    benchmark = benchmark if benchmark is not None else benchmark_snapshot(request.params, security)
    paired = benchmark_dependency(db, benchmark, ranges) if db else benchmark
    from iirp.analysis.sector_benchmarks import sector_snapshot
    scope = db.scalar(select(RequestScope).where(RequestScope.batch_id == request.batch_id,
        RequestScope.security_id == security.id)) if db and request.batch_id else None
    sector = sector if sector is not None else sector_snapshot(request.params, security, db, scope=scope)
    sector_dependency = benchmark_dependency(db, sector, ranges) if db else sector

    from iirp.access import for_guest
    return digest(
        [
            # A guest's inputs are their own: no computation is shared with the owner or with
            # another guest (which would tell them someone asked the same).
            *(["guest", _guest_sandbox(db, request)] if for_guest() else []),
            "research-input-f-v1",
            {key: getattr(security, key) for key in
             ("id", "symbol", "name", "currency", "exchange", "status", "calendar")},
            security.instrument,
            effective,
            prices,
            calendar_version(),
            CALCULATION_VERSION,
            paired,
            sector_dependency,
            security.calendar or "XNYS",
        ]
    )


def _guest_sandbox(db, request):
    """The sandbox a guest's analysis is for: the one whose request the worker carries out, or
    the one named in its batch's request id (``iirp.guest.own_request_id``)."""
    from iirp.guest import REQUEST, sandbox_of

    if db is not None and request.batch_id is not None:
        found = sandbox_of(db.scalar(select(Batch.request_id).where(Batch.id == request.batch_id)))
        if found is not None:
            return found
    asked = REQUEST.get()
    return asked["sandbox"] if asked is not None else None


def _planning_due():
    return (Batch.planning_retry_at.is_(None) | (Batch.planning_retry_at <= now())
            | Batch.requested_action.is_not(None))


# Scopes marked with a planning failure per transaction.
MARK_SCOPES = 50


def _plan_isolated(identifier, statuses, document_link_capacity):
    # Capture control before attempting; a failed old attempt cannot overwrite
    # a concurrent pause/cancel/resume or another planner's successful commit.
    with session() as s:
        observed = s.execute(select(Batch.control_version, Batch.last_planned_at)
                             .where(Batch.id == identifier, _planning_due())).first()
    if observed is None:
        return
    try:
        # A failed scope returns its in-memory reservation; the scopes planned before it
        # are committed and keep theirs.
        return _plan_one(identifier, statuses, document_link_capacity)
    except Exception as exc:
        state = getattr(getattr(exc, "orig", None), "sqlstate", None)
        if isinstance(exc, DBAPIError) and (
            exc.connection_invalidated or state not in {"55P03", "40001", "40P01", "57014", "23514", "23502", "23503", "23505"}
        ):
            raise  # Connection, shutdown, resource and unknown DB errors are global.
        busy = busy_statement(exc)
        if busy:
            # The durable backoff below retries a timeout; one line names the statement.
            logging.warning("batch planning failed id=%s type=%s sqlstate=%s statement=%s",
                            identifier, type(exc).__name__, state, busy)
        else:
            logging.exception("batch planning failed id=%s type=%s sqlstate=%s",
                              identifier, type(exc).__name__, state)
        # This is a separate transaction after the failing write fully rolled back.
        with session() as s, s.begin():
            batch = s.scalar(select(Batch).where(Batch.id == identifier)
                             .with_for_update(skip_locked=True))
            if (batch is None or batch.control_version != observed.control_version
                    or batch.last_planned_at != observed.last_planned_at
                    or batch.status not in statuses or batch.requested_action):
                return
            batch.planning_failures += 1
            stamp = now()
            batch.planning_retry_at = stamp + timedelta(seconds=min(300, 5 * 2 ** min(batch.planning_failures - 1, 6)))
            batch.last_planned_at = stamp
            batch.planning_error = {"type": type(exc).__name__, "sqlstate": state,
                                    "at": stamp.isoformat(), "attempts": batch.planning_failures,
                                    "retry_at": batch.planning_retry_at.isoformat()}
            error = batch.planning_error
            scope_ids = s.scalars(select(RequestScope.id).where(RequestScope.batch_id == identifier)
                                  .order_by(RequestScope.id)).all()
        # Each scope shows the failure, a few scopes per transaction; a held one is skipped.
        for start in range(0, len(scope_ids), MARK_SCOPES):
            with session() as s, s.begin():
                batch = s.scalar(select(Batch).where(Batch.id == identifier)
                                 .with_for_update(skip_locked=True, key_share=True))
                if (batch is None or batch.control_version != observed.control_version
                        or batch.planning_error != error):
                    return  # A control action or a later planning pass came first.
                for scope in s.scalars(select(RequestScope).where(
                        RequestScope.id.in_(scope_ids[start:start + MARK_SCOPES]))
                        .with_for_update(skip_locked=True)):
                    scope.checkpoint = {**(scope.checkpoint or {}), "planning_conflict": error}


def plan_tick(*, time_budget_seconds=None):
    # Discover identifiers without taking row locks for unrelated work. Each
    # batch is re-read under its own transaction, so durable control can proceed
    # while another research request plans history or computes local results.
    statuses = ("QUEUED", "RUNNING", "RETRY_WAIT", "PAUSE_REQUESTED", "CANCEL_REQUESTED")
    with session() as s, s.begin():
        # A failure here (for example a lock timeout) backs off alone; planning continues.
        isolated(s, "planning_defaults", defaults)
        s.execute(delete(BatchPlanSignal).where(BatchPlanSignal.batch_id.in_(
            select(Batch.id).where(Batch.kind.in_(CORE_BATCHES), Batch.status.in_(("SUCCEEDED", "FAILED", "CANCELLED"))))))
        signaled = s.scalars(select(Batch.id).join(BatchPlanSignal)
            .where(Batch.kind.in_(CORE_BATCHES), Batch.status.in_((*statuses, "PARTIAL")), _planning_due())
            .order_by(case((Batch.trigger == "manual", 0), else_=1),
                      BatchPlanSignal.updated_at.desc(), Batch.created_at.desc()).limit(8)).all()
        ordering = [
            case((Batch.requested_action.is_not(None), 0), else_=1),
            Batch.last_planned_at.asc().nulls_first(),
            case((Batch.kind.in_(("sec_latest", "market_quotes")), 0), else_=1),
            Batch.created_at.desc(), Batch.id,
        ]
        base = select(Batch.id).where(Batch.kind.in_(CORE_BATCHES), Batch.status.in_(statuses), _planning_due())
        foreground = s.scalars(
            base.where((Batch.trigger == "manual") | Batch.requested_action.is_not(None))
            .order_by(*ordering).limit(8)
        ).all()
        background = s.scalars(
            base.where(Batch.id.not_in(foreground)).order_by(*ordering).limit(50 - len(foreground))
        ).all()
        # Interleave reserved user/control work with the fair background rotation.
        identifiers = []
        # Fresh dependency completions cannot wait behind thousands of old demands.
        # Keep the first ordinary background turn even under a steady notification stream.
        for i in range(max(len(foreground), len(background))):
            if i < len(foreground):
                identifiers.append(foreground[i])
            if i < len(background):
                identifiers.append(background[i])
        ordinary = identifiers
        guaranteed_turns = max(2, len(set([*signaled[:1], *ordinary[:2]])))
        identifiers = list(dict.fromkeys([*signaled[:1], *ordinary[:2], *signaled[1:], *ordinary[2:]]))
    started = time.monotonic()
    document_link_capacity = [100]
    for position, identifier in enumerate(identifiers):
        # At least one foreground and one background opportunity per turn.
        # A transaction finishes atomically; no mid-write cancellation.
        if time_budget_seconds is not None and position >= guaranteed_turns and time.monotonic() - started >= time_budget_seconds:
            break
        planning = time.monotonic()
        _plan_isolated(identifier, (*statuses, "PARTIAL"), document_link_capacity)
        # The budget is checked only between batches; name any batch that overruns it.
        log_slow_call("batch planning", planning, batch=identifier)


def plan_job_scopes(job_id):
    """A finished dependency should publish the next stage without backlog delay."""
    with session() as s:
        from iirp.jobs.signals import latest_sec_demand
        finished = s.get(Job, job_id)
        newest = latest_sec_demand(s) if finished and finished.kind in ("sec_discover", "sec_document") else None
        linked = select(RequestScope.batch_id).join(BatchJob,
            BatchJob.scope_id == RequestScope.id).where(BatchJob.job_id == job_id,
                BatchJob.active.is_(True))
        identifiers = s.scalars(select(Batch.id).where(Batch.id.in_(linked) | (Batch.id == newest),
            Batch.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT", "PARTIAL")), _planning_due())
            .order_by(case((Batch.trigger == "manual", 0), else_=1),
                      case((Batch.id == newest, 0), else_=1),
                      Batch.last_planned_at.asc().nulls_first(), Batch.created_at.desc())
            .limit(50)).all()
    for identifier in identifiers:
        _plan_isolated(identifier, ("QUEUED", "RUNNING", "RETRY_WAIT", "PARTIAL"), [100])


# A planning round of one batch stops after this long; the next round continues from
# the next scope. Each scope commits in its own transaction, so a long batch never holds
# its scopes, or the batch row, while the rest is planned.
ROUND_SECONDS = 2.0
CAPACITY_KEY = int(digest(["planner_capacity"])[:15], 16)


@dataclass
class Sweep:
    """One pass over a batch's scopes, spread over planning rounds.

    ``token`` is the notification seen when the pass started: a newer one, sent while
    the pass was under way, is kept for the next pass. ``skipped`` records a scope held
    by another transaction; the batch status needs a pass that planned every scope.
    """
    control_version: int
    requested_action: str | None
    token: str | None
    after: str = ""
    skipped: bool = False
    # What a pause, cancel, resume or retry still has to do (``iirp.jobs.batch_control``).
    control: tuple | None = batch_control.START


# Passes in progress by batch. Every planner in this process uses them only while it
# holds the capacity lock, which one connection holds at a time.
SWEEPS: dict[str, Sweep] = {}


@contextmanager
def capacity_reservation():
    """A connection holding the planners' capacity lock, or None when another planner has it.

    Competing planners skip this reservation instead of overbooking the queue.
    Capacity is counted once a round and spent by the round's scope transactions,
    so the lock is a session lock on this connection and outlives them.
    """
    connection = engine().connect()
    try:
        held = connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": CAPACITY_KEY})
        connection.commit()
        yield connection if held else None
        if held:
            connection.scalar(text("SELECT pg_advisory_unlock(:key)"), {"key": CAPACITY_KEY})
            connection.commit()
    except BaseException:
        connection.invalidate()  # Never return a connection that may still hold the lock.
        raise
    finally:
        connection.close()


@contextmanager
def _transaction(connection, identifier):
    with Session(bind=connection, expire_on_commit=False) as s, s.begin():
        mark(s, "plan", identifier)  # Names a scope holder to a timed-out completion.
        # A pass commits once per scope. Its commits do not wait for the WAL flush: a later
        # commit, such as the claim of a job planned here, flushes them first, and a pass
        # lost in a crash is planned again from the durable state.
        s.execute(text("SET LOCAL synchronous_commit = off"))
        yield s


def _locked_batch(s, identifier, statuses, sweep=None):
    """The batch, locked against control actions, unless held or changed since ``sweep``."""
    batch = s.scalar(
        select(Batch)
        .where(Batch.id == identifier, Batch.kind.in_(CORE_BATCHES), Batch.status.in_(statuses),
               _planning_due())
        .with_for_update(skip_locked=True, key_share=True)
    )
    return None if batch is None or sweep is not None and _changed(batch, sweep) else batch


def _changed(batch, sweep):
    return ((batch.control_version, batch.requested_action)
            != (sweep.control_version, sweep.requested_action))


def _plan_one(identifier, statuses, document_link_capacity):
    with capacity_reservation() as connection:
        if connection is not None:
            return _plan_round(connection, identifier, statuses, document_link_capacity)


def _plan_round(connection, identifier, statuses, document_link_capacity):
    started = time.monotonic()
    with _transaction(connection, identifier) as s:
        batch = _locked_batch(s, identifier, statuses)
        if batch is None:
            return
        sweep = SWEEPS.get(identifier)
        if sweep is None or _changed(batch, sweep):
            if len(SWEEPS) >= 1000:
                SWEEPS.clear()  # Passes of batches that ended mid-pass; each restarts.
            signal = s.get(BatchPlanSignal, identifier)
            sweep = SWEEPS[identifier] = Sweep(batch.control_version, batch.requested_action,
                                               signal.token if signal else None)
        if sweep.requested_action is None:
            capacities = (*_capacities(s, batch), document_link_capacity)
        remaining = s.scalars(select(RequestScope.id).where(
            RequestScope.batch_id == identifier, RequestScope.id > sweep.after)
            .order_by(RequestScope.id)).all()
    if sweep.requested_action:
        return _control_round(connection, identifier, statuses, sweep, started)
    finished = True
    for position, scope_id in enumerate(remaining):
        if position and time.monotonic() - started >= ROUND_SECONDS:
            finished = False  # The planned scopes are committed; the rest is the next round's.
            break
        planned = _plan_scope_once(connection, identifier, statuses, sweep, scope_id, capacities)
        if planned is GUESTS_FULL:
            finished = False  # The guests' share is taken: the rest waits for a later round.
            break
        if not planned:
            return  # A control action changed the batch, or holds it for a moment.
        sweep.after = scope_id
    with _transaction(connection, identifier) as s:
        batch = _locked_batch(s, identifier, statuses, sweep)
        if batch is None:
            return
        if finished:
            SWEEPS.pop(identifier, None)
        _finish_round(s, batch, planned=finished and not sweep.skipped)
        if sweep.token and finished and not sweep.skipped:
            # A concurrently committed newer notification survives this acknowledgement.
            s.execute(delete(BatchPlanSignal).where(BatchPlanSignal.batch_id == identifier,
                                                   BatchPlanSignal.token == sweep.token))
        return True


def _control_round(connection, identifier, statuses, sweep, started):
    """Carry on what the user asked of the batch where a request left it, and settle it."""
    while sweep.control is not None:
        with _transaction(connection, identifier) as s:
            batch = _locked_batch(s, identifier, statuses, sweep)
            if batch is None:
                return
            following = batch_control.carry(s, batch, sweep.control)
        sweep.control = following
        if time.monotonic() - started >= ROUND_SECONDS:
            break
    with _transaction(connection, identifier) as s:
        # The links read here can be many, so this transaction holds no lock.
        waiting = batch_control.pending(s, identifier)
    with _transaction(connection, identifier) as s:
        batch = _locked_batch(s, identifier, statuses, sweep)
        if batch is None:
            return
        if sweep.control is None:
            batch_control.settle(s, batch, waiting)
            if not waiting:
                SWEEPS.pop(identifier, None)
        _planned(batch)
        return True


def _finish_round(s, batch, *, planned):
    """Record the round; once a pass has planned every scope, settle the batch status."""
    if planned:
        batch.status = _summary(s.scalars(select(RequestScope.status)
                                          .where(RequestScope.batch_id == batch.id)).all())
    batch.updated_at = now()
    _planned(batch)
    s.flush()


def _planned(batch):
    batch.last_planned_at = now()
    batch.planning_failures = 0
    batch.planning_error = None
    batch.planning_retry_at = None


def _plan_scope_once(connection, identifier, statuses, sweep, scope_id, capacities):
    """Plan one scope in its own transaction; False when the batch is held or changed.

    A job completion locks its scopes while it commits. Waiting for that lock
    can only end in a lock timeout, so a held scope, or one whose advisory lock
    is held (``ScopeBusy``), is left for a later pass: a completion that
    releases its lease signals the batch, and a progress commit or a key-share
    lock from a new link leaves the unacknowledged signal or the background
    rotation to replan it.
    """
    spent = [values[:] for values in capacities]
    started = time.monotonic()
    try:
        with _transaction(connection, identifier) as s:
            batch = _locked_batch(s, identifier, statuses, sweep)
            if batch is None:
                return False
            scope = s.scalar(select(RequestScope).where(RequestScope.id == scope_id)
                             .with_for_update(skip_locked=True))
            if scope is None:
                sweep.skipped = True
                return True
            if (scope.checkpoint or {}).get("planning_conflict"):
                scope.checkpoint = {key: value for key, value in scope.checkpoint.items()
                                    if key != "planning_conflict"}
            if batch.trigger == "guest" and _guests_full(s):
                return GUESTS_FULL
            else:
                _plan_scope(s, scope, batch, *capacities)
                if batch.trigger == "guest" and _guests_full(s, over=True):
                    # Every planner links its jobs first: a scope that took more than the
                    # guests' share is planned again once there is room.
                    raise ScopeBusy("guests' share of jobs")
    except BaseException as exc:
        # The scope's links rolled back; so does its in-memory reservation.
        for values, saved in zip(capacities, spent):
            values[:] = saved
        if not isinstance(exc, ScopeBusy):
            raise
        sweep.skipped = True
    log_slow_call("scope planning", started, SLOW_HOLD_SECONDS, batch=identifier, scope=scope_id)
    return True


# All guests' batches together hold at most MAX_GUEST_JOBS active jobs (``iirp.guest.requests``):
# a guest's scope is planned only while there is room, and undone when it took more.
GUESTS_FULL = object()


def _guests_full(s, over=False):
    from iirp.guest import MAX_GUEST_JOBS
    from iirp.guest.requests import guest_jobs

    held = guest_jobs(s)
    return held > MAX_GUEST_JOBS if over else held >= MAX_GUEST_JOBS


def _capacities(s, batch):
    """Queue places this round may fill: (all business work, latest SEC work)."""
    latest_pending = s.scalar(
        select(func.count())
        .select_from(Job)
        .where(
            Job.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT")),
            Job.kind.in_(BUSINESS_KINDS),
            Job.priority == 0,
        )
    )
    # Latest discovery and documents retain eight queue places across the full chain.
    latest_capacity = [max(0, 8 - latest_pending)]
    capacity = [
        max(
            0,
            32
            - s.scalar(
                select(func.count())
                .select_from(Job)
                .where(
                    Job.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT")),
                    Job.kind.in_(BUSINESS_KINDS),
                )
            )
            + latest_pending,
        )
    ]
    if batch.kind in ("market_history", "event_dates"):
        # SEC backlog cannot consume Yahoo/compute planning capacity. Shared
        # market jobs still count once across every subscribing research.
        market_kinds = ("market_identity", "market_history", "market_long_history", "market_quote",
                        "research_compute")
        market_pending = s.scalar(select(func.count()).select_from(Job).where(
            Job.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT")),
            Job.kind.in_(market_kinds),
        ))
        capacity = [max(0, 32 - market_pending)]
    if batch.trigger == "manual":
        lane_kinds = market_kinds if batch.kind in ("market_history", "event_dates") else (
            "sec_discover", "sec_document", "sec_identity",
        )
        manual_links = (select(BatchJob.job_id)
            .join(RequestScope, RequestScope.id == BatchJob.scope_id)
            .join(Batch, Batch.id == RequestScope.batch_id)
            .where(BatchJob.active.is_(True), is_open_manual_batch(Batch)))
        manual_pending = s.scalar(select(func.count()).select_from(Job).where(
            Job.id.in_(manual_links), Job.kind.in_(lane_kinds),
            Job.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT")),
        ))
        # A full automatic queue cannot prevent the manual job from even
        # being created. Eight reserved units are shared across manual demand.
        reserve = max(0, 8 - manual_pending)
        capacity[0] = max(capacity[0], reserve)
        latest_capacity[0] = max(latest_capacity[0], reserve)
    if batch.trigger == "guest":
        # All guests' work together holds at most MAX_GUEST_JOBS active jobs
        # (``iirp.guest.requests``); the rest of the places stay the owner's.
        from iirp.guest import MAX_GUEST_JOBS
        from iirp.guest.requests import guest_jobs

        share = max(0, MAX_GUEST_JOBS - guest_jobs(s))
        capacity[0], latest_capacity[0] = min(capacity[0], share), min(latest_capacity[0], share)
    return capacity, latest_capacity


def _plan_scope(s, scope, batch, capacity, latest_capacity, document_link_capacity):
    """Plan one scope; a guest's batch is planned in the guest's view (``guest.PLANNING``)."""
    from iirp.guest import PLANNING

    token = PLANNING.set(batch.trigger == "guest")
    try:
        _plan_kind(s, scope, batch, capacity, latest_capacity, document_link_capacity)
    finally:
        PLANNING.reset(token)


def _plan_kind(s, scope, batch, capacity, latest_capacity, document_link_capacity):
    if batch.params.get("refresh") == "stock":
        from iirp.market.refresh import plan_stock
        plan_stock(s, scope, batch, capacity)
    elif batch.params.get("long_prices"):
        if capacity[0] <= 0 and scope.status == "QUEUED" and not scope.checkpoint.get("job_id"):
            return
        from iirp.market.long_prices import plan_scope
        plan_scope(s, scope, batch, capacity)
    elif batch.kind == "earnings_dates":
        from iirp.events.collection import plan
        plan(s, scope, batch, capacity)
    elif batch.kind == "event_dates":
        from iirp.events.service import plan_event_scope

        plan_event_scope(s, scope, batch, capacity)
    elif scope.security_id:
        _plan_market(s, scope, batch, capacity)
    elif batch.kind == "sec_entity":
        from iirp.sec.entity import plan_entity_scope

        plan_entity_scope(s, scope, batch, capacity)
    elif batch.kind == "sec_filing":
        url = batch.params["filing_url"]
        accession = url.rsplit("/", 1)[-1][:-4]
        job = add_job(
            s, scope, "sec_document", {"accession": accession, "submission_url": url}, 1
        )
        scope.status = (
            "READY"
            if job.status == "SUCCEEDED"
            else "RUNNING"
            if job.status in ACTIVE
            else "PARTIAL"
        )
        scope.wait_reason = job.error
    elif batch.policy_key in ("backup", "maintenance"):
        jobs = linked_jobs(s, scope.id)
        scope.status = (
            "RUNNING"
            if any(j.status in ACTIVE for j in jobs)
            else "READY"
            if jobs and all(j.status == "SUCCEEDED" for j in jobs)
            else "PARTIAL"
        )
        scope.wait_reason = next((j.error for j in jobs if j.error), None)
    else:
        from iirp.sec.planning import plan_sec_scope

        plan_sec_scope(
            s,
            scope,
            batch,
            capacity,
            latest_capacity=latest_capacity,
            document_link_capacity=document_link_capacity,
        )


def _summary(statuses):
    """The batch status once every scope has been planned."""
    if statuses and all(x == "READY" for x in statuses):
        return "SUCCEEDED"
    if statuses and all(x in ("READY", "PARTIAL", "FAILED") for x in statuses):
        return "PARTIAL" if any(x in ("READY", "PARTIAL") for x in statuses) else "FAILED"
    return "RUNNING"
