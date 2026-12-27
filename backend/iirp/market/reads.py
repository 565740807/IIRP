"""Local market reads: price coverage, range previews, saved quotes and one symbol's detail."""

from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select

from iirp.access import for_guest
from iirp.analysis.calendar import as_et, last_completed_session, session_bounds
from iirp.config import refresh
from iirp.db import session
from iirp.jobs.batches import ET, resolve_defaults
from iirp.market.cache import coverage_for, current_cache, price_bars
from iirp.market.instruments import BY_SYMBOL
from iirp.messages import NotFoundError, UserError, msg
from iirp.models import (
    ACTIVE,
    Batch,
    Issuer,
    Job,
    LongPriceSeries,
    MarketQuote,
    RequestScope,
    Security,
    now,
)


def _overdue_seconds(quote, fetched):
    """A quote is late after a multiple of the interval it was scheduled with
    (1 minute in session, 5 minutes in extended hours), never sooner than the floor."""
    cadence = refresh()["quotes"]
    floor = cadence["overdue_seconds"]
    due = quote.get("next_refresh_at")
    if not due:
        return floor
    interval = (datetime.fromisoformat(due) - fetched).total_seconds()
    return max(floor, cadence["overdue_factor"] * interval) if interval > 0 else floor


def _quote_freshness(quote, failure, current):
    """(freshness, reason message) of a saved quote at ``current``: a quote of a session before the
    exchange's (XNYS) last closed one is delayed until it is fetched again."""
    session = quote.get("session") or {}
    start, end = (datetime.fromisoformat(session[key]) if session.get(key) else None for key in ("start", "end"))
    fetched = datetime.fromisoformat(quote["fetched_at"])
    if failure is not None and failure.updated_at > fetched:
        return "delayed", failure.error or msg("home.quote.refresh_failed")
    if start and end and start <= current < end:
        if quote.get("status") == "STALE":
            return "delayed", msg("quote.delay.stale")
        overdue = _overdue_seconds(quote, fetched)
        if (current - fetched).total_seconds() > overdue:
            return "delayed", msg("home.quote.overdue", minutes=round(overdue / 60))
        return "live", None
    # A quote of a session older than the last one the exchange closed: later closes are missing.
    if end and as_et(end).date() < last_completed_session(current):
        return "delayed", msg("home.quote.old_session", day=as_et(end).date().isoformat())
    if end and current >= end and fetched < end:
        return "delayed", msg("home.quote.close_pending")
    if start and end:
        return "closed", None
    return ("delayed", msg("quote.delay.daily")) if quote.get("status") == "DAILY" else ("live", None)


def _display_fields(symbol, quote):
    """How the strip shows this instrument: its kind, unit and, for a yield, the change in basis points."""
    from iirp.market.instruments import BY_SYMBOL

    instrument = BY_SYMBOL.get(symbol)
    kind = instrument.kind if instrument else "index"
    fields = {"kind": kind}
    if instrument:
        fields["unit"] = msg(instrument.unit)
        fields["short_name"] = msg(instrument.short or instrument.name)
    if kind == "yield" and quote.get("change") is not None:
        # Yahoo quotes the 10-year yield in percent: 0.031 points is 3.1 basis points.
        fields["change_bp"] = round(float(quote["change"]) * 100, 4)
    return fields


def _trend(records, count):
    """The last ``count`` of the daily closes saved with a quote (``recent_trend``)."""
    from iirp.analysis.sectors import recent_trend

    closes = {date.fromisoformat(row["date"]): Decimal(str(row["close"])) for row in records or []}
    return recent_trend(closes, date.max, count)


