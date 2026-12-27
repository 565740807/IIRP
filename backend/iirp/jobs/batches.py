"""User demands as batches: creation, job subscription, pause/resume/cancel/retry."""

import json
import logging
import time
import uuid
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError, OperationalError

from iirp import stored_preferences
from iirp.db import session
from iirp.guest import GUEST_PREFIX, GUEST_TIER, REQUEST, own_request_id
from iirp.jobs.batch_views import batch_dismissed, batch_view
from iirp.market.yahoo import digest
from iirp.messages import NotFoundError, UserError, msg
from iirp.models import (
    ACTIVE,
    AnalysisRequest,
    Batch,
    BatchJob,
    CollectionStrategy,
    Job,
    Preferences,
    RequestReceipt,
    RequestScope,
    Security,
    Subscription,
    now,
)
from iirp.models.base import uid

ET = ZoneInfo("America/New_York")


BUSINESS_KINDS = {
    "sec_earnings", "sec_earnings_document", "market_earnings",
    "market_identity",
    "market_history",
    "market_long_history",
    "market_long_manage",
    "market_quote",
    "market_stock_quotes",
    "index_constituents",
    "company_size",
    "sec_discover",
    "sec_document",
    "sec_identity",
    "research_compute",
    "maintenance_backup",
    "maintenance_clean",
}


def product_preferences():
    from iirp.jobs.profiles import profiles

    normal = profiles()["normal_usage"]
    return {
        "historical_years": normal["price_history_years"],
        "history_months": normal["insider_history_months"],
        "comparison": "same_progress",
        "automatic_history": True,
    }


def resolve_defaults(s, params):
    from iirp.access import for_guest

    # A guest's batches take the product's defaults, never the owner's saved choices.
    saved = None if for_guest() else stored_preferences.saved(s)
    values = {**product_preferences(), **(saved.values if saved else {})}
    return {
        **params,
        "historical_years": params.get("historical_years") or values["historical_years"],
        "history_months": params.get("history_months") or values["history_months"],
    }


def _strip_symbols(s):
    from iirp.display import strip_selection
    from iirp.market.instruments import fetch_symbols

    selected = strip_selection(s)
    return fetch_symbols(selected, now()) or selected


STRATEGY_KEYS = ("sec", "market", "backup", "maintenance")


def defaults(s):
    """Create the default strategy rows and preferences that are missing.

    Existing rows are found with a plain read first. An INSERT ... ON CONFLICT
    whose key matches a row another transaction has updated but not committed
    waits for that transaction (up to the lock timeout), so only missing rows
    are inserted; two transactions adding the same row still leave one.
    """
    present = set(s.scalars(select(CollectionStrategy.key)
                            .where(CollectionStrategy.key.in_(STRATEGY_KEYS))))
    for key in STRATEGY_KEYS:
        if key in present:
            continue
        s.execute(
            insert(CollectionStrategy)
            .values(
                key=key,
                enabled=key in ("sec", "market"),
                version=1,
                options={"default_profile": "latest-first-v1"},
                next_run_at=now() if key in ("sec", "market") else None,
            )
            .on_conflict_do_nothing()
        )
    if s.scalar(select(Preferences.id).where(Preferences.id == 1)) is not None:
        return
    s.execute(
        insert(Preferences)
        .values(
            id=1,
            values=product_preferences(),
            version=1,
        )
        .on_conflict_do_nothing()
    )


def advisory(s, value):
    s.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int(digest(value)[:15], 16)})


