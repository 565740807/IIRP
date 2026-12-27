"""One durable, coalesced Yahoo quote request for the stocks visible on screen."""

import re
import time
from datetime import datetime, timedelta, timezone
from datetime import time as wall_time
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from iirp.access import for_guest, guest
from iirp.analysis.calendar import ET, last_completed_session, session_bounds, sessions
from iirp.clock import elapsed
from iirp.config import refresh
from iirp.market.quotes import _next_extended_start, _timestamp
from iirp.market.yahoo import digest, number
from iirp.messages import UserError, msg
from iirp.models import ACTIVE, Job, MarketQuote, Subscription, now

KIND = "market_stock_quotes"
_crumb = None
# The quote fields read (``stock_quote``), asked for by name as Yahoo's own pages ask for them;
# with ``overnightPrice`` the quote also carries the latest overnight trade.
FIELDS = ("symbol", "regularMarketPrice", "regularMarketTime", "regularMarketPreviousClose",
          "preMarketPrice", "preMarketTime", "postMarketPrice", "postMarketTime", "marketState",
          "currency", "exchangeTimezoneName",
          # The regular session's open, high and low so far: the chart's provisional candle.
          "regularMarketOpen", "regularMarketDayHigh", "regularMarketDayLow",
          # The next (or latest) earnings time and, while it is only expected, its range.
          "earningsTimestamp", "earningsTimestampStart", "earningsTimestampEnd",
          "isEarningsDateEstimate",
          # The best bid and ask; 0 when the market has none (overnight, some ETFs).
          "bid", "ask",
          # The latest overnight trade (``overnight_trade``).
          "overnightMarketPrice", "overnightMarketTime", "overnightMarketSource")


def symbols_for(values, *, limit=200):
    """Canonical Yahoo equity symbols; input cannot change the provider URL."""
    symbols = sorted({str(value).strip().upper().replace(".", "-") for value in values})
    if (limit is not None and len(symbols) > limit) or any(not re.fullmatch(r"[A-Z0-9][A-Z0-9^=-]{0,31}", v) for v in symbols):
        raise UserError("market.stock_symbols_invalid")
    return symbols


def stock_session(stamp):
    """Calendar-aware stock quote cadence, including exchange early closes."""
    local = stamp.astimezone(ET)
    day = local.date()
    if sessions(day, day):
        opening, closing = session_bounds(day)
        if opening <= local < closing:
            seconds = refresh()["quotes"]["session_seconds"]
            return "regular", elapsed(stamp, timedelta(seconds=seconds))
        pre = opening.replace(hour=4, minute=0)
        post = closing.replace(hour=20, minute=0)
        if pre <= local < opening or closing <= local < post:
            boundary = opening if local < opening else post
            due = elapsed(stamp, timedelta(seconds=refresh()["quotes"]["extended_seconds"]))
            return "pre" if local < opening else "post", min(due, boundary)
    return "closed", _next_extended_start(stamp).astimezone(timezone.utc)


# The overnight hours before a session, Eastern: ATSs trade from 20:00; the exchanges (NYSE Arca,
# Nasdaq) from 21:00 since 2026-12-06, pausing 20:00-21:00 Monday to Thursday.
OVERNIGHT_START, OVERNIGHT_END = wall_time(20), wall_time(4)


def overnight_window(at):
    """(start, end, session day) of the overnight hours ``at`` falls in, else None.

    The overnight hours run from 20:00 Eastern on the calendar day before a session to 04:00 on
    the session's day, and their trades count toward that session: Sunday evening before Monday,
    a holiday's evening before the next day, never the evening before a day without a session
    (Friday, the eve of a holiday). Bounds follow the exchange calendar in Eastern time.
    """
    local = at.astimezone(ET)
    day = local.date()
    if local.time() >= OVERNIGHT_START:
        day += timedelta(days=1)
    elif local.time() >= OVERNIGHT_END:
        return None
    if not sessions(day, day):
        return None
    return (datetime.combine(day - timedelta(days=1), OVERNIGHT_START, tzinfo=ET),
            datetime.combine(day, OVERNIGHT_END, tzinfo=ET), day)


def market_phase(at):
    """The US stock market's period for display: ``stock_session``'s, with ``overnight`` for
    the overnight hours (``overnight_window``) instead of ``closed``. Quote cadence, fills and
    every calculation keep ``stock_session``."""
    period = stock_session(at)[0]
    return "overnight" if period == "closed" and overnight_window(at) else period


