"""Price change n sessions before and after insider trades, for lists.

With t the trade's session (the next session when the trade date is not one)
and C the close: before = C(t)/C(t−n) − 1, after = C(t+n)/C(t) − 1. A session
that has not happened yet stays empty with its expected date; today's session
before the close is marked intraday. Prices come from the 24-hour cache of
the ticker the filing states; nothing here requests a provider.

With ``include_today`` a window ending on today's session, before the cache
holds its bar, uses today's provisional close from the saved quote snapshot
(``iirp.analysis.provisional``: today's, complete, the bars ending on the
previous session, recent in the session, the closing one after the close):
status ``provisional``, never saved. Once the session has opened, the tickers with
such a window are listed in ``quote_symbols`` so the page can add them to its shared
quote request.

The ticker is the one written in the filing. Its security counts as
confirmed only when SEC's ticker list linked it to this issuer; otherwise the
values are shown and marked as pending confirmation.
"""

import re
from bisect import bisect_left
from datetime import date, timedelta

from sqlalchemy import select

from iirp.access import guest
from iirp.analysis import provisional
from iirp.analysis.calendar import ET, completed_through, sessions
from iirp.analysis.research import _bars_by_date, _price, _ratio, _text
from iirp.guest import REQUEST
from iirp.market.cache import display_cache, fetch_audience, price_expiry, settled_session
from iirp.messages import msg
from iirp.models import ACTIVE, Job, Security, now

TICKER = re.compile(r"[A-Z0-9][A-Z0-9.\-]{0,9}")
# Default company/person range; a fetch for any list covers it too, so
# opening the company page afterwards needs no second request.
COVER_DAYS = 183
FETCH_TICKERS = 20


def provider_symbol(ticker: str | None) -> str | None:
    """Filing ticker as Yahoo writes it (BRK.B → BRK-B); None when unusable."""
    value = (ticker or "").strip().upper()
    if not TICKER.fullmatch(value) or value in {"NONE", "NA", "N/A", "NULL"}:
        return None
    return value.replace(".", "-")


def _today():
    return now().astimezone(ET).date()


def _securities(s, symbols):
    if not symbols:
        return {}
    rows = s.scalars(select(Security).where(Security.symbol.in_(symbols)).order_by(Security.id)).all()
    found = {}
    for row in rows:
        found.setdefault(row.symbol, row)
    return found


def _ticker_state(s, security, issuer_ids):
    """Whether prices are ready, being fetched, not fetched, or not available."""
    if security is None:
        return {"status": "not_fetched"}
    base = {"security_id": security.id,
            "confirmed": bool(security.issuer_id) and security.issuer_id in issuer_ids}
    if security.status not in {"PENDING", "VERIFIED"}:
        return {**base, "status": "unavailable", "reason": msg("window.reason.not_us_stock")}
    # A daily-price fetch fills either the owner's caches or the guests' (``fetch_audience``):
    # only the reader's own tells whether their prices are coming or failed.
    active = s.scalars(select(Job.id).where(
        (Job.kind == "market_identity") | ((Job.kind == "market_history") & fetch_audience()),
        Job.status.in_(ACTIVE), Job.target["security_id"].astext == security.id)).all()
    if active and REQUEST.get() is None and not guest():
        from iirp.jobs.queue import guests_only

        # Work only guests wait for is not the owner's: the owner's page asks for its own
        # (planning links the same job, at the owner's rank).
        active = [job_id for job_id in active if not guests_only(s, job_id)]
    cache = display_cache(s, security.id)
    if active:
        return {**base, "status": "fetching", "cache": cache}
    if security.status == "PENDING":
        failed = s.scalar(select(Job.id).where(
            Job.kind == "market_identity", Job.status.in_(("FAILED", "PARTIAL")),
            Job.target["security_id"].astext == security.id).limit(1))
        if failed:
            return {**base, "status": "unavailable", "reason": msg("window.reason.no_quote")}
        return {**base, "status": "not_fetched"}
    if cache is None:
        failed_today = s.scalar(select(Job.id).where(
            Job.kind == "market_history", Job.status.in_(("FAILED", "PARTIAL")), fetch_audience(),
            Job.target["security_id"].astext == security.id,
            Job.target["round"].astext == _today().isoformat()).limit(1))
        if failed_today:
            return {**base, "status": "unavailable", "reason": msg("window.reason.no_prices")}
        return {**base, "status": "not_fetched"}
    return {**base, "status": "ready", "cache": cache}


