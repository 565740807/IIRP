"""24-hour daily price cache.

Each security has at most one cached provider response. One request covers the
whole needed range plus a month of buffer, so every bar shares one adjustment
basis and nothing is versioned or stitched. Within 24 hours of the fetch every
analysis, chart and ±n-session window reuses it; a need outside the cached
range fetches the security again as one wider range. Expired caches and the
research results computed from them are deleted by the worker.
"""

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import object_session

from iirp.messages import UserError, msg
from iirp.models import (
    ACTIVE,
    AnalysisRequest,
    AnalysisResult,
    Batch,
    Job,
    PriceCache,
    PriceCacheBar,
    RequestScope,
    Security,
    is_long_price_update,
    now,
)

# Bar problems listed in a job error; the cache details keep the dates.
REASON_LIMIT = 20


def _defaults():
    from iirp.jobs.profiles import profiles

    normal = profiles()["normal_usage"]
    return normal["price_cache_hours"], normal["price_buffer_days"]


CACHE_HOURS, BUFFER_DAYS = _defaults()
EXPIRY_BATCH = 200
BAR_FIELDS = ("open", "high", "low", "close", "adj_close", "volume")


def cache_models(guest=None):
    """``(cache, bar)`` models of the reader's 24-hour caches: the owner's ``price_cache``, or for
    a guest (``iirp.access.for_guest``; ``guest`` overrides it, as a fetch job's ``audience``
    says) ``guest_price_cache``. Each side reads and writes only its own, so a guest neither reads
    what the owner's watchlist or reading put there (a local copy of a series kept only for the
    owner, its splits and its early bars) nor changes what the owner reads."""
    from iirp.access import for_guest
    from iirp.models import GuestPriceCache, GuestPriceCacheBar
    if for_guest() if guest is None else guest:
        return GuestPriceCache, GuestPriceCacheBar
    return PriceCache, PriceCacheBar


def fetch_audience(guest=None):
    """The condition that a ``market_history`` job fills the reader's caches (``cache_models``):
    a guest's carry ``audience`` "guest" in their target, the owner's none. Its state (running,
    failed today) is only the reader's to see."""
    audience = Job.target["audience"].astext
    return audience == "guest" if cache_models(guest)[0] is not PriceCache else audience.is_(None)


def bar_model(cache):
    """The bar model of a cache row: a series', the owner's 24-hour cache's or a guest's."""
    from iirp.models import GuestPriceCache, GuestPriceCacheBar, LongPriceBar, LongPriceSeries
    if isinstance(cache, LongPriceSeries):
        return LongPriceBar
    return GuestPriceCacheBar if isinstance(cache, GuestPriceCache) else PriceCacheBar


def input_dataset(s, dataset_id):
    """The prices an analysis input names: the reader's 24-hour cache (``cache_models``) or, for
    a guest, who reads a long-term series as it is (``ensure_prices``), that series; None once
    replaced."""
    from iirp.access import for_guest
    from iirp.models import LongPriceSeries
    found = s.get(cache_models()[0], dataset_id)
    return s.get(LongPriceSeries, dataset_id) if found is None and for_guest() else found


def provider_of(cache):
    """Where a cache's bars came from; a long-term series' are the local ones."""
    from iirp.models import LongPriceSeries
    return "local_long_prices" if isinstance(cache, LongPriceSeries) else cache.provider


def current_cache(s, security_id, *, at=None):
    """The unexpired cache of a security, or None."""
    model, _ = cache_models()
    cache = s.scalar(select(model).where(
        model.security_id == security_id, model.expires_at > (at or now())))
    if cache is not None:
        return cache
    from iirp.market.long_prices import local_series
    return local_series(s, security_id)


def display_cache(s, security_id):
    """The bars a chart or a before/after-n window reads.

    The current cache, unless the long-term series holds newer sessions: after an
    update of the series (daily or "update now") a 24-hour copy built from it
    earlier is older. Analyses keep reading ``current_cache``.
    """
    cache = current_cache(s, security_id)
    from iirp.market.long_prices import local_series
    from iirp.models import LongPriceSeries
    if cache is None or isinstance(cache, LongPriceSeries):
        return cache
    row = local_series(s, security_id)
    if (row is not None and row.start_date <= cache.start_date
            and (row.complete_through, row.fetched_at) > (cache.complete_through or date.min, cache.fetched_at)):
        return row
    return cache