def quote_views(s, names, current, trend=0):
    """Saved quotes with their freshness at ``current``, in the order of ``names``; ``trend``:
    also the last so many closes, which every quote is saved with."""
    quotes = {q.symbol: q for q in s.scalars(select(MarketQuote).where(MarketQuote.symbol.in_(list(names))))}
    # The newest ordinary quote job per symbol: a failure after the last fetch explains a delay.
    latest = {}
    for job in s.scalars(
        select(Job).where(Job.kind == "market_quote", Job.created_at > current - timedelta(days=1))
        .order_by(Job.created_at.desc()).limit(50)
    ):
        if not job.target.get("history"):
            latest.setdefault(job.target.get("symbol"), job)
    market = []
    for symbol, name in names.items():
        row, job = quotes.get(symbol), latest.get(symbol)
        failure = job if job is not None and job.status in ("FAILED", "RETRY_WAIT") else None
        if row is None:
            market.append({"symbol": symbol, "name": name, "status": "NOT_FETCHED", "freshness": "missing",
                           "reason": failure.error if failure else msg("home.quote_not_fetched"),
                           **_display_fields(symbol, {})})
            continue
        quote = {key: value for key, value in row.data.items() if key not in ("history", "records")}
        quote.update(name=name, fetched_at=row.fetched_at.isoformat(), **_display_fields(symbol, quote))
        quote["freshness"], quote["reason"] = _quote_freshness(quote, failure, current)
        if trend:
            quote["trend"] = _trend(row.data.get("records"), trend)
        market.append(quote)
    return market


def get_coverage(ticker="", security_id="", start_date="", end_date=""):
    with session() as s:
        from iirp.analysis.history_range import price_range
        if bool(start_date) != bool(end_date):
            raise UserError("common.dates_together")
        target = price_range(resolve_defaults(s, {"start_date": start_date, "end_date": end_date}), now())
        query = select(Security)
        if ticker:
            query = query.where(Security.symbol == ticker.upper())
        if security_id:
            query = query.where(Security.id == security_id)
        items = []
        for sec in s.scalars(query.order_by(Security.symbol).limit(100)):
            start = date.fromisoformat(target["target_start_date"])
            end = min(date.fromisoformat(target["target_end_date"]), date.fromisoformat(target["completed_through"]))
            items.append(
                {
                    "id": sec.id,
                    "security_id": sec.id,
                    "symbol": sec.symbol,
                    "name": sec.name,
                    "coverage": coverage_for(s, sec, start, end),
                    "price_range": target,
                }
            )
        return {"items": items, "data": {}}


def preview_price_range(historical_years=None, start_date=None, end_date=None, analysis=None):
    """Local planning only: no job, subscription, identity, or result mutation."""
    from iirp.analysis.calendar import last_completed_session
    from iirp.analysis.history_range import price_range
    from iirp.analysis.research import _interval_rules, plan_scope
    with session() as s:
        params = resolve_defaults(s, {"historical_years": historical_years,
                                      "start_date": start_date, "end_date": end_date})
        stamp = now()
        bounds = None
        if analysis:
            effective = {k: v for k, v in analysis.items() if v is not None}
            if effective["kind"] == "monthly":
                effective.setdefault("current_year", stamp.astimezone(ET).year)
            else:
                effective["current_year"] = _interval_rules(effective, stamp.astimezone(ET).date())[3]
            params["historical_years"] = effective["historical_years"]
            params["analysis_params"] = effective
            bounds = plan_scope(effective, today=last_completed_session(as_of=stamp))
        return price_range(params, stamp, collection=bounds)


def _history_batch(s, symbol):
    """The newest six-month request for this symbol's detail page."""
    return s.scalar(select(Batch).where(Batch.kind == "market_quotes", Batch.params["history"].astext == "true",
                                        Batch.params["tickers"].contains([symbol]))
                    .order_by(Batch.created_at.desc()).limit(1))


def _bars(records):
    return [{key: row.get(key) for key in ("date", "open", "high", "low", "close")} for row in records]


def kept_codes(s, symbols):
    """The codes among ``symbols`` the detail page shows besides the strip instruments: those on
    the reader's watchlist or in an active long-term daily price series (QQQ, a sector ETF, an
    index member), in their compared form (BRK.B is BRK-B).

    A guest's are on their own list (``iirp.watchlist.scope``) or in a series kept without the
    owner's watchlist (``long_prices.owner_only``): which codes the owner watches stays unknown.
    """
    from iirp.market.long_prices import owner_only
    from iirp.watchlist import parse_ticker, scope

    keys = {key for key in map(parse_ticker, symbols) if key}
    if not keys:
        return set()
    item = scope(s).model
    watched = set(s.scalars(scope(s).rows(item.ticker).where(item.ticker.in_(keys))))
    symbol = func.upper(LongPriceSeries.symbol)
    kept = set(s.scalars(select(symbol).where(symbol.in_(keys), LongPriceSeries.active.is_(True))))
    if for_guest():
        kept -= owner_only(s, kept, listed=True)
    return watched | kept