class _Sessions:
    """Exchange sessions around a set of dates, with t−n and t+n lookups."""

    def __init__(self, first: date, last: date, n: int, calendar: str):
        pad = timedelta(days=n * 2 + 14)
        self.days = sessions(first - pad, last + pad, calendar)

    def anchor(self, day: date) -> int:
        return bisect_left(self.days, day)

    def at(self, index: int) -> date | None:
        return self.days[index] if 0 <= index < len(self.days) else None


def _change(index, start, end, cutoff, today_session, settled=None, with_today=False):
    """One before/after change and why it may be empty. ``with_today``: the index holds
    today's provisional bar, used by a window ending today."""
    if start is None or end is None:
        return {"value": None, "start_date": None, "end_date": None, "status": "missing"}
    later = max(start, end)
    result = {"start_date": start.isoformat(), "end_date": end.isoformat(), "value": None}
    if with_today and later == today_session:
        first, last = _price(index, start, later), _price(index, end, later)
        result.update(value=_ratio(first, last),
                      status="missing" if None in (first, last) else "provisional")
        return result
    if later > cutoff:
        result["status"] = "intraday" if later == today_session else "pending"
        return result
    if settled is not None and later > settled and later not in index:
        result["status"] = "daily_update_pending"
        return result
    first, last = _price(index, start, cutoff), _price(index, end, cutoff)
    if first is None or last is None:
        result["status"] = "missing"
        return result
    result["value"] = _ratio(first, last)
    result["status"] = "available"
    return result


def _today_bars(s, symbol, bars, stamp, block):
    """The bars ending with today's provisional bar, or None (the reason kept in ``block``)."""
    candle, reason = provisional.snapshot(s, symbol, stamp)
    extended = provisional.extend(bars, candle)
    if extended is None:
        block["reasons"].append(reason or "gap")
        return None
    block["used"].append(candle)
    return extended


def trade_windows(s, items: list[dict], n: int, *, today: date | None = None,
                  include_today=False) -> dict:
    """Before/after-n changes for ``items`` of {ticker, date, issuer_id}."""
    return with_today(s, stored_windows(s, items, n, today=today), include_today=include_today)


