"""Update now: one stock's latest daily bars and quote, or all long-term series, on request.

Both requests are ordinary durable batches. Their jobs run in the existing single
Yahoo lane under the same leases, fences and source cooldown as every other
fetch; nothing here adds concurrency or changes the source pacing. A request for
one stock is manual work, so it is claimed before background backfill; updating
all long-term series is placed ahead of the backfill and the daily update but
behind the home quotes, so the home page keeps refreshing while it runs.

Writing and checking reuse the daily update's own code (``long_prices.persist``
and ``cache.persist_prices``). Sessions already fetched by the rule in
``long_prices.settled`` are not fetched again, and a fetch already queued or
running for the same series is joined, so running both on one day neither
conflicts nor repeats a request. The 17:30 daily update stays unchanged as the
backstop: it still checks the recent sessions of every series and corrects
later source revisions.
"""

from datetime import date, datetime, time, timedelta
from uuid import uuid4

from sqlalchemy import func, select

from iirp.access import guest
from iirp.analysis.calendar import ET, session_bounds, sessions
from iirp.config import refresh
from iirp.guest import REQUEST, own_request_id
from iirp.market.long_prices import final_session
from iirp.messages import UserError, msg
from iirp.models import (
    ACTIVE,
    Batch,
    BatchJob,
    Job,
    LongPriceSeries,
    PriceCache,
    RequestScope,
    Security,
    is_long_price_update,
    now,
)

# Six months of bars plus the 24-hour cache's month of buffer when a stock has no cache yet.
DEFAULT_MONTHS = 6


def config():
    return refresh()["manual_refresh"]


def _key(symbol):
    from iirp.market.yahoo import digest
    return digest(["price_refresh", symbol])


def canonical(symbol):
    """A home-strip instrument keeps its own symbol; a stock is a canonical Yahoo symbol."""
    from iirp.market.stock_quotes import symbols_for
    from iirp.market.yahoo import MARKETS
    value = str(symbol or "").strip()
    if value in MARKETS:
        return value
    symbols = symbols_for([value], limit=1)
    if not symbols:
        raise UserError("market.stock_symbols_invalid")
    return symbols[0]


def latest(s, symbol):
    """The newest update of a stock: the owner's, or the current guest's own (``iirp.guest``;
    a guest process reads only its own and automatic batches)."""
    query = select(Batch).where(Batch.scope_key == _key(symbol))
    if REQUEST.get() is not None:
        query = query.where(Batch.request_id.startswith(own_request_id("")))
    elif not guest():
        query = query.where(Batch.trigger != "guest")
    return s.scalar(query.order_by(Batch.created_at.desc()).limit(1))


def _security(s, symbol):
    from iirp.jobs.batches import advisory
    advisory(s, ["security", symbol])
    security = s.scalar(select(Security).where(Security.symbol == symbol).order_by(Security.id).limit(1))
    if security is None:
        security = Security(symbol=symbol)
        s.add(security)
        s.flush()
    return security


def request_stock(s, symbol, start=None):
    """Queue one stock's update, unless the same stock was asked for within the cooldown."""
    from iirp.jobs.batches import advisory
    from iirp.jobs.signals import signal_batch
    symbol = canonical(symbol)
    advisory(s, ["price_refresh", symbol])
    stamp = now()
    previous = latest(s, symbol)
    if previous and previous.created_at + timedelta(seconds=config()["cooldown_seconds"]) > stamp:
        return stock_state(s, symbol, accepted=False)
    security = _security(s, symbol)
    today = stamp.astimezone(ET).date()
    params = {"kind": "market_history", "refresh": "stock", "tickers": [symbol],
              "start_date": str(start) if start else None}
    batch = Batch(request_id=own_request_id("refresh:" + str(uuid4())), scope_key=_key(symbol),
                  kind="market_history", title=msg("refresh.batch", symbol=symbol),
                  params=params, trigger="manual")
    s.add(batch)
    s.flush()
    s.add(RequestScope(batch_id=batch.id, symbol=symbol, security_id=security.id,
                       start_date=start or today, end_date=today))
    s.flush()
    signal_batch(s, batch.id)
    return stock_state(s, symbol, accepted=True)


def date_of(value):
    return value if not isinstance(value, str) else date.fromisoformat(value)


def _populated_series(s, security_id):
    """The stock's active series holding bars; none for a guest when it is kept only for the
    owner (``long_prices.guest_hidden``): a guest's update then reads the 24-hour cache."""
    from iirp.market.long_prices import guest_hidden, has_bars
    row = s.scalar(select(LongPriceSeries).where(LongPriceSeries.security_id == security_id,
                                                 LongPriceSeries.active.is_(True)))
    if row is None or not row.fetched_at or guest_hidden(s, [row]):
        return None
    return row if has_bars(s, row) else None