def _kept_code(s, symbol):
    """``symbol`` in its compared form when the detail page shows it (``kept_codes``), else None."""
    return next(iter(kept_codes(s, [symbol])), None)


def _stock_quote(today, previous, row, current):
    """The page's quote of a stock or fund: the price and today's change as its company page
    header and the watchlist show them (``stocks_today``)."""
    change = today["today"]
    intraday = change["mode"] == "intraday"
    price = float(today["price"]) if today["price"] is not None else None
    if price is None:
        freshness = "missing"
    elif intraday:
        freshness = "delayed" if change["delayed"] else "live"
    else:
        freshness = "closed"
    bounds = session_bounds(date.fromisoformat(change["end_date"]))
    reason = (today["reason"] or msg("market.quote_not_fetched") if freshness == "missing"
              else msg("quote.delay.stale") if freshness == "delayed" else None)
    return {
        "symbol": today["symbol"], "name": "", "kind": "stock",
        "value": price,
        "change": price - float(previous) if price is not None and previous is not None else None,
        "change_percent": None if change["value"] is None
        else float(Decimal(change["value"]) * 100),
        "previous_close": str(previous) if previous is not None else None,
        "baseline_date": change["start_date"], "as_of": change["end_date"],
        "source_time": change["as_of"] if intraday else today["quoted_at"],
        "fetched_at": today["fetched_at"],
        "next_refresh_at": row.data.get("next_refresh_at") if row else None,
        "market_open": bounds[0] <= current < bounds[1],
        "session": {"start": bounds[0].isoformat(), "end": bounds[1].isoformat()},
        "status": today["quote_status"], "freshness": freshness, "reason": reason,
    }


def _stock_history(s, symbol, current, has_bars):
    """The page's fetch state of a stock or fund, from its newest "update now" request."""
    from iirp.market.refresh import stock_state

    if has_bars:
        return "fresh", None
    state = stock_state(s, symbol)
    if state["status"] in ("queued", "running"):
        return "fetching", None
    asked = state["requested_at"]
    day = current.astimezone(ET).date()
    if asked and datetime.fromisoformat(asked).astimezone(ET).date() == day:
        # Asked today and finished without bars: say why rather than ask again.
        return "failed", state["reason"] or msg("market.no_data")
    return "missing", None