def display_caches(s, security_ids, *, at=None):
    """``display_cache`` of many securities in two queries: security id → cache."""
    from iirp.market.long_prices import guest_hidden
    from iirp.models import LongPriceBar, LongPriceSeries

    ids = sorted(set(security_ids))
    if not ids:
        return {}
    model, _ = cache_models()
    caches = {row.security_id: row for row in s.scalars(select(model).where(
        model.security_id.in_(ids), model.expires_at > (at or now())))}
    # The rows ``local_series`` would read: active, fetched and holding bars.
    series = {row.security_id: row for row in s.scalars(select(LongPriceSeries).where(
        LongPriceSeries.security_id.in_(ids), LongPriceSeries.active.is_(True),
        LongPriceSeries.fetched_at.is_not(None), LongPriceSeries.start_date.is_not(None),
        LongPriceSeries.complete_through.is_not(None),
        select(LongPriceBar.cache_id).where(LongPriceBar.cache_id == LongPriceSeries.id).exists()))}
    hidden = guest_hidden(s, series.values())
    series = {key: row for key, row in series.items() if row.symbol.upper() not in hidden}
    result = {}
    for security_id in ids:
        cache, row = caches.get(security_id), series.get(security_id)
        newer = row is not None and cache is not None and row.start_date <= cache.start_date and (
            (row.complete_through, row.fetched_at) > (cache.complete_through, cache.fetched_at))
        if cache is None or newer:
            cache = row
        if cache is not None:
            result[security_id] = cache
    return result


def price_expiry(cache):
    from iirp.models import LongPriceSeries
    return None if cache is None or isinstance(cache, LongPriceSeries) else cache.expires_at


def cache_facts(cache):
    """Fetch time and expiry shown with every price-based reading."""
    if cache is None:
        return {"price_cache_id": None, "price_fetched_at": None, "price_expires_at": None,
                "price_expired": True}
    expiry = price_expiry(cache)
    return {"price_cache_id": cache.id, "price_fetched_at": cache.fetched_at.isoformat(),
            "price_expires_at": expiry.isoformat() if expiry else None,
            "price_expired": bool(expiry and expiry <= now())}


def price_bars(s, security_id, cache_id=None, *, ranges=None):
    """Bars of the given cache (or the current one) as plain strings."""
    cache = s.get(cache_models()[0], cache_id) if cache_id else current_cache(s, security_id)
    from iirp.models import LongPriceSeries
    if cache is None and cache_id:
        cache = s.get(LongPriceSeries, cache_id)
    if cache is None or cache.security_id != security_id:
        return [], None
    if isinstance(cache, LongPriceSeries):
        # A saved id is read again later; the series may since hold bars a guest cannot read.
        from iirp.market.long_prices import guest_hidden
        if guest_hidden(s, [cache]):
            return [], None
    bars = bar_model(cache)
    query = select(bars).where(bars.cache_id == cache.id)
    if ranges is not None:
        from iirp.analysis.dependencies import range_predicate
        query = query.where(range_predicate(bars.session_date, ranges))
    rows = s.scalars(query.order_by(bars.session_date)).all()
    return [
        {
            "date": row.session_date.isoformat(),
            **{k: str(getattr(row, k)) if getattr(row, k) is not None else None for k in BAR_FIELDS},
            "status": row.status,
            "reason": row.reason,
        }
        for row in rows
    ], cache


def bars_version(s, cache):
    """What changes whenever a cache's bars do, as JSON: a 24-hour cache is written once (a
    new fetch is a new cache); the long-term series is updated in place, moving its fetch
    time, its generation or its latest saved session."""
    from iirp.models import LongPriceBar, LongPriceSeries
    if cache is None:
        return None
    if not isinstance(cache, LongPriceSeries):
        return ["cache", cache.id, cache.fetched_at.isoformat()]
    latest = s.scalar(select(func.max(LongPriceBar.session_date))
                      .where(LongPriceBar.cache_id == cache.id))
    return ["series", cache.id, cache.generation, cache.fetched_at.isoformat(),
            str(cache.start_date), str(cache.complete_through), str(latest)]


def _chart_cache(s, symbol):
    """(security, ``display_cache``) of a code as the chart reads it."""
    from iirp.models import Security
    security = s.scalar(select(Security).where(Security.symbol == symbol)
                        .order_by(Security.id).limit(1))
    return security, display_cache(s, security.id) if security else None