def _link(s, scope, job):
    if s.get(BatchJob, (scope.id, job.id)) is None:
        s.add(BatchJob(scope_id=scope.id, job_id=job.id, active=True))


def _cache_job(s, scope, batch, security):
    """Fetch the 24-hour cache's range again through today, or join a fetch that covers it."""
    from dateutil.relativedelta import relativedelta

    from iirp.jobs.batches import add_job
    from iirp.market.cache import BUFFER_DAYS, _today, cache_models
    from iirp.market.long_prices import settled
    stamp = now()
    # A guest's update (``cache_models``) reads and fills the guests' caches only.
    model, _ = cache_models()
    audience = "guest" if model is not PriceCache else None
    cache = s.scalar(select(model).where(model.security_id == security.id,
                                         model.expires_at > stamp))
    if cache is not None and cache.provider != "local_long_prices" and settled(
            cache.complete_through, cache.fetched_at, stamp, final_session(as_of=stamp)):
        return None
    today = _today()
    asked = batch.params.get("start_date")
    first = (date_of(asked) if asked else today - relativedelta(months=DEFAULT_MONTHS)) - timedelta(days=BUFFER_DAYS)
    if cache is not None:
        first = min(first, cache.start_date)
    for job in s.scalars(select(Job).where(Job.kind == "market_history", Job.status.in_(ACTIVE),
            Job.target["security_id"].astext == security.id)):
        if job.target.get("audience") == audience and job.target["start_date"] <= str(first) \
                and job.target["end_date"] >= str(today):
            _link(s, scope, job)
            return job
    target = {"symbol": security.symbol, "security_id": security.id, "start_date": str(first),
              "end_date": str(today), "round": batch.request_id,
              "completed_through": final_session(as_of=stamp).isoformat()}
    if audience:
        target["audience"] = audience
    job = add_job(s, scope, "market_history", target)
    job.title = msg("refresh.job.bars", symbol=security.symbol)
    return job


def _quote_job(s, scope, batch, security, *, history):
    """The latest quote: the home-strip fetch for its instruments, the stock quote otherwise."""
    from iirp.jobs.batches import add_job
    from iirp.market.quote_publication import HISTORY_DAYS
    from iirp.market.stock_quotes import KIND
    from iirp.market.yahoo import MARKETS
    today = now().astimezone(ET).date()
    if security.symbol in MARKETS:
        target = {"symbol": security.symbol, "security_id": security.id,
                  "start_date": str(today - timedelta(days=HISTORY_DAYS if history else 40)),
                  "end_date": str(today), "round": batch.request_id}
        if history:
            target["history"] = True
        job = add_job(s, scope, "market_quote", target)
    else:
        shared = next((job for job in s.scalars(select(Job).where(Job.kind == KIND, Job.status.in_(ACTIVE)))
                       if security.symbol in job.target.get("symbols", [])), None)
        if shared is not None:
            _link(s, scope, shared)
            return shared
        job = add_job(s, scope, KIND, {"symbols": [security.symbol], "round": batch.request_id})
    job.title = msg("refresh.job.quote", symbol=security.symbol)
    return job