def night_of(at):
    """The session whose overnight trades show at ``at``: during its overnight hours
    (``overnight_window``) and from 04:00 until its open, when the pre-market price shows first
    and the overnight one stays beside it; None at other times."""
    window = overnight_window(at)
    if window:
        return window[2]
    day = at.astimezone(ET).date()
    return day if sessions(day, day) and at < session_bounds(day)[0] else None


def completed_close(data, stamp, *, closing=None):
    """A saved regular-session quote from the latest close needs no closed refresh."""
    quoted = _timestamp(data.get("regular_time"))
    if quoted is None or number(data.get("regular_value")) is None:
        return False
    if closing is None:
        _, closing = session_bounds(last_completed_session(stamp))
    # Yahoo timestamps the final regular trade a few seconds before the bell.
    return (elapsed(closing, -timedelta(minutes=1)) <= quoted
            <= elapsed(closing, timedelta(minutes=5)))


def request_stock_quotes(s, symbols, *, manual=False, every=None, overnight=False, since=None):
    """Return durable job IDs; share fresh cache and active symbol coverage across tabs.

    The caller owns the transaction. Network never runs here. Explicit paused or
    cancelled task intent is never undone by another page opening. A page asking on its
    own makes an automatic job that a page waits for (``page``), kept like other automatic
    work; a person asking (``manual``, a retry button) makes a manual one, kept with its
    subscription. ``every``: seconds after which this caller asks again for a quote
    fetched while the market is not closed, sooner than the quote's own next refresh
    (pages keep that cadence; the saved next refresh does not change). ``overnight``: a page
    showing overnight trades asks during the overnight hours (``overnight_window``) once a
    quote is ``[quotes] overnight_seconds`` old, though the regular close is already saved;
    other callers (fills, the provisional candle) fetch nothing overnight. ``since``: a quote
    fetched before it is due whatever its next refresh (a guest's request). In a guest process
    (``iirp.access.guest``) a guest with an identity asks through a request for work
    (``iirp.guest.requests.ask_quotes``); an anonymous one asks for nothing.
    """
    symbols = symbols_for(symbols)
    if guest():
        from iirp.guest.requests import ask_quotes

        return ask_quotes(s, symbols)
    if not symbols:
        return []
    s.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int(digest(KIND)[:15], 16)})
    stamp = now()
    period, _ = stock_session(stamp)
    closing = session_bounds(last_completed_session(stamp))[1] if period == "closed" else None
    cached = {row.symbol: row for row in s.scalars(select(MarketQuote).where(MarketQuote.symbol.in_(symbols)))}
    night = overnight and overnight_window(stamp) is not None
    every_night = timedelta(seconds=refresh()["quotes"]["overnight_seconds"])

    def due(row):
        if since is not None and row.fetched_at < since:
            return True
        if night:
            return row.fetched_at <= stamp - every_night
        planned = _timestamp(row.data.get("next_refresh_at"))
        if every is not None and period != "closed":
            sooner = row.fetched_at + timedelta(seconds=every)
            planned = sooner if planned is None else min(planned, sooner)
        return planned is None or planned <= stamp

    needed = {symbol for symbol in symbols if symbol not in cached
              or (since is not None and cached[symbol].fetched_at < since)
              or ((night or not (period == "closed"
                                 and completed_close(cached[symbol].data, stamp, closing=closing)))
                  and due(cached[symbol]))}
    from iirp.jobs.queue import adopt

    identifiers = []
    for job in s.scalars(select(Job).where(Job.kind == KIND, Job.status.in_(ACTIVE))):
        covered = needed.intersection(job.target.get("symbols", []))
        if covered:
            identifiers.append(job.id)
            needed.difference_update(covered)
            adopt(s, job, "manual" if manual else "page", -20)
    if not needed:
        return identifiers
    target = {"symbols": sorted(needed)}
    job = Job(kind=KIND, title=msg("job.title.default", kind=KIND, symbol=",".join(target["symbols"])),
              target=target, idempotency_key=digest([KIND, target]), priority=-20,
              trigger="manual" if manual else "automatic")
    s.add(job)
    s.flush()
    s.add(Subscription(job_id=job.id, source="manual" if manual else "page"))
    return [*identifiers, job.id]


