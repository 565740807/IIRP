"""Analysis requests: create, reuse cached results, read, export and refetch."""

import csv
import io

from sqlalchemy import select

from iirp.db import session
from iirp.jobs.batch_views import batch_view, linked_jobs
from iirp.jobs.batches import ET, _create
from iirp.jobs.planner import _plan_compute
from iirp.messages import NotFoundError, UserError
from iirp.models import (
    ACTIVE,
    AnalysisRequest,
    AnalysisResult,
    Batch,
    RequestReceipt,
    RequestScope,
    Security,
    now,
)


def cutoff_symbols(s, params):
    """The codes whose unfinished daily update can hold an analysis's cutoff back a session:
    its stocks, its benchmark and the sector references it compares the stocks with."""
    from iirp.analysis.sector_benchmarks import reference_symbols
    stocks = ([event["ticker"] for event in params["events"]] if params.get("kind") == "event_dates"
              else params["tickers"])
    return [*stocks, params.get("benchmark"),
            *reference_symbols(s, params.get("sector_benchmark"), stocks)]


def create_analysis(params, *, retry_generation=None):
    from iirp.guest import own_request_id
    with session() as s:
        # A guest's request finds only the guest's own (``jobs.batches._create`` makes it so).
        receipt = s.get(RequestReceipt, own_request_id(params["request_id"]))
        if receipt:
            request = s.scalar(
                select(AnalysisRequest).where(AnalysisRequest.batch_id == receipt.batch_id)
            )
            saved_batch = s.get(Batch, receipt.batch_id)
            asked = saved_batch.params.get("analysis_input", request.params) if request else None
            if asked != submitted_input(params):
                raise UserError("analysis.request_id_reused")
            return analysis_view(s, request)
    with session() as s, s.begin():
        identifier = open_request(s, params, now(), retry_generation=retry_generation).id
    # Commit the durable command before cache lookup or response reads. Creation
    # locks protect request/scope/security identity, not result decoding or full
    # coverage serialization for this request's HTTP response.
    _reuse_analysis_cache(identifier)
    return get_analysis(identifier)


def submitted_input(params):
    """The question as asked: a month needs no interval dates, so equal questions stay equal."""
    ignored = {"request_id"} | ({"start_mmdd", "end_mmdd"} if params["kind"] == "monthly" else set())
    return {k: v for k, v in params.items() if k not in ignored}


def open_request(s, params, stamp, *, trigger="manual", retry_generation=None):
    """The analysis request of ``params`` (an ``AnalysisInput``) with its batch, in ``s``:
    its conditions frozen at ``stamp``, or the one its request id already made."""
    from iirp.analysis.calendar import last_completed_session
    from iirp.analysis.history_range import price_range
    from iirp.analysis.research import _interval_rules, plan_scope
    from iirp.market.cache import analysis_cutoff
    from iirp.market.long_prices import final_session

    submitted = submitted_input(params)
    # A session counts once its daily bar is final; until then the one before.
    closed = last_completed_session(as_of=stamp)
    completed = final_session(as_of=stamp)
    cutoff = analysis_cutoff(s, cutoff_symbols(s, params), completed)
    as_of_date = stamp.astimezone(ET).date()
    # Conditions are frozen with their cutoff and current year, so a refetch
    # after 24 hours recomputes the same question up to the newest close.
    effective = {**submitted, "cutoff_date": cutoff.isoformat(),
                 "daily_update_pending": closed.isoformat() if cutoff < closed else None,
                 "current_year": _interval_rules(submitted, as_of_date)[3]
                 if params["kind"] == "interval" else params.get("current_year") or as_of_date.year}
    start, end = plan_scope(effective, today=completed)
    collection = {
        "request_id": params["request_id"],
        "kind": "market_history",
        "tickers": params["tickers"],
        "historical_years": params["historical_years"],
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "purpose": params["kind"],
        "analysis_params": effective,
        "analysis_input": submitted,
        "intent": "fetch",
    }
    if retry_generation:
        collection["retry_generation"] = retry_generation
    collection["price_range"] = price_range(collection, stamp, collection=(start, end))
    effective["price_range"] = collection["price_range"]
    batch, _ = _create(s, collection, trigger=trigger)
    request = s.scalar(select(AnalysisRequest).where(AnalysisRequest.batch_id == batch.id))
    if request is None:
        request = AnalysisRequest(batch_id=batch.id, params=effective)
        s.add(request)
        s.flush()
    return request