def plan_stock(s, scope, batch, capacity):
    """Plan one stock's update once: its daily bars (unless already current) and its quote."""
    from iirp.jobs.batch_views import linked_jobs
    from iirp.jobs.batches import add_job
    from iirp.market.long_prices import current, series_job, stood_in
    from iirp.market.yahoo import MARKETS
    security = s.get(Security, scope.security_id)
    checkpoint = scope.checkpoint or {}
    if "jobs" not in checkpoint:
        if security.status == "PENDING":
            identity = add_job(s, scope, "market_identity", {"symbol": scope.symbol, "security_id": security.id})
            if identity.status in ACTIVE:
                scope.status = "RUNNING"
                return
            s.refresh(security)
            if security.status == "PENDING":
                scope.status, scope.wait_reason = "FAILED", identity.error or msg("market.no_quote")
                return
        jobs, bars = [], "current"
        row = _populated_series(s, security.id)
        if row is not None:
            last = final_session(as_of=now())
            if not current(row, last=last) or stood_in(row, last):
                # A series already marked for a whole-range fetch gets it now.
                jobs.append(series_job(s, scope, row, batch.request_id, full=row.needs_full).id)
                bars = "long"
                if row.needs_full:
                    checkpoint = {**checkpoint, "full": True}
        elif security.symbol in MARKETS:
            # The instrument's quote fetch also brings its six months of daily bars.
            bars = "history"
        elif security.status == "VERIFIED":
            job = _cache_job(s, scope, batch, security)
            if job is not None:
                jobs.append(job.id)
                bars = "cache"
        else:
            bars = "unavailable"
        quote = _quote_job(s, scope, batch, security, history=bars == "history")
        jobs.append(quote.id)
        capacity[0] -= len(jobs)
        checkpoint = {**checkpoint, "jobs": list(dict.fromkeys(jobs)), "bars": bars}
        scope.checkpoint = checkpoint
    planned = [job for job in linked_jobs(s, scope.id) if job.id in checkpoint["jobs"]]
    corrected = next((job for job in planned if job.kind == "market_long_history" and job.status == "SUCCEEDED"
                      and (job.result or {}).get("correction")), None)
    if corrected is not None and not checkpoint.get("full"):
        # The recent sessions differed from the saved bars (a split or a source revision): as in
        # the daily update, the whole retained range is fetched again, here at once.
        row = s.get(LongPriceSeries, corrected.target["series_id"])
        job = series_job(s, scope, row, batch.request_id, full=True)
        checkpoint = {**checkpoint, "jobs": [*checkpoint["jobs"], job.id], "full": True}
        scope.checkpoint = checkpoint
        planned.append(job)
    if any(job.status in ACTIVE for job in planned):
        scope.status, scope.wait_reason = "RUNNING", None
    elif all(job.status == "SUCCEEDED" for job in planned):
        scope.status, scope.wait_reason = "READY", None
    else:
        failed = [job for job in planned if job.status != "SUCCEEDED"]
        scope.status = "PARTIAL" if len(failed) < len(planned) else "FAILED"
        scope.wait_reason = next((job.error for job in failed if job.error), msg("market.no_data"))


def _timestamp(value):
    return value.isoformat() if value else None


def stock_state(s, symbol, *, accepted=None):
    """The newest update of one stock: queued, running (with its step), done or failed, and the cooldown."""
    from iirp.jobs.batch_views import linked_jobs
    batch = latest(s, symbol)
    cooldown = config()["cooldown_seconds"]
    result = {"symbol": symbol, "status": "idle", "accepted": accepted, "requested_at": None,
              "finished_at": None, "cooldown_until": None, "cooldown_seconds": cooldown,
              "step": None, "done": 0, "total": 0, "bars": None, "reason": None, "complete_through": None}
    if batch is None:
        return result
    stamp = now()
    until = batch.created_at + timedelta(seconds=cooldown)
    result.update(requested_at=_timestamp(batch.created_at),
                  cooldown_until=_timestamp(until) if until > stamp else None)
    scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
    checkpoint = (scope.checkpoint or {}) if scope else {}
    planned = [job for job in linked_jobs(s, scope.id)] if scope else []
    planned = [job for job in planned if job.id in checkpoint.get("jobs", [job.id for job in planned])]
    finished = [job.finished_at for job in planned if job.finished_at]
    result.update(bars=checkpoint.get("bars"), total=len(planned) or 1,
                  done=sum(job.status not in ACTIVE for job in planned))
    running = next((job for job in planned if job.status == "RUNNING"), None)
    if batch.status in ("SUCCEEDED", "PARTIAL", "FAILED", "CANCELLED") or (
            scope and scope.status in ("READY", "PARTIAL", "FAILED") and "jobs" in checkpoint):
        state = scope.status if scope else batch.status
        result.update(status="done" if state in ("READY", "SUCCEEDED") else "failed" if state in ("FAILED", "CANCELLED") else "partial",
                      finished_at=_timestamp(max(finished, default=batch.updated_at)),
                      reason=scope.wait_reason if scope and state not in ("READY", "SUCCEEDED") else None)
    else:
        result["status"] = "running" if running else "queued"
        if running:
            result["step"] = "quote" if running.kind in ("market_quote", "market_stock_quotes") else "bars"
        elif scope and scope.status == "PARTIAL":
            result["reason"] = scope.wait_reason
    security = s.get(Security, scope.security_id) if scope and scope.security_id else None
    row = _populated_series(s, security.id) if security else None
    if row is not None:
        result["complete_through"] = row.complete_through.isoformat()
    elif security is not None:
        from iirp.market.cache import cache_models
        model, _ = cache_models()
        cache = s.scalar(select(model).where(model.security_id == security.id,
                                             model.expires_at > stamp))
        result["complete_through"] = cache.complete_through.isoformat() if cache and cache.complete_through else None
    return result


# ---- all long-term series ----

def _todays_all_batch(s, stamp):
    """Today's update of every series, if one was asked for: today's long-term updates only."""
    midnight = datetime.combine(stamp.astimezone(ET).date(), time(), tzinfo=ET)
    return s.scalar(select(Batch).where(is_long_price_update(Batch), Batch.created_at >= midnight,
                                        Batch.params["refresh"].astext == "all")
                    .order_by(Batch.created_at.desc()).limit(1))


