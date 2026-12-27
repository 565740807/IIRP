"""Where a long-term series' saved Yahoo dividends skip payments their rhythm expects.

The rule, for each saved ex-date after the fourth: the rhythm is the median of the
three or four intervals before it, judged only from 25 to 200 days. An interval of at
least 1.6 times the rhythm misses ``round(interval / rhythm) - 1`` payments, expected
at the earlier ex-date plus whole rhythms. When the next payment is at least 95% of the
one before the gap, the gap is a suspected omission of the data (``suspected_missing``);
otherwise the company may really have stopped (``possible_suspension``). A gap whose
expected payments are all counted from supplements is ``supplemented``; one whose
expected dates a saved "none" range covers is ``confirmed_none``.

This describes the saved data against its own rhythm; it is not a forecast. Only bars
with a dividend are read (``ix_long_price_bar_dividends``), every year and series, a group
of series per statement so that no statement grows with the number of series.
"""
import statistics
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import String, cast, literal_column, select

from iirp.market.dividends import USED, judge, splits
from iirp.market.total_return import key
from iirp.models import (
    DividendSupplement,
    LongPriceBar,
    LongPriceSeries,
    Security,
    SupplementNone,
    has_dividend,
)

SHORTEST, LONGEST, STRETCH, RESUMED = 25, 200, 1.6, Decimal("0.95")
# Series per statement: about 500 saved dividends, a few index pages, and at most a table
# page each for the pages a vacuum has not yet marked all-visible.
GROUP = 20
ORDER = ("suspected_missing", "possible_suspension", "supplemented", "confirmed_none")
# Every series' gaps by its id, with the version of the series row they were found at.
_found: dict[str, tuple[str, list[dict]]] = {}


def find_gaps(payments) -> list[dict]:
    """The gaps of one series' ex-dates and amounts, in date order."""
    days = [day for day, _ in payments]
    amounts = dict(payments)
    found = []
    for k in range(1, len(days)):
        before = [(days[j] - days[j - 1]).days for j in range(max(1, k - 4), k)]
        if len(before) < 3:
            continue
        cadence = statistics.median(before)
        if not SHORTEST <= cadence <= LONGEST:
            continue
        interval = (days[k] - days[k - 1]).days
        if interval < STRETCH * cadence:
            continue
        missing = round(interval / cadence) - 1
        found.append({
            "after": days[k - 1], "after_amount": amounts[days[k - 1]],
            "before": days[k], "before_amount": amounts[days[k]], "cadence_days": cadence,
            "missing": missing,
            "expected": [days[k - 1] + timedelta(days=round(m * cadence))
                         for m in range(1, missing + 1)],
            "resumed": amounts[days[k]] >= RESUMED * amounts[days[k - 1]]})
    return found


def saved_payments(s, series_ids) -> dict[str, list]:
    """Yahoo ex-dates and amounts of each series id, in date order."""
    ids = sorted(series_ids)
    payments = defaultdict(list)
    for start in range(0, len(ids), GROUP):
        query = (select(LongPriceBar.cache_id, LongPriceBar.session_date, LongPriceBar.dividends)
                 .where(LongPriceBar.cache_id.in_(ids[start:start + GROUP]),
                        has_dividend(LongPriceBar))
                 .order_by(LongPriceBar.cache_id, LongPriceBar.session_date))
        for series_id, day, amount in s.execute(query):
            payments[series_id].append((day, amount))
    return payments


def _versions(s) -> dict[str, str]:
    """Each series row's version: the transaction that last wrote it. Whatever writes or deletes
    a series' bars also writes its row, in the same transaction."""
    version = cast(literal_column("long_price_series.xmin"), String)
    return dict(s.execute(select(LongPriceSeries.id, version)).tuples().all())