def _reuse_analysis_cache(identifier):
    """Optional immediate reuse, fenced like the ordinary durable planner.

    Each scope is reused in its own short transaction, as the planner plans it.
    """
    with session() as s:
        request = s.get(AnalysisRequest, identifier)
        if request is None:
            raise NotFoundError("analysis.not_found")
        scope_ids = s.scalars(select(RequestScope.id)
                              .where(RequestScope.batch_id == request.batch_id)
                              .order_by(RequestScope.id)).all()
    for scope_id in scope_ids:
        with session() as s, s.begin():
            batch = s.scalar(
                select(Batch).where(Batch.id == request.batch_id)
                .with_for_update(skip_locked=True, key_share=True)
            )
            if (batch is None or batch.requested_action
                    or batch.status not in ("QUEUED", "RUNNING", "RETRY_WAIT", "PARTIAL")):
                return
            # A planner or control holder can win after command commit. Skip its
            # reservation; the command's durable planning signal remains available.
            scope = s.scalar(select(RequestScope).where(RequestScope.id == scope_id)
                             .with_for_update(skip_locked=True))
            security = s.get(Security, scope.security_id) if scope else None
            if security and security.status == "VERIFIED":
                _plan_compute(s, scope, batch, security, cache_only=True)


MARKET_KINDS = {"market_identity", "market_history"}


def ticker_progress(s, batch, done_ids):
    """Each ticker's step, in the order the tickers were entered."""
    output = []
    for scope in s.scalars(select(RequestScope).where(RequestScope.batch_id == batch.id)):
        if scope.security_id in done_ids:
            output.append({"symbol": scope.symbol, "step": "done", "reason": None})
            continue
        active = [job for job in linked_jobs(s, scope.id) if job.status in ACTIVE]
        if any(job.kind == "research_compute" for job in active):
            step = "compute"
        elif any(job.kind in MARKET_KINDS for job in active):
            step = "download"
        elif scope.status in ("FAILED", "PARTIAL", "CANCELLED") or batch.status in ("FAILED", "CANCELLED"):
            step = "failed"
        elif scope.status == "READY":
            step = "compute"
        else:
            step = "queued"
        output.append({"symbol": scope.symbol, "step": step,
                       "reason": scope.wait_reason if step in ("failed", "queued") else None})
    order = batch.params.get("tickers", [])
    return sorted(output, key=lambda item: order.index(item["symbol"]) if item["symbol"] in order else len(order))


def unpaired(years, own):
    """The years as compared with the benchmark; for a security that is that market itself
    (``benchmarks.tracks``) without the excess, so none counts as beating or trailing it."""
    return [{**year, "excess": None} for year in years] if own else years


def _period(period, own):
    """A saved period with the statistics of its years (``research.period_stats``)."""
    from iirp.analysis.research import period_stats
    years = unpaired(period["years"], own)
    return {**period, "years": years, "stats": period_stats(years, period["stats"]["target_n"])}


def shown_data(request, security, result):
    """(data, own): a saved result as pages and summaries read it, and whether its security is
    the benchmark's market itself (``benchmarks.tracks``), whose years then carry no excess."""
    from iirp.analysis.benchmarks import tracks
    own = tracks(security.symbol, request.params.get("benchmark"))
    data = result.data
    if "periods" in data:
        data = {**data, "periods": [_period(p, own) for p in data["periods"]]}
    return data, own


def analysis_view(s, request):
    from iirp.analysis.freshness import freshness
    from iirp.analysis.provisional import idle

    # Results live as long as the price caches they used; show the
    # newest unexpired result of each security.
    results = s.execute(
        select(AnalysisResult.id, AnalysisResult.security_id, AnalysisResult.created_at)
        .where(AnalysisResult.analysis_id == request.id,
               AnalysisResult.expires_at.is_(None) | (AnalysisResult.expires_at > now()))
        .order_by(AnalysisResult.created_at.desc(), AnalysisResult.id.desc())
    ).all()
    chosen = {}
    for row in results:
        if row.security_id in chosen:
            continue
        security = s.get(Security, row.security_id)
        result = s.get(AnalysisResult, row.id)
        data, own = shown_data(request, security, result)
        chosen[row.security_id] = {
            "symbol": security.symbol,
            "security_id": security.id,
            "result_id": result.id,
            "created_at": result.created_at,
            "data_published_at": result.inputs.get("price_fetched_at"),
            "expires_at": result.expires_at,
            "tracks_benchmark": own,
            "data": data,
        }
    batch = s.get(Batch, request.batch_id)
    if batch is None:
        # Row-level security hides the owner's batches from a guest, and so their analyses.
        raise NotFoundError("analysis.not_found")
    order = request.params.get("tickers", [])
    fresh = freshness(s, request, list(chosen.values()))
    from iirp.analysis.distributions import comparison
    keys = {p["key"] for item in chosen.values() for p in item["data"].get("periods", [])}
    comparisons = {key: comparison((item["symbol"], p["stats"]["median"])
                                   for item in chosen.values() for p in item["data"].get("periods", [])
                                   if p["key"] == key) for key in keys}
    return {"comparisons": comparisons,
        "id": request.id,
        "batch_id": batch.id,
        "status": batch.status,
        "params": request.params,
        "results": sorted(chosen.values(), key=lambda r: order.index(r["symbol"])
                          if r["symbol"] in order else len(order)),
        "progress": ticker_progress(s, batch, set(chosen)),
        "batch": batch_view(s, batch),
        "freshness": fresh,
        # A superseded research is fetched again (with today's saved bar): nothing to add.
        "today": idle(now(), [] if fresh["superseded"] else
                      [item["data"]["metadata"]["cutoff_date"] for item in chosen.values()]),
    }