def crumb(client):
    """The token Yahoo's quote endpoints ask for beside its cookie, kept with the process's session."""
    global _crumb
    if _crumb is None:
        cookie = client.get("https://fc.yahoo.com", timeout=12)
        # This endpoint normally returns 404 while setting the authentication cookie.
        if cookie.status_code not in (200, 404):
            cookie.raise_for_status()
        auth = client.get("https://query1.finance.yahoo.com/v1/test/getcrumb", timeout=12)
        auth.raise_for_status()
        if not auth.text or auth.text.startswith(("{", "<")):
            raise UserError("market.no_quote")
        _crumb = auth.text
    return _crumb


def forget_crumb():
    global _crumb
    _crumb = None


def fetch_stock_quotes(target):
    """Fetch all symbols using one quote endpoint call, inside the Yahoo worker lane.

    Yahoo's public endpoint uses an ephemeral cookie and crumb, as does yfinance.
    They stay in memory and are never included in the saved response or diagnostics.
    Authentication does not retry failed HTTP calls; the existing worker budget and
    retry policy handle failures. The warm worker process reuses its session.
    """
    from iirp.market.http import timed_session

    symbols = symbols_for(target["symbols"])
    if not symbols:
        return {"symbols": [], "quotes": [], "fetched_at": now().isoformat()}
    timing = timed_session()
    timing.reset()
    started = time.perf_counter()
    token = crumb(timing.session)
    response = timing.session.get("https://query1.finance.yahoo.com/v7/finance/quote",
                                  params={"symbols": ",".join(symbols), "fields": ",".join(FIELDS),
                                          "overnightPrice": "true", "crumb": token}, timeout=12)
    if response.status_code in (401, 403):
        forget_crumb()
    response.raise_for_status()
    body = response.json().get("quoteResponse") or {}
    if body.get("error") is not None or not isinstance(body.get("result"), list):
        raise UserError("market.no_quote")
    return {"provider": "yahoo", "symbols": symbols,
            "quotes": [{key: row.get(key) for key in FIELDS} for row in body["result"]],
            "fetched_at": now().isoformat(),
            "timing": {**timing.snapshot(), "adapter_seconds": time.perf_counter() - started,
                       "adapter_calls": 1}}


def stock_quote(symbol, raw, fetched):
    period, due = stock_session(fetched)
    price, quoted = number(raw.get("regularMarketPrice")), _timestamp(raw.get("regularMarketTime"))
    kind = "regular"
    if period in ("pre", "post"):
        extended = "preMarket" if period == "pre" else "postMarket"
        extra_price, extra_time = number(raw.get(extended + "Price")), _timestamp(raw.get(extended + "Time"))
        if extra_price is not None and extra_time and quoted and extra_time > quoted:
            price, quoted, kind = extra_price, extra_time, period
    valid = price is not None and price > 0 and quoted is not None and quoted <= fetched + timedelta(minutes=5)
    stale = valid and period != "closed" and (fetched - quoted).total_seconds() > 20 * 60
    # The close of the session before the regular quote's session, as Yahoo reports
    # it; sector changes use it only until the daily cache holds that close.
    previous = number(raw.get("regularMarketPreviousClose"))
    return {"symbol": symbol, "value": str(price) if valid else None,
            "as_of": quoted.astimezone(ET).date().isoformat() if valid else None,
            "source_time": quoted.isoformat() if valid else None, "fetched_at": fetched.isoformat(),
            "next_refresh_at": due.isoformat(), "quote_kind": "stock_snapshot",
            "price_session": kind, "market_period": period,
            "regular_value": str(number(raw.get("regularMarketPrice"))) if number(raw.get("regularMarketPrice")) is not None else None,
            "regular_time": _timestamp(raw.get("regularMarketTime")).isoformat() if _timestamp(raw.get("regularMarketTime")) else None,
            "previous_close": str(previous) if previous is not None and previous > 0 else None,
            # Display only (iirp.market.today): never stored as a daily bar or used in a calculation.
            **{key: str(value) if (value := number(raw.get(field))) is not None and value > 0 else None
               for key, field in (("day_open", "regularMarketOpen"), ("day_high", "regularMarketDayHigh"),
                                  ("day_low", "regularMarketDayLow"))},
            # The best bid and ask at the snapshot, None when the quote has none.
            **{key: str(value) if (value := number(raw.get(key))) is not None and value > 0 else None
               for key in ("bid", "ask")},
            "status": "NOT_FETCHED" if not valid else "CLOSED" if period == "closed" else "STALE" if stale else "LIVE",
            "reason": msg("market.no_quote") if not valid else msg("quote.delay.stale") if stale else None,
            "currency": raw.get("currency") or "USD", "earnings": earnings_time(raw),
            "overnight": overnight_trade(raw, fetched)}