def scope_range(params):
    from iirp.analysis.calendar import last_completed_session

    if params.get("price_range"):
        return (date.fromisoformat(params["price_range"]["collection_start_date"]),
                date.fromisoformat(params["price_range"]["collection_end_date"]))
    stamp = now()
    end = last_completed_session(as_of=stamp)
    if params.get("start_date"):
        return date.fromisoformat(params["start_date"]), date.fromisoformat(params["end_date"])
    n = params.get("historical_years") or product_preferences()["historical_years"]
    year = stamp.astimezone(ET).year
    if year - n < 2:
        raise UserError("price_range.years_out_of_range")
    if params["kind"] == "sec_latest":
        from iirp.sec.planning import _sec_recent_days

        today = now().astimezone(ET).date()
        # Midnight/weekends retain the latest available prior filing day.
        return _sec_recent_days(today, 2)[-1], today
    if params["kind"] == "sec_filing":
        return now().astimezone(ET).date(), now().astimezone(ET).date()
    if params["kind"] == "sec_history":
        from dateutil.relativedelta import relativedelta

        return now().astimezone(ET).date() - relativedelta(
            months=params.get("history_months") or product_preferences()["history_months"]
        ), now().astimezone(ET).date()
    if params["kind"] == "market_quotes":
        today = stamp.astimezone(ET).date()
        return today - timedelta(days=40), today
    if params["kind"] == "market_history":
        return date(year - n, 1, 1), end
    return date(year - n - 1, 12, 1), end


def _create(s, params, *, trigger="manual", policy_key=None, parent_id=None, first=()):
    """The batch of a demand, or the one that already answers it, and whether it was there.

    Its scopes are planned in the order of their ids (``planner._plan_round``), random ones
    unless ``first`` names symbols to plan before the others.
    """
    if REQUEST.get() is not None:
        # A guest's request (``iirp.guest.requests``): a batch of the guest's own, in the
        # foreground or not, never the owner's or another guest's under the same request id or
        # scope (no paused batch is taken up below).
        trigger = "guest"
        params = {**params, "request_id": own_request_id(params["request_id"])}
    elif params["request_id"].startswith(GUEST_PREFIX):
        # Guests' request ids (``own_request_id``): the owner's never answer a guest's.
        raise UserError("common.request_id_reserved", prefix=GUEST_PREFIX)
    defaults(s)
    frozen = {k: v for k, v in params.items() if k != "request_id"}
    request_id = params["request_id"]
    key = digest(frozen)
    advisory(s, ["request", request_id])
    receipt = s.get(RequestReceipt, request_id)
    if receipt:
        if receipt.scope_key != key:
            raise UserError("common.request_id_reused")
        return s.get(Batch, receipt.batch_id), True
    existing = s.scalar(select(Batch).where(Batch.request_id == request_id))
    if existing:
        if existing.scope_key != key:
            raise UserError("common.request_id_reused")
        return existing, True
    advisory(s, ["scope", key])
    paused = s.scalar(
        select(Batch)
        .where(
            Batch.scope_key == key,
            Batch.status.in_(("PAUSED", "PAUSE_REQUESTED")),
            Batch.trigger == trigger,
        )
        .order_by(Batch.created_at.desc())
    )
    if paused and parent_id is None and trigger != "guest":
        s.add(RequestReceipt(request_id=request_id, batch_id=paused.id, scope_key=key))
        s.execute(UNDISMISS, {"batch_id": paused.id})
        return paused, True
    params = resolve_defaults(s, params)
    if params["kind"] == "market_history" and not params.get("price_range"):
        from iirp.analysis.history_range import price_range
        explicit = ((date.fromisoformat(params["start_date"]), date.fromisoformat(params["end_date"]))
                    if params.get("start_date") else None)
        params = {**params, "price_range": price_range(params, now(), collection=explicit)}
    frozen = {k: v for k, v in params.items() if k != "request_id"}
    start, end = scope_range(params)
    kind = params["kind"]
    symbols = (
        ["SEC"]
        if kind.startswith("sec_")
        else params.get("tickers") or (_strip_symbols(s) if kind == "market_quotes" else ["SEC"])
    )
    batch = Batch(
        request_id=request_id,
        scope_key=key,
        kind=kind,
        title=(
            msg("batch.title.sec_latest")
            if kind == "sec_latest"
            else msg("batch.title.sec_entity", name=params.get("name") or params.get("cik"), start=start)
            if kind == "sec_entity"
            else msg("batch.title.sec_history", start=start, end=end)
            if kind == "sec_history"
            else msg("batch.title.market_quotes")
            if kind == "market_quotes"
            else msg("batch.title.symbols_more" if len(symbols) > 3 else "batch.title.symbols",
                     symbols=", ".join(symbols[:3]), purpose=params.get("purpose", kind))
        ),
        params=frozen,
        trigger=trigger,
        policy_key=policy_key,
        parent_id=parent_id,
    )
    s.add(batch)
    s.flush()
    s.add(RequestReceipt(request_id=request_id, batch_id=batch.id, scope_key=key))
    # Handed out by rank; the loop keeps the symbols' own order, in which it takes their locks.
    ranked = sorted(symbols, key=lambda symbol: symbol not in first)
    ids = dict(zip(ranked, sorted(uid() for _ in ranked)))
    for symbol in symbols:
        security = None
        if symbol != "SEC":
            advisory(s, ["security", symbol])
            security = s.scalar(
                select(Security).where(Security.symbol == symbol).order_by(Security.id).limit(1)
            )
            if not security:
                security = Security(symbol=symbol)
                s.add(security)
                s.flush()
        s.add(
            RequestScope(
                id=ids[symbol],
                batch_id=batch.id,
                symbol=symbol,
                security_id=security.id if security else None,
                start_date=start,
                end_date=end,
            )
        )
    s.flush()
    from iirp.jobs.signals import signal_batch
    signal_batch(s, batch.id)
    return batch, False