def stock_detail(symbol):
    """A watched or long-term kept code without a strip instrument: its saved stock quote and
    the last six months of the daily bars its charts read (``display_cache``: the long-term
    series, else the 24-hour cache). Nothing is fetched here; ``request_history`` asks
    through the stock's "update now" request."""
    from iirp.analysis.calendar import last_completed_session
    from iirp.analysis.sectors import stock_today
    from iirp.market.cache import display_cache
    from iirp.market.long_prices import local_series
    from iirp.market.quote_publication import HISTORY_DAYS
    from iirp.market.splits import start_close
    from iirp.market.today import counted, stock_candle
    from iirp.watchlist import _names

    current = now()
    start = (current.astimezone(ET).date() - timedelta(days=HISTORY_DAYS)).isoformat()
    with session() as s:
        code = _kept_code(s, symbol)
        if code is None:
            raise NotFoundError("market.symbol_unknown", symbol=symbol)
        security = s.scalar(select(Security).where(Security.symbol == code)
                            .order_by(Security.id).limit(1))
        cache = display_cache(s, security.id) if security else None
        window = [(date.fromisoformat(start), date.max)]
        rows = price_bars(s, security.id, cache.id, ranges=window)[0] if cache else []
        completed = last_completed_session(as_of=current).isoformat()
        bars = _bars([bar for bar in rows if bar.get("status") == "VALID"
                      and start <= bar["date"] <= completed])
        # A newer 24-hour cache may stand before the long-term series; what is studied over years
        # still has the series to read.
        chart = {"source": None, "fetched_at": None, "expires_at": None,
                 "long_series": bool(security) and local_series(s, security.id) is not None}
        if bars:
            long = isinstance(cache, LongPriceSeries)
            chart.update(source="long" if long else "cache",
                         fetched_at=cache.fetched_at.isoformat(),
                         expires_at=None if long else cache.expires_at.isoformat())
        from iirp.market.stock_quotes import shown_quote
        row = shown_quote(s, code)
        today = stock_today(s, code, current)
        closes = {bar["date"]: bar["close"] for bar in bars}
        change = today["today"]
        previous = closes.get(change["start_date"])
        if change["value"] is not None and row is not None and (
                previous is None or change["end_date"] not in closes):
            # The change came from the quote: it starts where ``today_change`` started it.
            previous = start_close(previous, row.data.get("previous_close"), today["price"])
        quote = _stock_quote(today, previous, row, current)
        name, issuer_id, _ = _names(s, [code])[code]
        quote["name"] = name or (security.name if security else None) or code
        status, reason = _stock_history(s, code, current, bool(bars))
        last = date.fromisoformat(bars[-1]["date"]) if bars else None
        return {
            "symbol": code,
            "quote": quote,
            "instrument": None,
            "delay": None,
            "source": "Yahoo Finance / yfinance" if row else None,
            "bars": bars,
            "chart": {**chart, "start": bars[0]["date"] if bars else None,
                      "end": bars[-1]["date"] if bars else None, "days": HISTORY_DAYS},
            "history": {"status": status, "reason": reason},
            "today": counted(stock_candle(row, last, current), bars[-1]["close"] if bars else None),
            # An index list can name a company that is not saved yet: it has no page to show.
            "issuer_id": issuer_id if issuer_id and s.get(Issuer, issuer_id) else None,
        }