def chart_bars(s, symbol, start: date, end: date | None = None) -> dict:
    """A stock's valid daily bars from ``start`` (to ``end``) for its chart, as the bars read
    answers them (``symbol`` as the provider writes it)."""
    security, cache = _chart_cache(s, symbol)
    if cache is None:
        return {"ticker": symbol, "status": "not_fetched"}
    rows, _ = price_bars(s, security.id, cache.id, ranges=[(start, end or date.max)])
    expiry = price_expiry(cache)
    return {"ticker": symbol, "status": "ready",
            "bars": [row for row in rows if row["status"] == "VALID"],
            "fetched_at": cache.fetched_at.isoformat(),
            "expires_at": expiry.isoformat() if expiry else None, "local": long_term(cache)}


def chart_inputs(s, symbol) -> list:
    """What ``chart_bars`` reads besides the bars, with their version, as JSON."""
    security, cache = _chart_cache(s, symbol)
    return [security.id if security else None, type(cache).__name__, bars_version(s, cache)]


def long_term(cache):
    """Whether the bars come from the long-term series (itself or a copy built from it)."""
    from iirp.models import LongPriceSeries
    return isinstance(cache, LongPriceSeries) or (cache is not None and cache.provider == "local_long_prices")


def settled_session(cache, calendar="XNYS", at=None):
    """The latest completed session a cache has to hold to count as current.

    A session counts once its daily bar is final (``long_prices.final_session``).
    The long-term series is brought up to date at the daily time after the close,
    and on request before it (``ensure_prices``). Until that security's queued or
    running daily task ends, and while a session the source published late is
    still being retried, it may stand one session behind: the missing session is
    pending, and downloading the whole range into a 24-hour cache would only
    repeat what the daily update fetches.
    """
    from iirp.analysis.calendar import previous_session
    from iirp.market.long_prices import final_session

    stamp = at or now()
    last = final_session(as_of=stamp, calendar=calendar)
    if long_term(cache) and (daily_update_pending(cache, last) or latest_session_retried(cache, stamp, last)):
        return previous_session(last, calendar)
    return last


def latest_session_retried(cache, stamp, last):
    """The series behind this cache is still retrying the latest session (see long_prices)."""
    from iirp.market.long_prices import latest_retry_pending
    from iirp.models import LongPriceSeries
    if isinstance(cache, LongPriceSeries):
        return latest_retry_pending(cache, stamp, last)
    s = object_session(cache)
    row = s and s.scalar(select(LongPriceSeries).where(
        LongPriceSeries.security_id == cache.security_id, LongPriceSeries.active.is_(True)))
    return row is not None and latest_retry_pending(row, stamp, last)


def daily_update_pending(cache, last):
    """Only this security's unfinished automatic update for this session grants grace."""
    s = object_session(cache)
    if s is None:
        return False
    return s.scalar(select(RequestScope.id).join(Batch, Batch.id == RequestScope.batch_id)
        .outerjoin(Job, Job.id == RequestScope.checkpoint["job_id"].astext).where(
            RequestScope.security_id == cache.security_id,
            RequestScope.status.in_(("QUEUED", "RUNNING")),
            Batch.status.in_(("QUEUED", "RUNNING")), Batch.trigger == "automatic",
            is_long_price_update(Batch),
            RequestScope.end_date == last,
            (Job.id.is_(None) | Job.status.in_(("QUEUED", "RUNNING"))))
        .limit(1)) is not None


def analysis_cutoff(s, symbols, completed):
    """Freeze a shared analysis frontier before any ticker can publish a result.

    Only the one session awaiting the daily update can lower the frontier;
    older gaps still require ordinary acquisition. Saved requests retain this
    frontier even when the daily update finishes during their computation.
    """
    from iirp.market.long_prices import local_series
    cutoff = completed
    for security in s.scalars(select(Security).where(Security.symbol.in_(symbols))):
        cache = current_cache(s, security.id)
        if cache is None or not long_term(cache):
            continue
        # An unexpired copy made earlier may stand behind the series it is rebuilt from.
        through = max((row.complete_through for row in (cache, local_series(s, security.id))
                       if row is not None and row.complete_through is not None), default=None)
        if through is None:
            continue
        settled = settled_session(cache, security.calendar or "XNYS")
        if settled < completed and settled <= through < completed:
            cutoff = min(cutoff, through)
    return cutoff


