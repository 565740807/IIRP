"""Price freshness of a research and the refetch command; reads never call providers."""
from datetime import date, datetime, timedelta

from sqlalchemy import select, text

from iirp.db import session
from iirp.market.yahoo import digest
from iirp.messages import NotFoundError, msg
from iirp.models import (
    AnalysisRequest,
    AnalysisResult,
    Batch,
    Job,
    RequestScope,
    ResearchTrack,
    Security,
    now,
)

# Provider of a price cache rebuilt from the local long-term daily prices.
LOCAL = "local_long_prices"


def freshness(s, request, items=()):
    """When the prices behind this research were fetched and when they expire.

    Results expire with the price caches they used. ``expired`` means at
    least one result has lapsed, so the page should fetch again.
    """
    from iirp.analysis.calendar import last_completed_session

    batch = s.get(Batch, request.batch_id)
    origin = batch.params.get("research_origin_id", request.id)
    track = s.get(ResearchTrack, origin)
    stamp = now()
    rows = s.execute(select(AnalysisResult.expires_at,
                            AnalysisResult.inputs["price_fetched_at"].astext.label("fetched"))
                     .where(AnalysisResult.analysis_id == request.id)).all()
    live = [row for row in rows if row.expires_at is None or row.expires_at > stamp]
    # The worker deletes lapsed results and marks their scopes.
    deleted = s.scalar(select(RequestScope.id).where(
        RequestScope.batch_id == request.batch_id,
        RequestScope.checkpoint["results_expired_at"].astext.is_not(None)).limit(1))
    fetched = [row.fetched for row in live if row.fetched]
    expires = [row.expires_at for row in live if row.expires_at]
    inputs = s.scalars(select(AnalysisResult.inputs).where(AnalysisResult.analysis_id == request.id)).all()
    cache_ids = {identifier for item in inputs if not item.get("price_sources")
                 for identifier in (item.get("dataset_id"), item.get("benchmark_dataset_id"),
                                    (item.get("benchmark") or {}).get("dataset_id"),
                                    (item.get("sector") or {}).get("dataset_id"),
                                    item.get("sector_dataset_id")) if identifier}
    # A guest reads only the guests' caches (``cache_models``).
    from iirp.market.cache import cache_models
    model, _ = cache_models()
    caches = s.execute(select(model, Security.symbol).join(Security, Security.id == model.security_id)
                       .where(model.id.in_(cache_ids)).order_by(model.expires_at, Security.symbol)).all()
    sources = [{"symbol": symbol, "fetched_at": cache.fetched_at.isoformat(),
                "expires_at": cache.expires_at.isoformat(), "local": cache.provider == LOCAL}
               for cache, symbol in caches]
    frozen = [source for item in inputs for source in item.get("price_sources", [])]
    missing = cache_ids - {cache.id for cache, _ in caches}
    # Older results did not freeze input times. Finished fetches retain the
    # exact deletion timestamp even after a wider response replaces the cache.
    from iirp.market.cache import CACHE_HOURS

    jobs = s.scalars(select(Job).where(Job.kind == "market_history",
                                      Job.result["cache_id"].astext.in_(missing))).all() if missing else []
    for job in jobs:
        expires_at = job.result.get("expires_at")
        if expires_at:
            sources.append({"symbol": job.target["symbol"], "expires_at": expires_at,
                            "fetched_at": (datetime.fromisoformat(expires_at)
                                           - timedelta(hours=CACHE_HOURS)).isoformat()})
    sources = list({(source["symbol"], source["fetched_at"]): source
                    for source in [*sources, *frozen]}.values())
    sources.sort(key=lambda source: (
        datetime.fromisoformat(source["expires_at"]), source["symbol"],
    ))
    return {"sources": sources,
        "superseded": superseded(s, request.params, stamp), "origin_id": origin, "latest_id": track.latest_id if track else request.id,
        "latest_completed_session": last_completed_session(as_of=stamp).isoformat(),
        "research_cutoff": request.params.get("cutoff_date"),
        "price_fetched_at": min(fetched, key=datetime.fromisoformat) if fetched else None,
        "price_expires_at": min(expires) if expires else None,
        "expired": len(live) < len(rows) or deleted is not None,
        "refresh_checked_at": track.checked_at if track else None,
        "note": pending_note(request.params.get("daily_update_pending"), stamp)}


def pending_note(pending, stamp):
    """Why the research stops before a closed session: its bar is not final yet, or the daily update."""
    from iirp.analysis.calendar import ET
    from iirp.market.long_prices import settle_time
    if not pending:
        return msg("freshness.cache_note")
    final = settle_time(date.fromisoformat(pending))
    if stamp < final:
        return msg("freshness.close_settling", day=pending, time=final.astimezone(ET).strftime("%H:%M"))
    return msg("freshness.daily_update_pending", day=pending)