def create_collection(params):
    with session() as s, s.begin():
        if params.get("purpose") == "home_quote_refresh":
            defaults(s)
            policy = s.get(CollectionStrategy, "market", with_for_update=True)
            if not policy.enabled:
                raise UserError("batch.market_policy_off")
            hold = s.scalar(
                select(Batch)
                .where(
                    Batch.kind == "market_quotes",
                    Batch.status.in_(
                        (
                            "PAUSED",
                            "PAUSE_REQUESTED",
                            "CANCEL_REQUESTED",
                            "QUEUED",
                            "RUNNING",
                            "RETRY_WAIT",
                        )
                    ),
                )
                .limit(1)
            )
            if hold:
                return {"batch_id": hold.id, "reused": True, "batch": batch_view(s, hold)}
            batch, reused = _create(s, params, trigger="automatic", policy_key="market")
        else:
            batch, reused = _create(s, params)
        return {"batch_id": batch.id, "reused": reused, "batch": batch_view(s, batch)}


def demand_priority(batch):
    if batch.trigger == "guest":
        return GUEST_TIER
    if batch.params.get("refresh") == "all":
        return 5
    if batch.params.get("long_prices"):
        return 60
    if batch.kind in ("sec_latest", "market_quotes"):
        return 0
    if batch.kind == "sec_history" and not (
        batch.params.get("issuer_id") or batch.params.get("owner_id")
    ):
        return 30
    if batch.policy_key in ("backup", "maintenance"):
        return 50
    return 10 if batch.trigger == "manual" else 30