def covers(cache, start, end, calendar="XNYS"):
    """Whether a cache answers [start, end]; sessions not yet closed are not needed."""
    needed_end = min(end, settled_session(cache, calendar))
    if needed_end < start:
        return True  # Only future sessions: nothing can be fetched yet.
    covered = cache is not None and cache.start_date is not None and cache.complete_through is not None and cache.start_date <= start and cache.complete_through >= needed_end
    if not covered:
        return False
    if long_term(cache):
        accepted = set(cache.details.get("accepted_missing_dates", []))
        return not any(str(start) <= day <= str(needed_end) and day not in accepted
                       for day in cache.details.get("missing_dates", []))
    return True


def coverage_for(s, security, start, end, *, cache_id=None):
    from iirp.analysis.calendar import sessions

    if not security or security.status != "VERIFIED" or not security.calendar:
        return {
            "start_date": str(start),
            "end_date": str(end),
            "status": "IDENTITY_PENDING",
            "reasons": [msg("market.identity_pending")],
        }
    expected = sessions(start, end, security.calendar)
    bars, cache = price_bars(s, security.id, cache_id, ranges=[(start, end)])
    selected = {b["date"]: b for b in bars}
    expected_days = {d.isoformat() for d in expected}
    valid = {d for d, b in selected.items() if b["status"] == "VALID"} & expected_days
    missing = [d.isoformat() for d in expected if d.isoformat() not in valid]
    reasons = sorted({b["reason"] for b in selected.values() if b.get("reason")})
    if cache and cache.details.get("reason"):
        reasons.append(cache.details["reason"])
    # Sessions that have not closed yet, or that the daily update has not brought
    # into the long-term series yet, are pending, not gaps.
    completed = settled_session(cache, security.calendar).isoformat()
    gaps = [d for d in missing if d <= completed]
    return {
        "start_date": str(start),
        "end_date": str(end),
        "expected_sessions": len(expected),
        "available_sessions": len(selected),
        "valid_sessions": len(valid),
        "missing_dates": missing,
        "status": "NOT_FETCHED" if cache is None else "COMPLETE" if not gaps else "PARTIAL" if valid else "NOT_FETCHED",
        "basis": "SPLIT_ONLY" if cache else "UNVERIFIED_PROVIDER_RECORDS",
        "cache_id": cache.id if cache else None,
        "as_of": cache.fetched_at.isoformat() if cache else None,
        "expires_at": price_expiry(cache).isoformat() if price_expiry(cache) else None,
        "first_valid_date": min(valid) if valid else None,
        "last_valid_date": max(valid) if valid else None,
        "reasons": list(dict.fromkeys(reasons)),
    }


def _today():
    from iirp.analysis.calendar import ET

    return now().astimezone(ET).date()


def ensure_prices(s, scope, security, start, end, *, title=None):
    """Plan at most one fetch so this security's cache covers [start, end].

    Returns the current cache (when it covers the need) and the linked fetch job
    (when one is running or has ended without producing a covering cache). A guest's batch
    (``cache_models``) reads a covering series as it is, and fetches into the guests' caches.
    """
    from iirp.analysis.calendar import previous_session
    from iirp.jobs.batches import add_job

    calendar = security.calendar or "XNYS"
    from iirp.market.long_prices import final_session, latest_job, local_series, materialize
    from iirp.models import LongPriceSeries
    cache = current_cache(s, security.id)
    if isinstance(cache, LongPriceSeries):
        cache = None
    if covers(cache, start, end, calendar):
        return {"cache": cache, "job": None}
    local = local_series(s, security.id, start, end)
    if local is None:
        stamp = now()
        job = latest_job(s, scope, security, start, end, at=stamp)
        if job is not None and job.status in ACTIVE:
            return {"cache": cache, "job": job}
        if job is not None:
            # The fetch ended without the latest session (not published yet, or failed):
            # answer through the session before, as the daily update would leave it.
            final = final_session(as_of=stamp, calendar=calendar)
            local = local_series(s, security.id, start, previous_session(final, calendar))
            if local is not None:
                _late_session(s, scope, final)
    guest = cache_models()[0] is not PriceCache
    if local is not None and guest:
        return {"cache": local, "job": None}
    if local is not None:
        cache = materialize(s, local, start)
        if long_term(cache):
            # The series covers the need. Its copy lists the sessions before a
            # later listing as missing; downloading would not add them.
            return {"cache": cache, "job": None}
    for job in s.scalars(select(Job).where(
            Job.kind == "market_history", Job.status.in_(ACTIVE),
            Job.target["security_id"].astext == security.id)):
        if job.target.get("audience") != ("guest" if guest else None):
            continue  # The owner's fetch fills the owner's cache, a guest's the guests'.
        if job.target["start_date"] <= str(start) and job.target["end_date"] >= str(min(end, _today())):
            add_job(s, scope, job.kind, job.target)
            return {"cache": cache, "job": job}
    # Through today: later needs reuse it, and no future date is requested.
    first, last = start - timedelta(days=BUFFER_DAYS), _today()
    if cache is not None:
        # One wider request replaces the cache; earlier views keep their range.
        first, last = min(first, cache.start_date), max(last, cache.end_date)
    target = {"symbol": security.symbol, "security_id": security.id,
              "start_date": str(first), "end_date": str(last),
              # Crossing the exchange close requires a new fetch, even on the
              # same date. Repeated planning still shares one complete range.
              "round": _today().isoformat(),
              "completed_through": final_session(as_of=now(), calendar=calendar).isoformat()}
    if guest:
        target["audience"] = "guest"
    job = add_job(s, scope, "market_history", target)
    if title:
        job.title = title
    return {"cache": cache, "job": job}