def overnight_trade(raw, fetched):
    """The quote's latest overnight trade: its price, time, change against the regular close
    (a ratio, as ``extended_price``), source and the session it counts toward; None without a
    price, or when its time is in no overnight hours or after the fetch. For display only: never
    a daily bar, never the provisional candle, never in a calculation or a fill."""
    price = number(raw.get("overnightMarketPrice"))
    stamp = _timestamp(raw.get("overnightMarketTime"))
    if not price or price <= 0 or stamp is None or stamp > fetched + timedelta(minutes=5):
        return None
    window = overnight_window(stamp)
    if window is None:
        return None
    regular = number(raw.get("regularMarketPrice"))
    change = (format((price / regular - 1).quantize(Decimal("0.000001")), "f")
              if regular and regular > 0 else None)
    source = raw.get("overnightMarketSource")
    return {"price": str(price), "at": stamp.isoformat(), "change": change,
            "source": source[:64] if isinstance(source, str) and source else None,
            "session_day": window[2].isoformat()}


def earnings_time(raw):
    """The quote's earnings time as instants (``at`` exact, ``start``–``end`` the expected
    range) and whether it is only expected; None when the quote names none."""
    at, start, end = (_timestamp(raw.get(key)) for key in
                      ("earningsTimestamp", "earningsTimestampStart", "earningsTimestampEnd"))
    if not (at or start):
        return None
    return {"at": at.isoformat() if at else None, "start": start.isoformat() if start else None,
            "end": end.isoformat() if end else None,
            "estimate": raw.get("isEarningsDateEstimate") is True}


def persist_stock_quotes(s, current, response):
    """Publish only inside handlers' existing fenced commit; ignore older responses."""
    fetched = _timestamp(response.get("fetched_at"))
    if fetched is None:
        raise UserError("market.no_quote")
    requested = symbols_for(current.target["symbols"])
    quotes = {row.get("symbol"): row for row in response.get("quotes", [])}
    saved = {row.symbol: row.data for row in
             s.scalars(select(MarketQuote).where(MarketQuote.symbol.in_(requested)))}
    night = night_of(fetched)
    missing = []
    for symbol in requested:
        data = stock_quote(symbol, quotes.get(symbol, {}), fetched)
        existing = saved.get(symbol) or {}
        if data["value"] is None:
            missing.append(symbol)
            if existing.get("value") is not None:
                # An incomplete batch response must retain the previous factual price.
                data = {**existing, "status": "STALE", "reason": msg("market.quote_kept"),
                        "next_refresh_at": data["next_refresh_at"]}
        elif data["overnight"] is None and night and (kept := existing.get("overnight")) and (
                kept.get("session_day") == night.isoformat()):
            # A quote without tonight's overnight trade keeps the one saved earlier tonight.
            data["overnight"] = kept
        statement = insert(MarketQuote).values(symbol=symbol, data=data, fetched_at=fetched)
        s.execute(statement.on_conflict_do_update(index_elements=[MarketQuote.symbol],
            set_={"data": data, "fetched_at": fetched}, where=MarketQuote.fetched_at <= fetched))
    return {"quoted": len(requested) - len(missing), "missing_symbols": missing}


def shown_quotes(s, symbols) -> dict:
    """Symbol → saved ``MarketQuote`` of these codes the reader sees: every one for the owner;
    for a guest (``iirp.access.for_guest``) only public codes and the guest's own
    (``iirp.guest.quotes``), the others reading as not quoted yet."""
    rows = {row.symbol: row for row in s.scalars(
        select(MarketQuote).where(MarketQuote.symbol.in_(sorted(set(symbols)))))}
    if rows and for_guest():
        from iirp.guest.quotes import visible

        shown = visible(s, {symbol: row.fetched_at for symbol, row in rows.items()})
        rows = {symbol: row for symbol, row in rows.items() if symbol in shown}
    return rows


def shown_quote(s, symbol):
    """``shown_quotes`` of one code, or None."""
    return shown_quotes(s, [symbol]).get(symbol)