def series_gaps(s, series_ids) -> dict[str, list[dict]]:
    """``find_gaps`` of each series id that has any, kept until the series changes.

    The versions are read before the dividends: a write in between keeps new gaps under the
    old version, and the next read finds them again.
    """
    versions = _versions(s)
    for gone in set(list(_found)) - versions.keys():
        _found.pop(gone, None)
    kept = {series: _found.get(series) for series in series_ids}
    stale = [series for series, item in kept.items()
             if item is None or item[0] != versions.get(series)]
    payments = saved_payments(s, stale)
    for series in stale:
        kept[series] = (versions.get(series), find_gaps(payments.get(series, [])))
        if series in versions:
            _found[series] = kept[series]
    return {series: gaps for series, (_, gaps) in kept.items() if gaps}


def _supplemented(s, series, gaps) -> dict:
    """Counted supplement rows inside each gap, by the gap's earlier ex-date."""
    rows = list(s.scalars(select(DividendSupplement).where(
        DividendSupplement.symbol == series.symbol, DividendSupplement.enabled.is_(True))))
    states = judge(s, series, rows, saved_splits=splits(s, series.id))
    return {gap["after"]: sum(1 for row in rows if states[row.id]["state"] == USED
                              and gap["after"] < row.ex_date < gap["before"])
            for gap in gaps}


def _status(gap, supplemented, ranges):
    if supplemented >= gap["missing"]:
        return "supplemented"
    if any(all(start <= day <= end for day in gap["expected"]) for start, end in ranges):
        return "confirmed_none"
    return "suspected_missing" if gap["resumed"] else "possible_suspension"


def gap_list(s, symbols=None) -> list[dict]:
    """Every gap of every saved series (or of ``symbols``), suspected omissions first."""
    query = (select(LongPriceSeries, Security.name)
             .join(Security, Security.id == LongPriceSeries.security_id))
    if symbols is not None:
        query = query.where(LongPriceSeries.symbol.in_(symbols))
    series = {item.id: (item, name) for item, name in s.execute(query)}
    found = series_gaps(s, series)
    with_rows = set(s.scalars(select(DividendSupplement.symbol).distinct()))
    ranges = defaultdict(list)
    for symbol, start, end in s.execute(
            select(SupplementNone.symbol, SupplementNone.from_date, SupplementNone.to_date)
            .where(SupplementNone.kind == "dividends")):
        ranges[symbol].append((start, end))
    result = []
    for series_id, gaps in sorted(found.items()):
        item, name = series[series_id]
        counted = _supplemented(s, item, gaps) if item.symbol in with_rows else {}
        for gap in gaps:
            supplemented = counted.get(gap["after"], 0)
            result.append({**gap, "id": f"{item.symbol}:{gap['after'].isoformat()}",
                           "symbol": item.symbol, "name": name or item.symbol,
                           "active": item.active, "supplemented": supplemented,
                           "status": _status(gap, supplemented, ranges[item.symbol])})
    result.sort(key=lambda gap: gap["symbol"])
    result.sort(key=lambda gap: gap["after"], reverse=True)
    result.sort(key=lambda gap: ORDER.index(gap["status"]))
    return result


def summary(gaps) -> dict:
    """Gaps, expected payments and codes in all and per status."""
    def count(items):
        return {"gaps": len(items), "missing": sum(gap["missing"] for gap in items),
                "symbols": len({gap["symbol"] for gap in items})}

    return {**count(gaps), "by_status": {status: count([g for g in gaps if g["status"] == status])
                                         for status in ORDER}}


def report(s, symbols=None) -> dict:
    """The gaps and their summary, or only those of ``symbols`` in their compared form.

    With codes, ``filter`` lists them once each in the given order, and the ones without
    any gap; without, every gap is listed and ``filter`` is None.
    """
    codes = list(dict.fromkeys(key(code) for code in symbols or () if code.strip()))
    found = gap_list(s, set(codes) if codes else None)
    listed = {gap["symbol"] for gap in found}
    return {"summary": summary(found), "gaps": found,
            "filter": {"symbols": codes, "without_gaps": [c for c in codes if c not in listed]}
            if codes else None}