def today_view(analysis_id):
    """The research with today's session as a provisional bar (``iirp.analysis.provisional``).

    Asks for due quote snapshots; nothing is saved. ``today.status`` is ``included``
    (a current-year period ends today), ``waiting`` (a snapshot is being fetched),
    ``unavailable`` (``reason`` says why) or ``none`` (nothing to add: closed today,
    before the open, or today's daily bar is already in the result).
    """
    from iirp.analysis import provisional
    from iirp.analysis.benchmarks import benchmark_data
    from iirp.analysis.dependencies import research_ranges
    from iirp.analysis.research import compute_research
    from iirp.market.cache import price_bars
    with session() as s, s.begin():
        request = s.get(AnalysisRequest, analysis_id)
        if not request:
            raise NotFoundError("analysis.not_found")
        view = analysis_view(s, request)
        stamp = now()
        day = stamp.astimezone(ET).date()
        today = view["today"]
        if today["status"] != "excluded" or _running(view):
            return view
        today["status"] = "none"
        inputs = {row.id: row.inputs for row in s.scalars(select(AnalysisResult).where(
            AnalysisResult.id.in_([item["result_id"] for item in view["results"]])))}

        # The saved bars of each result's stock and references. A quote is asked only for a
        # code whose saved bars lack today's: one saved on demand after the close is today's value.
        loaded, needed = {}, set()
        for item in view["results"]:
            dataset = inputs[item["result_id"]].get("dataset_id")
            if item["data"]["metadata"]["cutoff_date"] >= str(day) or not dataset:
                continue  # Today's daily bar is already in the result (or its prices are not known).
            params = {**item["data"]["metadata"]["params"], "cutoff_date": str(day)}
            ranges = research_ranges(params, params.get("calendar", "XNYS"))
            saved = price_bars(s, item["security_id"], dataset, ranges=ranges)[0]
            own = inputs[item["result_id"]]
            paired = {name: benchmark_data(s, own[name], ranges=ranges) if own.get(name) else None
                      for name in ("benchmark", "sector")}
            loaded[item["result_id"]] = params, saved, paired
            series = [(item["symbol"], saved),
                      *((ref["symbol"], ref["bars"]) for ref in paired.values() if _available(ref))]
            needed |= {symbol for symbol, bars in series if not provisional.holds(bars, day)}
        symbols = sorted(needed)
        waiting = provisional.request(s, symbols, stamp)
        on_way = provisional.fetching(s, waiting)
        snapshots = {symbol: provisional.snapshot(s, symbol, stamp) for symbol in symbols}
        reasons = []
        for item in view["results"]:
            if item["result_id"] not in loaded:
                continue
            params, saved, paired = loaded[item["result_id"]]
            candle, reason = snapshots.get(item["symbol"], (None, None))
            bars = provisional.through(saved, candle, day)
            if bars is None:
                reasons.append(reason or "gap")
                continue
            compared = [ref for ref in paired.values() if _available(ref)]
            for ref in compared:
                # A reference without today's bar leaves this year's comparison empty.
                quoted = snapshots.get(ref["symbol"], (None,))[0]
                ref["bars"] = provisional.through(ref["bars"], quoted, day) or ref["bars"]
            # The quotes used: the stock's and its references', none for a saved bar of today.
            used = [symbol for symbol in [item["symbol"], *(ref["symbol"] for ref in compared)]
                    if symbol in snapshots]
            key = (item["result_id"], *((symbol, (snapshots[symbol][0] or {}).get("fetched"))
                                        for symbol in used))
            data = provisional.remembered(key, lambda: compute_research(
                params, bars, today=day, benchmark=paired["benchmark"], sector=paired["sector"], provisional=True))
            if not any(year["end_date"] == str(day) for period in data["periods"] for year in period["years"]):
                continue  # No period of the current year runs through today.
            # Only the years change: the statistics of the complete past years, the references
            # and the sources stay as published.
            periods = [{**new, "years": unpaired(new["years"], item["tracks_benchmark"]),
                        "stats": old["stats"]}
                       for new, old in zip(data["periods"], item["data"]["periods"], strict=True)]
            item["data"] = {**item["data"], "periods": periods, "annual_extrema": data.get("annual_extrema"),
                            "metadata": {**item["data"]["metadata"], "cutoff_date": str(day)}}
            # The oldest quote used, the references' included; a reference's quote on its way
            # leaves this year's comparison with it empty only for now.
            provisional.include(today, stamp, [snapshots[symbol][0] for symbol in used],
                                provisional.awaited(snapshots, [ref["symbol"] for ref in compared],
                                                    on_way))
        provisional.finish(s, today, waiting, reasons, stamp)
        return view