def seconds_per_symbol(s):
    """Wall time per series of the newest finished long-term update with at least 50 series."""
    from iirp.models import RequestScope as Scope
    counts = (select(Batch.created_at, Batch.updated_at, func.count(Scope.id).label("series"))
              .join(Scope, Scope.batch_id == Batch.id)
              .where(is_long_price_update(Batch), Batch.status.in_(("SUCCEEDED", "PARTIAL")),
                     Batch.created_at > now() - timedelta(days=14))
              .group_by(Batch.id).having(func.count(Scope.id) >= 50)
              .order_by(Batch.created_at.desc()).limit(1))
    row = s.execute(counts).first()
    if row is None:
        return float(config()["seconds_per_symbol"])
    return max(0.2, (row.updated_at - row.created_at).total_seconds() / row.series)


def _session_open(stamp):
    """Whether today's US session has not closed yet (before or during it)."""
    local = stamp.astimezone(ET)
    day = local.date()
    if not sessions(day, day):
        return False
    return local < session_bounds(day)[1]


def all_state(s, *, accepted=None):
    """Updating all long-term series: what is due, the batch running now, its progress and estimate."""
    from iirp.market.long_prices import active_batch, due
    from iirp.market.long_prices import config as long_config
    stamp = now()
    last = final_session(as_of=stamp)
    pace = seconds_per_symbol(s)
    batch = active_batch(s)
    mine = _todays_all_batch(s, stamp)
    symbols, newest = s.execute(select(func.count(), func.max(LongPriceSeries.complete_through))
                                .where(LongPriceSeries.active.is_(True))).one()
    result = {"status": "idle", "accepted": accepted, "last_session": last.isoformat(),
              "symbols": symbols, "complete_through": newest.isoformat() if newest else None,
              "daily_time": long_config()["time"],
              "session_open": _session_open(stamp), "due": 0, "total": 0, "done": 0, "failed": 0,
              "started_at": None, "finished_at": None, "estimate_seconds": None,
              "seconds_per_symbol": round(pace, 2), "origin": None, "batch_id": None}
    if batch is not None:
        scopes = s.execute(select(RequestScope.status, func.count()).where(RequestScope.batch_id == batch.id)
                           .group_by(RequestScope.status)).all()
        counts = dict(scopes)
        total = sum(counts.values())
        done = counts.get("READY", 0) + counts.get("PARTIAL", 0) + counts.get("FAILED", 0)
        result.update(status="running", total=total, done=done,
                      failed=counts.get("PARTIAL", 0) + counts.get("FAILED", 0),
                      started_at=_timestamp(batch.created_at), batch_id=batch.id,
                      origin="manual" if batch.params.get("refresh") == "all" else "daily",
                      estimate_seconds=round((total - done) * pace))
        return result
    result["due"] = len(due(s, stamp, last, daily=False))
    result["estimate_seconds"] = round(result["due"] * pace)
    if mine is not None:
        counts = dict(s.execute(select(RequestScope.status, func.count())
                                .where(RequestScope.batch_id == mine.id).group_by(RequestScope.status)).all())
        result.update(status="done" if mine.status == "SUCCEEDED" else "partial",
                      total=sum(counts.values()), done=sum(counts.values()),
                      failed=counts.get("PARTIAL", 0) + counts.get("FAILED", 0),
                      started_at=_timestamp(mine.created_at), finished_at=_timestamp(mine.updated_at),
                      origin="manual", batch_id=mine.id)
    return result


def request_all(s):
    """Update every long-term series to the latest completed session now, once.

    While an update (this one or the daily one) is queued or running, a second
    request returns its progress instead of queueing again.
    """
    from iirp.jobs.batches import _create
    from iirp.market.long_prices import active_batch, due, history_start, lock, reconcile
    lock(s)
    if active_batch(s) is not None:
        return all_state(s, accepted=False)
    reconcile(s)
    stamp = now()
    last = final_session(as_of=stamp)
    symbols = due(s, stamp, last, daily=False)
    if not symbols:
        return all_state(s, accepted=False)
    batch, _ = _create(s, {"kind": "market_history", "request_id": "long-refresh:" + str(uuid4()),
        "purpose": msg("long_prices.refresh_purpose"), "tickers": sorted(symbols),
        "start_date": str(history_start()), "end_date": str(last), "long_prices": True, "refresh": "all"},
        trigger="automatic")
    batch.title = msg("long_prices.refresh_title", count=len(symbols))
    return all_state(s, accepted=True)
