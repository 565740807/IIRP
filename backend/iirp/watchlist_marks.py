"""The side panel's marks beside watched stocks: a big move today, earnings within a week
and new Insider trades.

Every rule is decided here from local tables (the saved quotes, earnings dates and
filings); the page only shows the marks. No source is asked. A mark has its kind, the
time it became news (``at``), its text (a message) and the block of the company page it
points to (``anchor``). Marks of one stock come in that order: move, earnings, Insider.

- Move: today's change as the board gives it, or a pre-market or after-hours price
  against the regular close, at least the threshold either way. An extended-hours price
  counts until the next regular session opens.
- Earnings: the next earnings time within seven calendar days, today included, from the
  saved quote (Yahoo's earnings fields); only a quote without them takes the time from the
  saved Yahoo earnings dates, which otherwise give just the EPS estimate of that day. It
  shows until the time passes; a release after the close shows until the next open, and
  an expected day until its end. ``upcoming_earnings`` gives the same next time over any
  number of days, for other pages that list coming dates.
- Insider: open-market purchases and sales accepted after the stock's start (the later of
  when it was added and when its company page was last read), as the home page's news
  counts them. A filing that an optional feature's own mark shows (its
  ``WATCHLIST_COVERED_FILINGS``) is left out: the more specific mark stands for it.
"""

from datetime import datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import Text, cast, func, literal_column, select

from iirp.analysis.calendar import ET, next_regular_open_after, session_bounds
from iirp.market.quotes import _timestamp
from iirp.market.stock_quotes import extended_price
from iirp.market.yahoo import number
from iirp.messages import msg
from iirp.models import EarningsSource, now

EARNINGS_DAYS = 7
# How far ahead a stock's page looks for its next earnings, as its coming events do.
NEXT_EARNINGS_DAYS = 120
OPEN, CLOSE = time(9, 30), time(16)
# Saved Yahoo earnings dates from two days back to past the week, filtered in the database.
NEAR_RECORDS = literal_column(
    "'$[*] ? (@.announced_at >= $low && @.announced_at <= $high)'::jsonpath")


def _next_open(stamp):
    return session_bounds(next_regular_open_after(stamp))[0]


def _percent(ratio):
    return f"{ratio * 100:.2f}"


def _move(quote, saved, threshold, at):
    """The day's big move: the extended-hours price first (it is newer), then today's change."""
    limit = Decimal(str(threshold)) / 100
    moves = []
    # The same price and change as the side panel's extended-hours line (``extended_price``).
    extended = extended_price(saved)
    if extended and at < _next_open(extended["at"]):
        moves.append((extended["session"], Decimal(extended["change"]), extended["at"]))
    change = number(quote["change"])
    if change is not None:
        moves.append(("regular", change, quote["as_of"] or quote["fetched_at"] or at))
    for period, ratio, when in moves:
        if abs(ratio) >= limit:
            session = msg("watchlist.mark.session.regular" if period == "regular"
                          else "watchlist.mark.session.pre" if period == "pre"
                          else "watchlist.mark.session.post")
            return {"kind": "move", "at": when, "anchor": "chart",
                    "text": msg("watchlist.mark.move", session=session, change=_percent(ratio),
                                threshold=f"{threshold:g}")}
    return None


def _shown_until(start, estimate):
    local = start.astimezone(ET)
    if estimate:
        return datetime.combine(local.date() + timedelta(days=1), time(0), tzinfo=ET)
    return _next_open(start) if local.time() >= CLOSE else start


def _quote_times(saved):
    """(time, expected, last time) of the saved quote's earnings: the exact time, then the
    expected range when it starts elsewhere (Yahoo keeps the past time until it moves on)."""
    earnings = saved.get("earnings") or {}
    at, start, end = (_timestamp(earnings.get(key)) for key in ("at", "start", "end"))
    estimate = earnings.get("estimate") is True
    times = []
    if at:
        expected = estimate and start in (None, at)
        times.append((at, expected, end if expected and end else at))
    if start and start != at:
        times.append((start, estimate, end or start))
    return times


def _last_day(at):
    """The last calendar day (US Eastern) of the earnings mark's week, today included."""
    return at.astimezone(ET).date() + timedelta(days=EARNINGS_DAYS - 1)


def _next_earnings(saved, records, at, last_day):
    """The first earnings time still shown at ``at`` on a day up to ``last_day``: its time,
    whether it is only an expected day, and the saved EPS estimate of that day."""
    eps = {}
    found = []
    for record in records:
        stamp = _timestamp(record.get("announced_at"))
        if stamp:
            found.append((stamp, False, stamp))
            estimate = (record.get("earnings") or {}).get("eps_estimate")
            if estimate is not None:
                eps[stamp.astimezone(ET).date()] = estimate
    # The quote's time is the newer word: the saved dates then only give the EPS estimate
    # of the same day, since an old snapshot may still hold a date that has since moved.
    for when, expected, last in _quote_times(saved) or sorted(found):
        day = when.astimezone(ET).date()
        if day > last_day or _shown_until(last, expected) <= at:
            continue
        return {"at": when, "expected": expected, "eps_estimate": eps.get(day)}
    return None


def _earnings(saved, records, at):
    found = _next_earnings(saved, records, at, _last_day(at))
    return found and _earnings_mark(found)


def _earnings_mark(found):
    when, estimate = found["at"], found["eps_estimate"]
    tail = msg("watchlist.mark.eps", value=estimate) if estimate is not None else ""
    if found["expected"]:
        day = when.astimezone(ET).date()
        text = msg("watchlist.mark.earnings_expected", day=day.isoformat(), eps=tail)
    else:
        clock = when.astimezone(ET).time()
        timing = msg("watchlist.mark.timing.pre" if clock < OPEN
                     else "watchlist.mark.timing.post" if clock >= CLOSE
                     else "watchlist.mark.timing.during")
        text = msg("watchlist.mark.earnings", at=when.isoformat(), timing=timing, eps=tail)
    return {"kind": "earnings", "at": when, "anchor": "earnings", "text": text}