def stored_windows(s, items: list[dict], n: int, *, today: date | None = None) -> dict:
    """The windows from the saved prices alone, as JSON (``with_today`` finishes them).

    ``reach``: each stock with a window ending on today's session before its cache holds
    today's bar, with what ending those windows on today's quote needs: its last bar's day and
    close, its bars at the windows' other ends and the windows ([day, side, start, end])."""
    from iirp.market.cache import price_bars

    by_symbol = _by_symbol(s, items)
    tickers, results, reach = {}, {}, []
    for symbol, (security, rows) in by_symbol.items():
        state, cache, calendar, cutoff, settled, today_session = _prices(s, security, rows, today)
        days = [date.fromisoformat(row["date"][:10]) for row in rows]
        grid = _Sessions(min(days), max(days), n, calendar)
        # Only the sessions around these trades are looked up (exact dates), so only they are read.
        span = [(grid.days[0], grid.days[-1])] if grid.days else None
        bars, _ = price_bars(s, security.id, cache.id, ranges=span) if cache else ([], None)
        index = _bars_by_date(bars)
        # A window ending today before the cache holds today's bar.
        reaching = cache is not None and today is None and today_session is not None \
            and today_session not in index and any(
                today_session in (grid.at(grid.anchor(day)), grid.at(grid.anchor(day) + n))
                for day in days)
        if reaching:
            reach.append({"symbol": symbol, "last": bars[-1]["date"] if bars else None,
                          "close": bars[-1]["close"] if bars else None,
                          "cutoff": str(cutoff), "today": str(today_session),
                          "settled": str(settled), "bars": [], "sides": []})
        needed_start, needed_end = None, None
        for row, day in zip(rows, days, strict=True):
            position = grid.anchor(day)
            anchor = grid.at(position)
            before, after = grid.at(position - n), grid.at(position + n)
            needed_start = before if needed_start is None or (before and before < needed_start) else needed_start
            closed = [day for day in (anchor, after) if day and day <= settled]
            if closed and (needed_end is None or max(closed) > needed_end):
                needed_end = max(closed)
            entry = {"anchor_date": anchor.isoformat() if anchor else None}
            for side, start, end in (("before", before, anchor), ("after", anchor, after)):
                if cache is None:
                    later = max(start, end) if start and end else None
                    entry[side] = {"value": None, "start_date": _text(start), "end_date": _text(end),
                                   "status": ("intraday" if later == today_session else "pending")
                                   if later and later > cutoff else "no_prices"}
                    continue
                entry[side] = _change(index, start, end, cutoff, today_session, settled)
                if reaching and start and end and max(start, end) == today_session:
                    _reached(reach[-1], bars, row["date"][:10], side, start, end)
            results[(symbol, row["date"][:10])] = entry
        if state["status"] == "ready" and (
                (needed_start and cache.start_date > needed_start)
                or (needed_end and cache.complete_through < needed_end)):
            # The cache misses earlier dates or sessions closed since; one wider fetch is due.
            state["status"] = "not_fetched"
        if cache is not None:
            state["fetched_at"] = cache.fetched_at.isoformat()
            state["expires_at"] = expiry.isoformat() if (expiry := price_expiry(cache)) else None
        state["needed_start"] = _text(needed_start)
        tickers[symbol] = state
    output = []
    for item in items:
        symbol = provider_symbol(item.get("ticker"))
        key = (symbol, (item.get("date") or "")[:10])
        output.append({"ticker": item.get("ticker"), "date": item.get("date"), "symbol": symbol,
                       **results.get(key, {"anchor_date": None, "before": None, "after": None})})
    return {"n": n, "items": output, "tickers": tickers, "reach": reach}


def _by_symbol(s, items: list[dict]) -> dict:
    """Code → (security, items) of the items with a usable code and date."""
    by_symbol: dict[str, list[dict]] = {}
    latest = (_today() + timedelta(days=31)).isoformat()
    for item in items:
        symbol = provider_symbol(item.get("ticker"))
        # A date far in the future is a filing error; nothing to compute.
        if symbol and item.get("date") and item["date"][:10] <= latest:
            by_symbol.setdefault(symbol, []).append(item)
    securities = _securities(s, list(by_symbol))
    return {symbol: (securities.get(symbol), rows) for symbol, rows in by_symbol.items()}


def _prices(s, security, rows, today):
    """A stock's price state, its cache, calendar, cutoff, settled session and today's session:
    what its windows read besides the bars."""
    issuers = {row.get("issuer_id") for row in rows if row.get("issuer_id")}
    state = _ticker_state(s, security, issuers)
    cache = state.pop("cache", None)
    calendar = (security.calendar if security else None) or "XNYS"
    cutoff = completed_through(today, calendar)
    settled = min(cutoff, settled_session(cache, calendar)) if cache is not None else cutoff
    current = today or _today()
    today_session = current if sessions(current, current, calendar) else None
    return state, cache, calendar, cutoff, settled, today_session


def stored_inputs(s, items: list[dict]) -> dict:
    """What ``stored_windows`` of ``items`` reads now besides the bars, with the bars' version
    (``bars_version``), as JSON: equal inputs give an equal read."""
    from iirp.market.cache import bars_version

    found = {}
    for symbol, (security, rows) in _by_symbol(s, items).items():
        state, cache, calendar, cutoff, settled, today_session = _prices(s, security, rows, None)
        found[symbol] = {"security": [security.id, security.status, security.issuer_id, calendar]
                         if security else None, "state": state, "cache": bars_version(s, cache),
                         "sessions": [str(cutoff), str(settled), str(today_session)]}
    return found


