"""The provisional candle of the current session at the right end of a daily chart.

During the session, and after the close until that session's daily bar is saved,
a daily chart ends with one more candle: the regular session's open, high and
low so far and the latest price. A stock's comes from its saved Yahoo quote
snapshot (``market_stock_quotes``, the quote the pages already use); it is asked
for only while a chart is on screen, at most once per
``[today_candle] cache_seconds``, through the same Yahoo lane and pacing; in a
guest process as a guest's request for work (``request_stock_quotes``). A
home-strip instrument on the US stock calendar takes it from the daily records
of its own saved quote. Without an open, high and low only the latest price is
returned (``complete`` is false) and the chart marks just that price.

The candle is for display only. It is never written to the long-term prices or
the 24-hour cache and never enters a calculation: studies, before/after-n
windows and analyses read saved completed sessions only.
"""

from datetime import date, timedelta
from decimal import Decimal

from iirp.analysis.calendar import ET, previous_session, session_bounds, sessions
from iirp.clock import elapsed
from iirp.config import refresh
from iirp.market.quotes import _timestamp
from iirp.market.splits import other_shares
from iirp.market.yahoo import number
from iirp.models import now


def config():
    return refresh()["today_candle"]


def _text(value):
    return None if value is None else str(value)


def candle(day, values, *, quoted, fetched, previous, stamp=None):
    """The candle of session ``day`` from (open, high, low, close), or None without a valid close."""
    stamp = stamp or now()
    open_, high, low, close = (number(value) for value in values)
    if close is None or close <= 0 or not sessions(day, day):
        return None
    opening, closing = session_bounds(day)
    complete = (None not in (open_, high, low) and min(open_, high, low) > 0
                and low <= min(open_, close) and high >= max(open_, close))
    previous = number(previous)
    return {
        "date": day.isoformat(),
        "open": _text(open_) if complete else None,
        "high": _text(high) if complete else None,
        "low": _text(low) if complete else None,
        "close": _text(close),
        "complete": complete,
        # In the session, or the session's close waiting for the daily update to save its bar.
        "state": "intraday" if opening <= stamp < closing else "closing",
        "quoted_at": quoted.isoformat() if quoted else None,
        "fetched_at": fetched.isoformat() if fetched else None,
        "previous_close": _text(previous) if previous and previous > 0 else None,
        "change_percent": float((close / previous - 1) * 100) if previous and previous > 0 else None,
    }


def continues(day, after):
    """Whether the candle of ``day`` directly follows a chart whose newest bar is ``after``.

    A chart that stops earlier (an old trade's window, or bars not yet updated)
    gets no candle: it would sit after a gap of missing sessions.
    """
    return after is None or (day > after and previous_session(day) <= after)


def stock_candle(row, after: date | None, stamp=None):
    """A stock's provisional candle from its saved quote, if its session is newer than ``after``."""
    if row is None:
        return None
    data = row.data or {}
    quoted = _timestamp(data.get("regular_time"))
    if quoted is None:
        return None
    day = quoted.astimezone(ET).date()
    if not sessions(day, day) or not continues(day, after):
        return None
    opening, closing = session_bounds(day)
    # A price stamped before the open belongs to the previous session.
    if not opening <= quoted <= elapsed(closing, timedelta(minutes=5)):
        return None
    return candle(day, (data.get("day_open"), data.get("day_high"), data.get("day_low"), data.get("regular_value")),
                  quoted=quoted, fetched=row.fetched_at, previous=data.get("previous_close"), stamp=stamp)


def strip_candle(data, fetched, after: date | None, stamp=None):
    """A home-strip instrument's provisional candle from the daily records of its saved quote."""
    records = (data or {}).get("records") or []
    trading_day = (data or {}).get("as_of")
    record = next((item for item in reversed(records) if item.get("date") == trading_day), None)
    if record is None:
        return None
    day = date.fromisoformat(trading_day)
    if not sessions(day, day) or not continues(day, after):
        return None
    previous = next((item.get("close") for item in reversed(records) if item.get("date", "") < trading_day), None)
    return candle(day, (record.get("open"), record.get("high"), record.get("low"), record.get("close")),
                  quoted=_timestamp(data.get("source_time")), fetched=fetched, previous=previous, stamp=stamp)


def wanted(row, stamp):
    """Whether a visible chart should ask for a new snapshot now.

    Only from today's open: before it no candle can be newer than the saved bars.
    After the close, only until a snapshot of the closing price is saved.
    """
    from iirp.market.stock_quotes import completed_close
    day = stamp.astimezone(ET).date()
    if not sessions(day, day):
        return False
    opening, closing = session_bounds(day)
    if stamp < opening:
        return False
    if row is not None and stamp >= closing and completed_close(row.data or {}, stamp, closing=closing):
        return False
    return row is None or row.fetched_at is None or row.fetched_at <= stamp - timedelta(seconds=config()["cache_seconds"])


def counted(candle, close):
    """A stock's candle with its change counted from ``close``, the saved close of the session
    before it, as its page header and its saved bars count it: Yahoo's own previous close is less
    the dividend on an ex-dividend day. As it is without a saved close; None while the quote is in
    other shares than the saved bars (``other_shares``: a split's first day)."""
    if candle is None or close is None:
        return candle
    if other_shares(close, candle["previous_close"], candle["close"]):
        return None
    close = Decimal(str(close))
    return {**candle, "previous_close": format(close.normalize(), "f"),
            "change_percent": float((Decimal(candle["close"]) / close - 1) * 100)}


def _saved(s, symbol, day):
    """The newest completed session saved for a symbol (long-term series or 24-hour cache),
    and its close of the session before ``day``."""
    from sqlalchemy import select

    from iirp.market.cache import bar_model, display_cache
    from iirp.models import Security
    security = s.scalar(select(Security).where(Security.symbol == symbol).order_by(Security.id).limit(1))
    cache = display_cache(s, security.id) if security else None
    if cache is None:
        return None, None
    bar = bar_model(cache)
    return cache.complete_through, s.scalar(select(bar.close).where(
        bar.cache_id == cache.id, bar.session_date == previous_session(day), bar.status == "VALID"))


def ensure(s, symbol, after: date | None):
    """Ask for a stock's snapshot when due, and return its candle as saved now (None if not shown).

    Once the session's daily bar is saved the candle is gone, also from a chart that
    stops earlier on purpose (one drawn as of an earlier day).
    """
    from iirp.market.stock_quotes import request_stock_quotes, shown_quote
    from iirp.market.yahoo import MARKETS
    stamp = now()
    row = shown_quote(s, symbol)
    if symbol in MARKETS:
        result = strip_candle(row.data, row.fetched_at, after, stamp) if row else None
    else:
        if wanted(row, stamp):
            request_stock_quotes(s, [symbol])
        result = stock_candle(row, after, stamp)
    if result is None:
        return None
    through, close = _saved(s, symbol, date.fromisoformat(result["date"]))
    if through is not None and through.isoformat() >= result["date"]:
        return None
    return result if symbol in MARKETS else counted(result, close)