def add_job(s, scope, kind, target, priority=10, *, reuse_completed=True):
    batch = s.get(Batch, scope.batch_id)
    priority = demand_priority(batch) if batch else priority
    from iirp.analysis.shared_compute import work_key
    key = work_key(kind, target)
    advisory(s, ["work", key])
    # A shared planner may have loaded FAILED before waiting behind a retry.
    # Refresh that identity-map entry from the now-serialized DB snapshot.
    job = s.scalar(
        select(Job)
        .where(Job.idempotency_key == key, Job.status.in_(ACTIVE))
        .order_by(Job.created_at.desc())
        .limit(1)
        .execution_options(populate_existing=bool(target.get("shared_compute")))
    )
    if not job and reuse_completed:
        # Completed work is not fetched again just because another view needs it.
        job = s.scalar(
            select(Job).where(Job.idempotency_key == key).order_by(Job.created_at.desc()).limit(1)
            .execution_options(populate_existing=bool(target.get("shared_compute")))
        )
    if (job and batch and (batch.params.get("retry_generation") or target.get("shared_compute"))
            and job.status in ("FAILED", "PARTIAL")
            and not s.get(BatchJob, (scope.id, job.id))):
        # A new explicit/follow-latest demand may retry terminal failed work.
        # Preserve that old task; concurrent demands still share the ACTIVE key.
        # Once this scope has tried the replacement, its ordinary retry cap wins.
        job = None
    created = job is None
    if not job:
        job = Job(
            kind=kind,
            title=msg("job.title.default", kind=kind,
                      symbol=msg("scope.maintenance") if scope.symbol == "maintenance" else scope.symbol),
            target=target,
            idempotency_key=key,
            priority=priority,
            progress_total=1,
        )
        s.add(job)
        s.flush()
    # A guest's batch ranks through its link (the claim's tier), never the shared job itself.
    if created or batch is None or batch.trigger != "guest":
        job.priority = min(job.priority, priority)
    link = s.get(BatchJob, (scope.id, job.id))
    if not link:
        s.add(BatchJob(scope_id=scope.id, job_id=job.id, active=True))
    else:
        link.active = True
    # A guest's batch does not bring back work another batch's control stopped (the owner's
    # cancelled backfill, say).
    if (batch is None or batch.trigger != "guest") and job.requested_action in (
        "batch_pause", "batch_cancel") and job.status in ("PAUSED", "CANCELLED"):
        job.requested_action = None
        job.status = "QUEUED"
        job.control_version += 1
        job.lease_token = job.lease_until = None
    return job


def others_waiting(s, job_id):
    """Who other than a guest still wants the job once a guest's batch lets it go:
    ``"subscribed"`` (the owner's page, a person, a schedule: it keeps running), ``"paused"``
    (only a batch of theirs that is paused, its links inactive: it pauses with that batch and
    resumes with it), or None."""
    if s.scalar(select(func.count()).select_from(Subscription).where(
            Subscription.job_id == job_id, Subscription.active.is_(True),
            Subscription.source != "guest")):
        return "subscribed"
    if s.scalar(select(func.count()).select_from(BatchJob)
                .join(RequestScope, RequestScope.id == BatchJob.scope_id)
                .join(Batch, Batch.id == RequestScope.batch_id)
                .where(BatchJob.job_id == job_id, Batch.trigger != "guest",
                       Batch.requested_action.in_(("pause", "resume")))):
        return "paused"
    return None


CONFLICTS = {"55P03", "40001", "40P01"}


def _retried(work):
    # Control and a *single* planner publication must serialize on the same row.
    # Retry only PostgreSQL's rolled-back transient conflicts, with a bounded
    # attempt count and the existing 500 ms lock timeout unchanged. A slow or
    # unavailable database still returns an explicit unconfirmed-operation error.
    for attempt in range(3):
        try:
            return work()
        except OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) not in CONFLICTS or attempt == 2:
                raise
            time.sleep(0.05 * (attempt + 1))


def control_batch(batch_id, action, *, view=True):
    """Pause, resume, cancel, retry or continue a batch.

    The first transaction saves the request with the first slice of its work, all of it for
    most batches. A large batch goes on slice by slice (``iirp.jobs.batch_control``), and what
    REQUEST_SECONDS leave is the planner's: the answer then shows the batch still pausing,
    cancelling or waiting.
    """
    answer, version, after = _retried(lambda: _control_batch_once(batch_id, action))
    if after is None:
        return answer
    _carry_on(batch_id, version, after)
    if not view:  # Reading a history round's thousands of jobs only to drop them.
        return answer
    with session() as s:
        return {**answer, "batch": batch_view(s, s.get(Batch, batch_id))}