def _reached(reach, bars, day, side, start, end):
    """Keep a window ending today and the saved bar at its other end."""
    reach["sides"].append([day, side, start.isoformat(), end.isoformat()])
    other = min(start, end).isoformat()
    if other not in {bar["date"] for bar in reach["bars"]}:
        reach["bars"] += [bar for bar in bars if bar["date"] == other]


def with_today(s, stored: dict, *, include_today=False, stamp=None) -> dict:
    """``stored_windows`` finished at ``stamp``: once the session opened the stocks reaching
    today join ``quote_symbols``, and with ``include_today`` their windows ending today use
    today's provisional close from the saved quote."""
    stamp = stamp or now()
    opened = provisional.opened(stamp)
    block = {"used": [], "reasons": [], "reached": bool(stored["reach"])}
    items, quote_symbols = [dict(item) for item in stored["items"]], []
    for reach in stored["reach"]:
        if opened:
            quote_symbols.append(reach["symbol"])
        last = [{"date": reach["last"], "close": reach.get("close")}] if reach["last"] else []
        extended = _today_bars(s, reach["symbol"], last, stamp, block) if include_today else None
        if extended is None:
            continue
        index = _bars_by_date([*reach["bars"], extended[-1]])
        cutoff, today_session, settled = (date.fromisoformat(reach[key])
                                          for key in ("cutoff", "today", "settled"))
        for day, side, start, end in reach["sides"]:
            change = _change(index, date.fromisoformat(start), date.fromisoformat(end), cutoff,
                             today_session, settled, True)
            for item in items:
                if item["symbol"] == reach["symbol"] and (item["date"] or "")[:10] == day:
                    item[side] = change
    return {"n": stored["n"], "items": items, "tickers": stored["tickers"],
            "quote_symbols": quote_symbols, "today": _today_block(s, stamp, block, include_today)}


def _today_block(s, stamp, block, include_today):
    """``included`` when a window uses today's provisional bar; ``excluded`` when one could.
    The quotes are asked for by the page's shared quote request, not here."""
    status = provisional.idle(stamp, [])
    if not block["reached"] or not provisional.opened(stamp):
        return status
    if not include_today:
        return {**status, "status": "excluded"}
    if block["used"]:
        provisional.include(status, stamp, block["used"])
    return provisional.finish(s, status, [], block["reasons"] or ["no_quote"], stamp)


def request_trade_prices(s, items: list[dict], n: int, *, foreground: bool = False) -> dict:
    """Plan one price fetch per ticker whose windows still lack prices.

    Fetches cover the default six-month view and the earliest t−n needed,
    through today, as one request per ticker. Asking again while a fetch
    runs, after it failed today, or once the cache covers the need adds nothing.
    """
    from iirp.jobs.batches import _create
    from iirp.market.yahoo import digest

    windows = trade_windows(s, items, n)
    due = sorted(symbol for symbol, state in windows["tickers"].items() if state["status"] == "not_fetched")
    if not due:
        return {"requested": [], "batch_ids": []}
    today = _today()
    starts = [date.fromisoformat(windows["tickers"][symbol]["needed_start"])
              for symbol in due if windows["tickers"][symbol].get("needed_start")]
    start = min([today - timedelta(days=COVER_DAYS), *starts])
    batch_ids = []
    for offset in range(0, len(due), FETCH_TICKERS):
        chunk = due[offset:offset + FETCH_TICKERS]
        params = {"kind": "market_history", "tickers": chunk, "start_date": start.isoformat(),
                  "end_date": today.isoformat(), "purpose": "insider_window"}
        params["request_id"] = "insider-prices-" + digest([params, today.isoformat(), foreground])[:40]
        # A page the reader opened (company, person, transaction) goes first;
        # the home feed's tickers follow as automatic work.
        batch, reused = (_create(s, params) if foreground
                         else _create(s, params, trigger="automatic", policy_key="market"))
        if not reused:
            batch.title = msg("batch.title.insider_prices", symbols=", ".join(chunk[:3]), count=len(chunk))
        batch_ids.append(batch.id)
    return {"requested": due, "batch_ids": batch_ids}