def market_detail(symbol):
    """One home-strip symbol: its saved quote and the last six months of daily bars.

    The bars come from the local long-term daily prices when a symbol on the stock
    calendar is kept there (the S&P 500 and Nasdaq-100 indexes among them), else from the
    24-hour six-month fetch kept with the quote, else from a cached price
    range, else from the quote's last 40 days. ``chart.source`` names which
    (``long``, ``history``, ``cache``, ``quote``). Nothing is fetched here;
    ``history.status`` tells the page whether to ask for them.
    """
    from iirp.market.long_prices import guest_hidden, local_series
    from iirp.market.quote_publication import HISTORY_DAYS, fresh_history
    from iirp.market.yahoo import MARKETS

    if symbol not in MARKETS:
        return stock_detail(symbol)
    current = now()
    start = (current.astimezone(ET).date() - timedelta(days=HISTORY_DAYS)).isoformat()
    with session() as s:
        quote = quote_views(s, {symbol: MARKETS[symbol]}, current)[0]
        row = s.get(MarketQuote, symbol)
        saved = row.data if row else {}
        history = fresh_history(saved, current)
        chart = {"source": None, "fetched_at": None, "expires_at": None}
        security = s.scalar(select(Security).where(Security.symbol == symbol).order_by(Security.id).limit(1))
        chart["long_series"] = bool(security) and local_series(s, security.id) is not None
        # Only an instrument on the stock calendar reads long-term bars: they hold NYSE sessions
        # only and are saved after the daily time, while futures, currencies and coins trade on
        # other days and their own history fetch is newer.
        stock = getattr(BY_SYMBOL.get(symbol), "stock_calendar", False)
        window = [(date.fromisoformat(start), date.max)]
        kept = stock and security and s.scalar(select(LongPriceSeries).where(
            LongPriceSeries.security_id == security.id, LongPriceSeries.active.is_(True)))
        if kept and guest_hidden(s, [kept]):
            kept = None
        long_bars = price_bars(s, security.id, kept.id, ranges=window)[0] \
            if kept and kept.start_date and kept.fetched_at and kept.start_date.isoformat() <= start else []
        long_bars = [bar for bar in long_bars if bar.get("status") == "VALID"]
        if long_bars:
            # Kept for good and updated after each session: no expiry.
            bars = _bars(long_bars)
            chart.update(source="long", fetched_at=kept.fetched_at.isoformat(), expires_at=None)
        elif history:
            bars = _bars(history["records"])
            chart.update(source="history", fetched_at=history["fetched_at"], expires_at=history["expires_at"])
        else:
            cache = current_cache(s, security.id) if security else None
            cache = None if isinstance(cache, LongPriceSeries) and not stock else cache
            cached = price_bars(s, security.id, cache.id, ranges=window)[0] if cache else []
            cached = [bar for bar in cached if bar.get("status") == "VALID"]
            if cache and cached and cached[0]["date"] <= (date.fromisoformat(start) + timedelta(days=7)).isoformat():
                bars = _bars(cached)
                chart.update(source="cache", fetched_at=cache.fetched_at.isoformat(),
                             expires_at=cache.expires_at.isoformat())
            else:
                bars = _bars(saved.get("records", []))
                chart.update(source="quote" if bars else None,
                             fetched_at=row.fetched_at.isoformat() if row and bars else None)
        bars = [bar for bar in bars if bar["date"] >= start]
        today = None
        if stock:
            # A session not yet completed is the provisional candle (iirp.market.today), not a daily bar.
            from iirp.analysis.calendar import last_completed_session
            from iirp.market.today import strip_candle
            completed = last_completed_session(as_of=current).isoformat()
            bars = [bar for bar in bars if bar["date"] <= completed]
            today = strip_candle(saved, row.fetched_at if row else None,
                                 date.fromisoformat(bars[-1]["date"]) if bars else None, current)
        batch = _history_batch(s, symbol)
        if history or chart["source"] in ("long", "cache"):
            status, reason = "fresh", None
        elif batch is not None and batch.status in ACTIVE:
            status, reason = "fetching", None
        elif batch is not None and batch.created_at.astimezone(ET).date() == current.astimezone(ET).date() \
                and batch.status in ("FAILED", "PARTIAL"):
            reason = s.scalar(select(RequestScope.wait_reason).where(RequestScope.batch_id == batch.id).limit(1))
            status, reason = "failed", reason or msg("market.no_data")
        else:
            status, reason = "missing", None
        return {
            "symbol": symbol,
            "quote": quote,
            "instrument": saved.get("instrument"),
            "delay": saved.get("delay"),
            "source": saved.get("source", "Yahoo Finance / yfinance") if row else None,
            "bars": bars,
            "chart": {**chart, "start": bars[0]["date"] if bars else None, "end": bars[-1]["date"] if bars else None,
                      "days": HISTORY_DAYS},
            "history": {"status": status, "reason": reason},
            "today": today,
        }


def request_history(symbol, force=False):
    """Ask once for six months of daily bars (24 hours); repeated asks add nothing."""
    import uuid

    from iirp.jobs.batches import _create
    from iirp.market.quote_publication import HISTORY_DAYS
    from iirp.market.yahoo import MARKETS, digest

    if symbol not in MARKETS:
        from iirp.market.refresh import request_stock

        with session() as s, s.begin():
            code = _kept_code(s, symbol)
            if code is None:
                raise NotFoundError("market.symbol_unknown", symbol=symbol)
            # The stock's own update: its long-term series when kept, else the 24-hour cache,
            # under that request's cooldown and the shared Yahoo lane.
            request_stock(s, code)
        return stock_detail(code)
    today = now().astimezone(ET).date()
    with session() as s, s.begin():
        params = {"kind": "market_quotes", "tickers": [symbol], "history": True,
                  "start_date": (today - timedelta(days=HISTORY_DAYS)).isoformat(), "end_date": today.isoformat()}
        params["request_id"] = "market-history-" + (uuid.uuid4().hex if force else digest([params, today.isoformat()])[:40])
        batch, reused = _create(s, params)
        if not reused:
            batch.title = msg("batch.title.market_history_detail", name=MARKETS[symbol])
    return market_detail(symbol)