def superseded(s, params, stamp):
    """Whether a new research with the same conditions would read a later final session.

    - A research made after the close, before that session's bar was final or while its
      daily update ran, waited for it (``daily_update_pending``): once a new research would
      no longer stop before it.
    - A research that ends on that session although its bar had not arrived (the source
      published it late) waited for it too: once the long-term bars hold it.
    - A monthly or interval research ending before the latest final session (one made in
      a session, which may have shown today as provisional), or an event analysis with a
      window reaching a session after its cutoff through that one: once the long-term bars
      of all its stocks and references (its benchmark and, for an automatic sector choice,
      each stock's sector ETF) hold that session, so the new one reads them only.
      A code without a long-term series counts from the session's settle time: the new
      research fetches its 24-hour cache once.

    The page then fetches again once.
    """
    from iirp.market.cache import analysis_cutoff
    from iirp.market.long_prices import final_session
    latest = final_session(as_of=stamp)
    final = str(latest)
    pending = params.get("daily_update_pending")
    if not pending and (params.get("cutoff_date", final) >= final or not _reaches(params, latest)):
        return False
    from iirp.analysis.requests import cutoff_symbols
    symbols = [symbol for symbol in cutoff_symbols(s, params) if symbol]
    if pending and params.get("cutoff_date", "") >= pending:
        held = [through for through in saved_through(s, symbols) if through is not None]
        return bool(held) and min(held) >= pending
    if pending:
        return final >= pending and str(analysis_cutoff(s, symbols, latest)) >= pending
    return all(through is None or through >= final for through in saved_through(s, symbols))


def _reaches(params, latest):
    """Whether a session after the research's cutoff, through ``latest``, changes its result."""
    if params.get("kind") in ("monthly", "interval"):
        return True
    if params.get("kind") != "event_dates":
        return False
    from iirp.analysis.event_windows import reaches
    return reaches(params["events"], params["n"], date.fromisoformat(params["cutoff_date"]), latest,
                   earnings=params.get("event_kind") == "earnings")


def saved_through(s, symbols):
    """The last complete session of each code's active long-term series (None without one)."""
    from iirp.market.long_prices import local_series
    found = {security.symbol: local_series(s, security.id)
             for security in s.scalars(select(Security).where(Security.symbol.in_(symbols)))}
    return [str(found[symbol].complete_through) if found.get(symbol) else None
            for symbol in symbols]


def refresh_analysis(analysis_id, force=False):
    """Fetch again: automatically once results expire or the session the research
    waited for is final, or when asked (``force``).

    The new research keeps the same conditions with the latest completed
    session as its cutoff; caches that still cover it are reused.
    """
    from iirp import models
    from iirp.analysis import requests
    from iirp.api.schemas import AnalysisInput

    with session() as s, s.begin():
        request = s.get(AnalysisRequest, analysis_id)
        if not request:
            raise NotFoundError("analysis.not_found")
        source_batch = s.get(Batch, request.batch_id)
        origin = source_batch.params.get("research_origin_id", request.id)
        s.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": "research-refresh:" + origin})
        track = s.get(ResearchTrack, origin)
        if track:
            request = s.get(AnalysisRequest, track.latest_id)
        else:
            track = ResearchTrack(origin_id=origin, latest_id=request.id)
            s.add(track)
        batch = s.get(Batch, request.batch_id)
        current = freshness(s, request)
        from iirp.analysis.event_windows import CALCULATION_VERSION as EVENT_VERSION
        from iirp.analysis.research import CALCULATION_VERSION as RESEARCH_VERSION
        version = EVENT_VERSION if request.params["kind"] == "event_dates" else RESEARCH_VERSION
        result_versions = s.scalars(select(AnalysisResult.inputs["calculation_version"].astext)
            .where(AnalysisResult.analysis_id == request.id)).all()
        outdated = bool(result_versions) and any(saved != version for saved in result_versions)
        # A running replacement answers repeated opens; older calculations remain
        # readable while their current local variant is recomputed.
        if batch.status in models.ACTIVE or (not force and not current["expired"] and not current["superseded"]
                                             and not outdated):
            track.checked_at = now()
            s.flush()
            return _view(s, request)
        if force:
            import uuid
            command_id = "refetch:" + uuid.uuid4().hex
        else:
            # Repeated automatic checks of the same lapsed research reuse one command.
            command_id = "refetch:" + digest([origin, request.id])
        if request.params["kind"] == "event_dates":
            from iirp.events.service import repeat_analysis
            child_id = repeat_analysis(s, request, command_id).id
        else:
            values = batch.params.get("analysis_input", request.params)
            values = {key: value for key, value in values.items() if key in AnalysisInput.model_fields}
            values["request_id"] = command_id
            created = requests.create_analysis(AnalysisInput.model_validate(values).model_dump(mode="json"), retry_generation=command_id)
            child_id = created["id"]
        child = s.get(AnalysisRequest, child_id)
        child_batch = s.get(Batch, child.batch_id)
        child_batch.params = {**child_batch.params, "research_origin_id": origin}
        child_batch.title = batch.title
        track.latest_id, track.fingerprint, track.checked_at = child.id, command_id[-64:], now()
        s.flush()
        return _view(s, child)


def _view(s, request):
    """The page view of the latest research of a track: event analyses have their own."""
    if request.params["kind"] == "event_dates":
        from iirp.events.service import analysis_view
        return analysis_view(s, request)
    from iirp.analysis.requests import analysis_view
    return analysis_view(s, request)