def _records(s, wanted, at, last_day):
    """Each code's saved Yahoo earnings dates from two days before ``at`` to past
    ``last_day``, from its newest snapshot."""
    low = (at.astimezone(ET).date() - timedelta(days=2)).isoformat()
    high = (last_day + timedelta(days=2)).isoformat()
    symbols = {*wanted, *(key.replace("-", ".") for key in wanted)}
    bounds = func.jsonb_build_object("low", cast(low, Text), "high", cast(high, Text))
    near = func.jsonb_path_query_array(EarningsSource.data["records"], NEAR_RECORDS, bounds)
    rows = s.execute(select(EarningsSource.symbol, near)
                     .where(EarningsSource.provider == "yahoo", EarningsSource.symbol.in_(symbols))
                     .order_by(EarningsSource.symbol, EarningsSource.fetched_at.desc())
                     .distinct(EarningsSource.symbol))
    found = {}
    for symbol, records in rows:
        found.setdefault(symbol.upper().replace(".", "-"), records or [])
    return found


def covered_filings(s, since, at):
    """Accession numbers of filings that installed features mark themselves. None in a guest
    process: features' own watchlist marks are the owner's, so a guest's Insider marks keep
    those filings."""
    from iirp.access import guest
    from iirp.extensions import provided

    if guest():
        return frozenset()

    return frozenset(accession for covered in provided("WATCHLIST_COVERED_FILINGS")
                     for accession in covered(s, since, at))


def _insider(s, since, at, rows=None):
    from iirp.insider.activity import new_trades

    marks = {}
    skip = covered_filings(s, since, at) if rows is None else frozenset()
    for news in new_trades(s, since, at=at, skip=skip, rows=rows, traders=False):
        bought, sold = news["amounts"]["buy"], news["amounts"]["sell"]
        sides = []
        if news["buys"]:
            sides.append(msg("watchlist.mark.insider.bought" if bought
                             else "watchlist.mark.insider.bought_unpriced", amount=bought))
        if news["sales"]:
            sides.append(msg("watchlist.mark.insider.sold" if sold
                             else "watchlist.mark.insider.sold_unpriced", amount=sold))
        text = msg("watchlist.mark.insider", count=news["filings"], sides=sides,
                   at=news["latest_at"])
        marks[news["ticker"]] = {"kind": "insider", "at": news["latest_at"], "anchor": "insider",
                                 "text": text}
    return marks


def saved_quotes(s, wanted):
    """Code → its saved quote snapshot (``stock_quote``), for the codes that have one the reader
    sees (``market.stock_quotes.shown_quotes``: for a guest, a quote of their own code fetched
    since they asked)."""
    from iirp.market.stock_quotes import shown_quotes

    return {symbol: row.data for symbol, row in shown_quotes(s, wanted).items()}


def upcoming_earnings(s, symbols, until, *, at=None, saved=None):
    """Code → its next earnings time from ``at`` (now) through the day ``until`` (US Eastern),
    by the earnings mark's rule, for the codes that have one: ``at`` (the time, or the start
    of an expected day), ``expected`` and the saved Yahoo ``eps_estimate`` of that day (None
    without one). Local reads only; ``saved`` are the quote snapshots when already read."""
    at = at or now()
    wanted = sorted(symbols)
    saved = saved_quotes(s, wanted) if saved is None else saved
    records = _records(s, wanted, at, until)
    upcoming = {}
    for key in wanted:
        found = _next_earnings(saved.get(key) or {}, records.get(key, []), at, until)
        if found:
            upcoming[key] = found
    return upcoming


def earnings_session(when):
    """Whether an earnings time is before the open, during the session or after the close."""
    clock = when.astimezone(ET).time()
    return "pre" if clock < OPEN else "post" if clock >= CLOSE else "during"


def next_earnings(s, symbol, at=None):
    """A stock's next earnings within ``NEXT_EARNINGS_DAYS`` by ``upcoming_earnings`` (the same
    date the coming events list): its day (US Eastern), its time and session unless only the
    day is expected. None without one. ``symbol`` is read as given and with "." as "-"."""
    at = at or now()
    codes = list(dict.fromkeys([symbol.strip().upper(), symbol.strip().upper().replace(".", "-")]))
    until = at.astimezone(ET).date() + timedelta(days=NEXT_EARNINGS_DAYS)
    found = upcoming_earnings(s, codes, until, at=at)
    item = next((found[code] for code in reversed(codes) if code in found), None)
    if item is None:
        return None
    expected = item["expected"]
    return {"day": item["at"].astimezone(ET).date(), "at": None if expected else item["at"],
            "session": None if expected else earnings_session(item["at"]), "expected": expected}


def marks(s, since, quotes, threshold, at, saved=None, insider_rows=None):
    """Code → its marks, for the codes of ``since`` (code → start of its news); ``quotes`` are
    the board's (code → today's price and change), ``saved`` the snapshots when already read."""
    wanted = sorted(since)
    saved = saved_quotes(s, wanted) if saved is None else saved
    earnings = upcoming_earnings(s, wanted, _last_day(at), at=at, saved=saved)
    insider = _insider(s, since, at, insider_rows)
    result = {}
    for key in wanted:
        coming = earnings.get(key)
        found = [_move(quotes[key], saved.get(key) or {}, threshold, at),
                 coming and _earnings_mark(coming), insider.get(key)]
        result[key] = [mark for mark in found if mark]
    return result