def _available(reference):
    return bool(reference) and reference.get("status") == "available"


def _running(view):
    return view["status"] in ACTIVE or any(item["step"] not in ("done", "failed") for item in view["progress"])


def _own_batches():
    """The reader's own analyses: a guest's are those their requests made, the owner's all but
    guests'."""
    from iirp.access import guest
    from iirp.guest.requests import own_batch
    return (own_batch(Batch.id),) if guest() else (Batch.trigger != "guest",)


def recent_analyses(kind="monthly", ticker=""):
    if kind not in {"monthly", "interval"}:
        raise UserError("analysis.kind_invalid")
    with session() as s:
        query = (
            select(AnalysisRequest, Batch.status)
            .join(Batch, Batch.id == AnalysisRequest.batch_id)
            .where(AnalysisRequest.params["kind"].astext == kind, *_own_batches())
        )
        if ticker:
            query = query.where(
                AnalysisRequest.params["tickers"].contains([ticker.strip().upper()])
            )
        return {
            "data": {},
            "items": [
                {
                    "id": request.id,
                    "params": request.params,
                    "created_at": request.created_at.isoformat(),
                    "status": status,
                }
                for request, status in s.execute(
                    query.order_by(
                        AnalysisRequest.created_at.desc(), AnalysisRequest.id.desc()
                    ).limit(24)
                )
            ],
        }


def get_analysis(analysis_id):
    with session() as s:
        request = s.get(AnalysisRequest, analysis_id)
        if not request:
            raise NotFoundError("analysis.not_found")
        return analysis_view(s, request)


STATS_COLUMNS = ("target_n", "n", "median", "mean", "q25", "q75", "best", "best_year", "worst",
                 "worst_year", "up", "flat", "up_low", "up_high", "coin_flip", "paired_n", "beat",
                 "median_excess", "mean_excess", "benchmark_median", "sector_paired_n", "sector_beat",
                 "sector_beat_ratio", "sector_median", "sector_median_excess", "sector_mean_excess")
DETAIL_COLUMNS = ("year", "current", "status", "period_start", "period_end", "start_date", "end_date",
                  "sessions", "expected_sessions", "open", "high", "low", "close", "change",
                  "high_change", "low_change",
                  "benchmark_open", "benchmark_close", "benchmark_change", "excess", "sector_open",
                  "sector_close", "sector_change", "sector_excess", "missing_dates")


def export_analysis(analysis_id, table="detail"):
    """The shown results as CSV: per-period statistics, or every year's candle.

    Prices are deleted after 24 hours; an export is how a result is kept.
    Ratios are decimals (0.0123 = +1.23%).
    """
    if table not in {"stats", "detail"}:
        raise UserError("analysis.export_format_invalid")
    with session() as s:
        request = s.get(AnalysisRequest, analysis_id)
        if not request:
            raise NotFoundError("analysis.not_found")
        view = analysis_view(s, request)
    if not view["results"]:
        raise UserError("analysis.result_missing")
    benchmark = request.params.get("benchmark") or ""
    stream = io.StringIO()
    writer = csv.writer(stream)
    columns = STATS_COLUMNS if table == "stats" else DETAIL_COLUMNS
    writer.writerow(["ticker", "kind", "period", "start_mmdd", "end_mmdd", "benchmark",
                     "sector_etf", "sector_source", "sector_mode", "sector_fallback", "sector_reason", *columns])
    for item in view["results"]:
        data = item["data"]
        for period in data["periods"]:
            head = [item["symbol"], data["kind"], period["key"], period["start_mmdd"],
                    period["end_mmdd"], benchmark]
            sector = data.get("metadata", {}).get("sector") or {}
            head += [sector.get(key) for key in ("symbol", "source", "mode", "fallback", "reason")]
            rows = [period["stats"]] if table == "stats" else period["years"]
            for row in rows:
                writer.writerow([*head, *(" ".join(row[c]) if c == "missing_dates" else row.get(c)
                                          for c in columns)])
    return "﻿" + stream.getvalue()


def refresh_analysis(analysis_id, force=False):
    from iirp.analysis.freshness import refresh_analysis as refresh
    return refresh(analysis_id, force=force)