def _carry_on(batch_id, version, after):
    from iirp.jobs import batch_control

    started = time.monotonic()

    def held(s):
        """The batch, unless a later request or the planner's own pass finished with it."""
        batch = s.get(Batch, batch_id, with_for_update={"key_share": True})
        current = (batch and batch.control_version == version and batch.requested_action
                   and batch.status not in batch_control.SETTLED)
        return batch if current else None

    def step():
        with session() as s, s.begin():
            batch_control.relaxed(s)
            batch = held(s)
            if batch is None:
                return None
            return batch_control.carry(s, batch, after) or batch_control.DONE

    def finish():
        with session() as s:
            waiting = batch_control.pending(s, batch_id)
        with session() as s, s.begin():
            if (batch := held(s)) is not None:
                batch_control.settle(s, batch, waiting)

    try:
        while after is not batch_control.DONE:
            if time.monotonic() - started >= batch_control.REQUEST_SECONDS:
                return
            after = _retried(step)
            if after is None:
                return
        _retried(finish)
    except DBAPIError as exc:
        # What was asked is saved and committed: the planner does the rest.
        logging.warning("batch control left to planning id=%s sqlstate=%s", batch_id,
                        getattr(exc.orig, "sqlstate", None))


def _control_batch_once(batch_id, action):
    """The first transaction: the answer, the batch's control version, and where the next slice
    starts (None when this one did everything; the answer then has the batch)."""
    with session() as s, s.begin():
        batch = s.get(Batch, batch_id, with_for_update=True)
        if not batch:
            raise NotFoundError("batch.not_found")
        if action == "continue_remaining":
            return _continue_remaining(s, batch), batch.control_version, None
        if action in ("pause", "cancel"):
            if batch.status in ("SUCCEEDED", "CANCELLED"):
                return ({"batch_id": batch.id, "reused": True, "batch": batch_view(s, batch)},
                        batch.control_version, None)
            batch.status = "PAUSE_REQUESTED" if action == "pause" else "CANCEL_REQUESTED"
        elif action == "resume":
            if batch.status != "PAUSED":
                raise UserError("batch.wait_for_pause")
            batch.status = "QUEUED"
        elif action == "retry_failed":
            if batch.status not in ("PARTIAL", "FAILED"):
                raise UserError("batch.retry_failed_only")
            batch.status = "QUEUED"
        else:
            raise UserError("batch.action_invalid")
        from iirp.jobs import batch_control

        batch.requested_action = action
        batch.control_version += 1
        batch.planning_retry_at = None
        batch.updated_at = now()
        after = batch_control.carry(s, batch)
        if after is None:
            batch_control.settle(s, batch, batch_control.pending(s, batch.id))
        answer = {"batch_id": batch.id, "reused": False}
        if after is None:
            answer["batch"] = batch_view(s, batch)
        return answer, batch.control_version, after


def _continue_remaining(s, batch):
    if batch.status != "CANCELLED":
        raise UserError("batch.continue_cancelled_only")
    child = s.scalar(
        select(Batch)
        .where(Batch.parent_id == batch.id, Batch.status != "CANCELLED")
        .order_by(Batch.created_at.desc())
        .limit(1)
    )
    if child:
        return {"batch_id": child.id, "reused": True, "batch": batch_view(s, child)}
    if batch.kind == "event_dates":
        from iirp.events.service import clone_event_analysis

        child = clone_event_analysis(s, batch, str(uuid.uuid4()))
        return {"batch_id": child.id, "reused": False, "batch": batch_view(s, child)}
    continued = {**batch.params, "request_id": str(uuid.uuid4())}
    scopes = s.scalars(select(RequestScope).where(RequestScope.batch_id == batch.id)).all()
    if batch.kind == "market_history" and not continued.get("price_range") and scopes:
        # Legacy batches retain their actually saved scope; never reinterpret
        # a historical request as today's freshly expanded N-year range.
        continued.update(start_date=min(x.start_date for x in scopes).isoformat(),
                         end_date=max(x.end_date for x in scopes).isoformat())
        from iirp.analysis.history_range import price_range
        continued["price_range"] = price_range(continued, batch.created_at, collection=(
            date.fromisoformat(continued["start_date"]), date.fromisoformat(continued["end_date"])))
        continued["price_range"].update(basis="legacy_scope", explanation=msg("price_range.legacy_scope"))
    child, reused = _create(s, continued, parent_id=batch.id)
    original = s.scalar(select(AnalysisRequest).where(AnalysisRequest.batch_id == batch.id))
    if original:
        s.add(AnalysisRequest(batch_id=child.id, params=dict(original.params)))
        s.flush()
    return {"batch_id": child.id, "reused": reused, "batch": batch_view(s, child)}


