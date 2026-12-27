"""Cash dividends of a long-term series: Yahoo's, and saved supplements where Yahoo has none.

Yahoo's dividends are saved on the bars, in split-adjusted units. A supplement row
(``dividend_supplement``, pasted from a checked AI answer) is counted only when all of
these hold when it is read:

- supplements are used (``iirp.supplement.kinds.used``) and the row is enabled;
- its ex-date is a saved valid bar of the series (a dividend on a missing session is not
  counted, as for Yahoo's);
- Yahoo has no dividend that day nor within ``WINDOW`` sessions before or after it.

The last check is made on every read, so when a later download brings the same payment
back from Yahoo, Yahoo's is used and the supplement steps aside without being changed.
A supplement amount is per share at the time; it is divided by the product of the splits
saved after its ex-date (not on it), so a later split never makes it stale.
"""
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from iirp.analysis.calendar import session_window, sessions
from iirp.market.splits import split_after
from iirp.models import DividendSupplement, LongPriceBar, Security, has_dividend, has_split
from iirp.supplement.kinds import used

WINDOW = 5
YAHOO, SUPPLEMENT = "yahoo", "supplement"
# Row states: counted, Yahoo has the payment (same day or nearby), not a saved valid bar.
USED, COVERED, NOT_SESSION = "used", "covered_by_yahoo", "not_a_session"


def splits(s, series_id) -> list[tuple[date, Decimal]]:
    return list(s.execute(
        select(LongPriceBar.session_date, LongPriceBar.splits)
        .where(LongPriceBar.cache_id == series_id, has_split(LongPriceBar))).all())


def yahoo_dividends(s, series_id) -> dict[date, Decimal]:
    """Every saved Yahoo dividend of the series, whatever the bar's state."""
    return dict(s.execute(
        select(LongPriceBar.session_date, LongPriceBar.dividends)
        .where(LongPriceBar.cache_id == series_id, has_dividend(LongPriceBar))).all())


def neighbours(day: date, calendar: str) -> list[date] | None:
    """The ``WINDOW`` sessions on each side of ``day`` and the day, or None off-session."""
    if not sessions(day, day, calendar):
        return None
    return session_window(day, WINDOW, WINDOW, calendar)


def judge(s, series, rows, yahoo=None, saved_splits=None) -> dict[str, dict]:
    """State and split-adjusted amount of each supplement row of one series, by row id."""
    if not rows:
        return {}
    calendar = (s.get(Security, series.security_id).calendar or "XNYS")
    yahoo = yahoo_dividends(s, series.id) if yahoo is None else yahoo
    saved_splits = splits(s, series.id) if saved_splits is None else saved_splits
    valid = set(s.scalars(
        select(LongPriceBar.session_date)
        .where(LongPriceBar.cache_id == series.id, LongPriceBar.status == "VALID",
               LongPriceBar.close > 0,
               LongPriceBar.session_date.in_({row.ex_date for row in rows}))))
    result = {}
    for row in rows:
        window = neighbours(row.ex_date, calendar)
        if row.ex_date not in valid or window is None:
            state = NOT_SESSION
        elif any(day in yahoo for day in window):
            state = COVERED
        else:
            state = USED
        result[row.id] = {"state": state,
                          "amount": row.amount / split_after(saved_splits, row.ex_date)}
    return result


def cash_dividends(s, series, start: date, end: date, supplements: bool | None = None
                   ) -> dict[date, dict]:
    """Each counted dividend from ``start`` to ``end`` on a saved valid bar.

    A value is ``{"amount", "source", "id"}``: the split-adjusted amount, ``yahoo`` or
    ``supplement``, and the supplement row's id (None for Yahoo). A supplement's value
    also has ``row``, the saved row (its source, link and uncertain flag). ``supplements``:
    whether supplements are used, when the caller has read it already (``used``).
    """
    result = {day: {"amount": amount, "source": YAHOO, "id": None}
              for day, amount in s.execute(
                  select(LongPriceBar.session_date, LongPriceBar.dividends)
                  .where(LongPriceBar.cache_id == series.id, has_dividend(LongPriceBar),
                         LongPriceBar.status == "VALID", LongPriceBar.close > 0,
                         LongPriceBar.session_date.between(start, end)))}
    if not (used(s, "dividends") if supplements is None else supplements):
        return result
    rows = list(s.scalars(
        select(DividendSupplement)
        .where(DividendSupplement.symbol == series.symbol, DividendSupplement.enabled.is_(True),
               DividendSupplement.ex_date.between(start, end))))
    states = judge(s, series, rows)
    for row in rows:
        if states[row.id]["state"] == USED:
            result[row.ex_date] = {"amount": states[row.id]["amount"], "source": SUPPLEMENT,
                                   "id": row.id, "row": row}
    return dict(sorted(result.items()))