def stock_quote_views(s, symbols):
    """Read-only short-cache projection, with freshness evaluated at read time."""
    symbols = symbols_for(symbols, limit=None)
    stamp = now()
    period, _ = stock_session(stamp)
    expected_closing = session_bounds(last_completed_session(stamp))[1] if period == "closed" else None
    rows = shown_quotes(s, symbols)
    result = []
    for symbol in symbols:
        row = rows.get(symbol)
        if row is None:
            result.append({"symbol": symbol, "value": None, "as_of": None, "source_time": None,
                           "fetched_at": None, "next_refresh_at": None, "status": "NOT_FETCHED",
                           "reason": msg("market.quote_not_fetched")})
            continue
        data = dict(row.data)
        closing = _timestamp(data.get("regular_time"))
        if period == "closed" and closing and number(data.get("regular_value")) is not None:
            data.update(value=data["regular_value"], source_time=closing.isoformat(),
                        as_of=closing.astimezone(ET).date().isoformat(), status="CLOSED",
                        price_session="regular", market_period="closed")
        due = _timestamp(data.get("next_refresh_at"))
        if due and due <= stamp and data.get("value") is not None and not (
            period == "closed" and completed_close(data, stamp, closing=expected_closing)
        ):
            data["status"], data["reason"] = "STALE", msg("quote.delay.stale")
        result.append(data)
    return result


def extended_price(data):
    """A saved snapshot's pre-market or after-hours price, with its change against the regular
    close and its time; None when the snapshot is a regular quote or lacks either price."""
    session = data.get("price_session")
    price, regular = number(data.get("value")), number(data.get("regular_value"))
    stamp = _timestamp(data.get("source_time"))
    if session not in ("pre", "post") or not price or not regular or stamp is None:
        return None
    # In the steps of today's change (``iirp.analysis.sectors.CHANGE_STEP``).
    change = format((price / regular - 1).quantize(Decimal("0.000001")), "f")
    return {"session": session, "price": str(price), "change": change, "at": stamp}


def extended_window(at):
    """(session, start, end) of the extended hours whose price shows at ``at``: the current
    pre-market (04:00 to the open) or after hours (the close to 20:00) and, after 20:00 and on
    days without a session, the latest session's after hours until the next pre-market starts.
    None in the regular session. Bounds follow the exchange calendar in Eastern time."""
    period, _ = stock_session(at)
    if period == "regular":
        return None
    if period == "pre":
        opening, _ = session_bounds(at.astimezone(ET).date())
        return "pre", opening.replace(hour=4, minute=0), opening
    day = at.astimezone(ET).date() if period == "post" else last_completed_session(at)
    _, closing = session_bounds(day)
    return "post", closing, closing.replace(hour=20, minute=0)


def shown_overnight(data, at, *, hidden=False):
    """What to show of a stock's overnight trading at ``at``: None outside the overnight hours
    and the following pre-market (``night_of``); else ``hidden`` (a guest reading a code whose
    quote they do not read, ``overnight_views``), ``none`` (no trade saved for this night: none yet,
    or the stock is not traded overnight), or the trade, ``quiet`` when the overnight hours are
    on and it is older than ``[quotes] overnight_quiet_seconds``, ``ended`` from 04:00."""
    night = night_of(at)
    if night is None:
        return None
    if hidden:
        return {"state": "hidden"}
    trade = data.get("overnight")
    if not trade or trade.get("session_day") != night.isoformat():
        return {"state": "none"}
    quiet = timedelta(seconds=refresh()["quotes"]["overnight_quiet_seconds"])
    stamp, on = _timestamp(trade["at"]), overnight_window(at) is not None
    return {"state": "trade", **trade, "quiet": on and stamp < at - quiet, "ended": not on}


def overnight_views(s, symbols, at, saved=None):
    """``shown_overnight`` for each code, from the saved quotes (``saved``: code → data, read
    when not given). For a guest (``iirp.access.for_guest``) a code whose quote they do not read
    (``shown_quotes``: not public, or not fetched since it became theirs) is ``hidden`` whatever
    is saved, so the answer never tells whether the owner watches it."""
    if night_of(at) is None:
        return dict.fromkeys(symbols)
    if saved is None:
        saved = {row.symbol: row.data for row in
                 s.scalars(select(MarketQuote).where(MarketQuote.symbol.in_(symbols)))}
    shown = set(symbols)
    if for_guest():
        from iirp.guest.quotes import public

        shown = public(s, symbols) | set(shown_quotes(s, symbols))
    return {symbol: shown_overnight(saved.get(symbol) or {}, at, hidden=symbol not in shown)
            for symbol in symbols}


def shown_extended(data, at):
    """The extended-hours price to show beside a stock at ``at``: only one quoted inside the
    window of ``extended_window``, so an older session's price never passes for today's."""
    extended, window = extended_price(data), extended_window(at)
    if extended is None or window is None:
        return None
    session, start, end = window
    return extended if extended["session"] == session and start <= extended["at"] <= end else None