def _late_session(s, scope, day):
    """A research ending on ``day`` reads through the session before: it waits for that bar."""
    from iirp.models import AnalysisRequest
    request = s.scalar(select(AnalysisRequest).where(AnalysisRequest.batch_id == scope.batch_id))
    if (request is not None and request.params.get("cutoff_date") == str(day)
            and not request.params.get("daily_update_pending")):
        request.params = {**request.params, "daily_update_pending": str(day)}


def fetch_state(ensured):
    """Scope status and wait reason for a price need."""
    job = ensured["job"]
    if job is None:
        return "READY", None
    if job.status in ACTIVE:
        return "RUNNING", None
    return "PARTIAL", job.error or msg("market.no_data_retry")


def persist_prices(s, job, response):
    """Replace this security's cache with one validated response.

    The caller owns the lease fence. A narrower response does not replace a
    wider unexpired cache that was saved meanwhile. A local long-term copy may
    replace it when that cache cannot answer the copy's actual completed span.
    """
    from iirp.analysis.calendar import previous_session, sessions
    from iirp.market.long_prices import final_session
    from iirp.market.yahoo import digest, number, price_identity_conflicts, validate_bar

    security = s.get(Security, job.target["security_id"])
    s.execute(text("SELECT pg_advisory_xact_lock(:key)"),
              {"key": int(digest(["price_cache", security.id])[:15], 16)})
    calendar = security.calendar or "XNYS"
    start, end = (date.fromisoformat(job.target[key]) for key in ("start_date", "end_date"))
    provider = response.get("provider", "yfinance")
    conflicts = price_identity_conflicts(s, security, response, provider)
    if conflicts:
        return {"records": 0, "cached": False, "reason": msg("common.items", items=conflicts)}
    records = {}
    for record in response.get("records", []):
        day = date.fromisoformat(record["date"])
        if not start <= day <= end:
            continue
        if day in records:
            raise UserError("market.duplicate_session")
        records[day] = record
    if not records:
        return {"records": 0, "cached": False, "reason": msg("market.empty_response")}
    completed = final_session(as_of=now(), calendar=calendar)
    # A copy of the long-term series is complete only as far as the series is.
    through = min(completed, date.fromisoformat(response["complete_through"])) if response.get("complete_through") else completed
    expected = set(sessions(start, min(end, completed), calendar))
    calendar_days = sessions(previous_session(start, calendar), end, calendar)
    predecessors = dict(zip(calendar_days[1:], calendar_days[:-1]))
    rows, closes, reasons, valid = [], {}, [], set()
    # A copy of the long-term series takes its bars as saved there: that store keeps a stock's own
    # large moves, and a copy without them would answer differently from every page reading it.
    checked = provider == "local_long_prices"
    for day, record in sorted(records.items()):
        values, status, reason = validate_bar(record, security, completed)
        if day not in expected and day <= completed:
            status, reason = "INVALID", msg("market.bar.not_session")
        actions = {field: number(record.get(field)) for field in ("dividends", "splits")}
        if any(value is not None and value < 0 for value in actions.values()):
            status, reason = "NEEDS_REVIEW", msg("market.bar.bad_action")
        if status == "VALID" and not checked and security.instrument in ("EQUITY", "ETF"):
            prior_close = closes.get(predecessors.get(day))
            split_boundary = actions["splits"] not in (None, Decimal(0), Decimal(1))
            if prior_close and not split_boundary and abs(values["close"] / prior_close - 1) >= Decimal("0.5"):
                status, reason = "NEEDS_REVIEW", msg("market.bar.jump")
        if status == "VALID":
            closes[day] = values["close"]
            valid.add(day)
        if reason and status != "UNCONFIRMED":
            reasons.append(msg("market.bar.dated", day=day, reason=reason))
        rows.append({"session_date": day, **values, **actions, "status": status, "reason": reason})
    missing = sorted(str(day) for day in expected - set(records))
    invalid = sorted(str(day) for day in expected & set(records) - valid)
    # A guest's fetch (``ensure_prices``, ``refresh``) fills the guests' caches; so does one
    # planned before fetches named their audience, when only guests wait for it.
    guest = job.target.get("audience") == "guest"
    if "audience" not in job.target and isinstance(job, Job):
        from iirp.jobs.queue import guests_only
        guest = guests_only(s, job.id)
    model, bars = cache_models(guest)
    existing = s.scalar(select(model).where(model.security_id == security.id).with_for_update())
    local_fills_gap = (existing is not None and provider == "local_long_prices"
                      and through >= (existing.complete_through or date.min)
                      and not covers(existing, start, min(end, through), calendar))
    if (existing is not None and existing.expires_at > now() and not local_fills_gap
            and not (start <= existing.start_date and end >= existing.end_date)):
        return {"records": len(records), "cached": False, "superseded_by": existing.id,
                "message": msg("market.cache_superseded")}
    if existing is not None:
        s.delete(existing)
        s.flush()
    fetched = now()
    reasons = list(dict.fromkeys(reasons))
    if len(reasons) > REASON_LIMIT:
        reasons = [*reasons[:REASON_LIMIT], msg("common.more", count=len(reasons) - REASON_LIMIT)]
    reason = msg("common.items", items=reasons) if reasons else ""
    cache = model(
        security_id=security.id, start_date=start, end_date=end, complete_through=through,
        provider=provider, fetched_at=fetched, expires_at=fetched + timedelta(hours=CACHE_HOURS),
        details={"records": len(records), "missing_dates": missing, "invalid_dates": invalid,
                 "reason": reason, "library_version": response.get("library_version"),
                 "provider_as_of": response.get("fetched_at")},
    )
    s.add(cache)
    s.flush()
    s.execute(insert(bars), [{"cache_id": cache.id, **row} for row in rows])
    return {"records": len(records), "cached": True, "cache_id": cache.id,
            "expires_at": cache.expires_at.isoformat(), "missing_dates": missing,
            "invalid_dates": invalid, "reason": reason}