# Dismissal marks live in the preferences row, never on the batch: workers keep writing batch
# rows, and the marks must neither race those writes nor change control or grouping fields.
# One UPDATE merges the new marks into the latest value under its row lock. Per batch the later
# mark wins, so a view older than an earlier dismissal cannot undo it. Only marks that still hide
# something are kept: the batch exists, has not changed since, and is under a week old.
DISMISS = text("""
UPDATE user_preferences SET "values" = jsonb_set("values", '{dismissed_tasks}', COALESCE((
    SELECT jsonb_object_agg(mark.key, to_jsonb(mark.seen))
    FROM (
        SELECT entry.key, max(CAST(entry.value #>> '{}' AS timestamptz)) AS seen
        FROM (
            SELECT * FROM jsonb_each(COALESCE("values" -> 'dismissed_tasks', '{}'))
            UNION ALL SELECT * FROM jsonb_each(CAST(:marks AS jsonb))
        ) AS entry
        GROUP BY entry.key
    ) AS mark
    JOIN batch ON batch.id = mark.key
    WHERE batch.updated_at <= mark.seen
      AND batch.updated_at > now() - interval '7 days'
), '{}'))
WHERE id = 1
""")
# Asking again for the work of a paused batch brings that batch back: its mark goes, the row stays.
UNDISMISS = text("""
UPDATE user_preferences SET "values" = "values" #- ARRAY['dismissed_tasks', CAST(:batch_id AS text)]
WHERE id = 1
""")


def dismiss_batches(items):
    """Move items out of "needs attention" until the batch changes again.

    Each mark holds the change the reader saw; a retry, failure or new result moves the
    batch's updated_at past it and the item needs attention again.
    """
    marks = {item["batch_id"]: item["updated_at"].isoformat() for item in items}
    with session() as s, s.begin():
        defaults(s)
        s.execute(DISMISS, {"marks": json.dumps(marks)})
        dismissed = s.scalar(select(func.count()).select_from(Batch).where(
            Batch.id.in_(list(marks)), batch_dismissed()))
    return {"dismissed": dismissed}


def cleanup_cache():
    from iirp.jobs.schedule import _maintenance_batch

    with session() as s, s.begin():
        advisory(s, ["manual", "cache_cleanup"])
        existing = s.scalar(
            select(Batch)
            .where(
                Batch.kind == "maintenance",
                Batch.policy_key == "maintenance",
                Batch.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT", "PAUSED", "PAUSE_REQUESTED")),
            )
            .order_by(Batch.created_at.desc())
            .limit(1)
        )
        if existing is None:
            request_id = "manual-cleanup:" + str(uuid.uuid4())
            _maintenance_batch(s, "maintenance", request_id)
            existing = s.scalar(select(Batch).where(Batch.request_id == request_id))
            existing.trigger = "manual"
        return {
            "items": [],
            "data": {
                "batch_id": existing.id,
                "status": existing.status,
                "message": msg("batch.cleanup_saved"),
            },
        }
