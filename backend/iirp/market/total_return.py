"""Price and total return from the long-term daily history, cash dividends included.

Saved bars are split-adjusted (Yahoo's close, never its dividend-adjusted ``adj_close``)
and record each cash dividend on its ex-date in the same split-adjusted units (NVDA's
$0.04 before its 10-for-1 split is saved as 0.004). A total return reinvests each
dividend at the close of its ex-date: one session grows a holding by
(close + dividend) / previous close, the price alone by close / previous close.
Bought at a session's close, a holder does not receive that session's dividend.

Only saved valid bars are read; nothing is fetched. A session missing from the saved
bars (``details.missing_dates`` of the series) is spanned by the next saved close, and a
dividend on that day is not counted. A stopped series (watched only, then unwatched) is
not read. Supplement dividends pasted from checked AI answers fill dates Yahoo lacks
(``iirp.market.dividends``).
"""
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from iirp.market.dividends import SUPPLEMENT, cash_dividends
from iirp.models import LongPriceBar, LongPriceSeries

ONE = Decimal(1)


def key(symbol: str) -> str:
    """The compared form of a code: upper case, "." read as "-"."""
    return symbol.strip().upper().replace(".", "-")


def growth(s, symbols, start: date, end: date) -> dict[str, list[dict]]:
    """Each code's saved sessions from ``start`` to ``end``, with cumulative growth.

    A row is ``{"date", "close", "dividend", "dividend_source", "price", "total"}``:
    ``price`` and ``total`` are the growth of 1 held from the first returned session's
    close (1 on that session), without and with dividends. Dividends are read through
    ``iirp.market.dividends.cash_dividends``; ``dividend_source`` is ``yahoo``,
    ``supplement`` (then ``supplement`` also holds the row's id, source, link and
    uncertain flag) or None without a dividend. Codes without an active long-term series
    or without bars in the range are left out; callers compare the first and last dates
    with the range they asked for (a stock listed or delisted inside it has fewer).
    """
    wanted = {key(symbol) for symbol in symbols}
    found = s.scalars(
        select(LongPriceSeries)
        .where(LongPriceSeries.symbol.in_(wanted), LongPriceSeries.active.is_(True))
        .order_by(LongPriceSeries.symbol))
    result: dict[str, list[dict]] = {}
    for item in found.all():
        dividends = cash_dividends(s, item, start, end)
        bars = s.execute(
            select(LongPriceBar.session_date, LongPriceBar.close)
            .where(LongPriceBar.cache_id == item.id, LongPriceBar.status == "VALID",
                   LongPriceBar.close > 0, LongPriceBar.session_date.between(start, end))
            .order_by(LongPriceBar.session_date))
        series: list[dict] = []
        for day, close in bars:
            paid = dividends.get(day)
            dividend = paid["amount"] if paid else Decimal(0)
            if series:
                previous = series[-1]
                price = previous["price"] * close / previous["close"]
                total = previous["total"] * (close + dividend) / previous["close"]
            else:
                price = total = ONE
            row = {"date": day, "close": close, "dividend": dividend,
                   "dividend_source": paid["source"] if paid else None,
                   "price": price, "total": total}
            if paid and paid["source"] == SUPPLEMENT:
                saved = paid["row"]
                row["supplement"] = {"id": saved.id, "source": saved.source, "url": saved.url,
                                     "uncertain": saved.uncertain}
            series.append(row)
        if series:
            result[item.symbol] = series
    return result


def total_return(s, symbol: str, start: date, end: date) -> dict | None:
    """Price and total return of one code from the close of its first saved session in
    the range to the close of its last, or None with fewer than two sessions.

    ``supplemented`` lists the supplement dividends counted (date, split-adjusted
    amount and the row's id, source, link and uncertain flag)."""
    series = growth(s, [symbol], start, end).get(key(symbol), [])
    if len(series) < 2:
        return None
    first, last = series[0], series[-1]
    return {"symbol": key(symbol), "start": first["date"], "end": last["date"],
            "sessions": len(series), "price_return": last["price"] - ONE,
            "total_return": last["total"] - ONE,
            "dividends": sum((row["dividend"] for row in series[1:]), Decimal(0)),
            "supplemented": [{"date": row["date"], "amount": row["dividend"], **row["supplement"]}
                             for row in series[1:] if row["dividend_source"] == SUPPLEMENT]}