def expire_price_cache():
    """Delete expired caches and the research results computed from them."""
    from iirp.db import session
    from iirp.storage.maintenance import lock_analysis_references

    removed = {"price_caches": 0, "analysis_results": 0}
    while True:
        with session() as s, s.begin():
            # Same lock as result publication and exports.
            if not lock_analysis_references(s, wait=False):
                return {**removed, "skipped": "analysis_references_busy"}
            stamp = now()
            lapsed = s.execute(select(AnalysisResult.id, AnalysisResult.analysis_id)
                               .where(AnalysisResult.expires_at <= stamp).limit(EXPIRY_BATCH)).all()
            results = [row.id for row in lapsed]
            if results:
                s.execute(delete(AnalysisResult).where(AnalysisResult.id.in_(results)))
                # Opening that research later fetches again (research_freshness).
                s.execute(update(RequestScope).where(RequestScope.batch_id.in_(
                    select(AnalysisRequest.batch_id).where(
                        AnalysisRequest.id.in_({row.analysis_id for row in lapsed}))))
                    .values(checkpoint=RequestScope.checkpoint.op("||")(
                        func.jsonb_build_object("results_expired_at", stamp.isoformat()))))
            caches = []
            for model, _ in (cache_models(False), cache_models(True)):
                found = s.scalars(select(model.id).where(model.expires_at <= stamp)
                                  .limit(EXPIRY_BATCH)).all()
                if found:
                    s.execute(delete(model).where(model.id.in_(found)))
                caches.extend(found)
        removed["analysis_results"] += len(results)
        removed["price_caches"] += len(caches)
        if len(results) < EXPIRY_BATCH and len(caches) < EXPIRY_BATCH:
            return removed
