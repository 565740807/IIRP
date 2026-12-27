"""Insider facts in today's shares.

A Form 4 states its prices and share counts in the shares of its trade day, filed before or
after a later split alike. The saved daily bars are split-adjusted, so after a split a filed
price and the chart differ by the split ratio. Every read that shows or checks a trade puts
it in today's shares: prices are divided, and share counts multiplied, by the splits saved
after the trade day (``iirp.market.splits``); amounts do not change. A split on the trade day
itself is already in that day's prices. The filed values stay beside the adjusted ones
(``split``). A trade before its code's saved bars, or of a code without saved bars, is kept
as filed: a split there is not known.
"""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from iirp.insider.typed import decimal_value
from iirp.market.split_reads import saved_splits
from iirp.market.splits import as_shares

# The fields of a history, feed or detail row, the filed price and share count first.
PRICES = ("price", "price_per_share", "price_range_low", "price_range_high", "exercise_price")
SHARES = ("shares", "shares_after", "shares_before", "underlying_shares")
STEP = Decimal("0.000001")


def plain(value: Decimal) -> str:
    """A number without exponent or trailing zeros."""
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _scaled(value, factor: Decimal, *, divide=False):
    number = decimal_value(value)
    if number is None:
        return value
    result = (number / factor if divide else number * factor).quantize(STEP, ROUND_HALF_UP)
    return plain(result) if isinstance(value, str) else result


def _day(value):
    return date.fromisoformat(value[:10]) if isinstance(value, str) else value


def adjust(rows, splits, *, symbol, day, prices=PRICES, shares=SHARES) -> list:
    """Put each row's ``prices`` and ``shares`` fields in today's shares, in place, and note
    the filed values and the splits since under ``split``. ``splits`` is
    ``saved_splits``' answer; ``symbol`` and ``day`` read a row's code and trade day."""
    for row in rows:
        if "split" in row:
            continue  # already in today's shares
        saved, traded = splits.get(symbol(row)), _day(day(row))
        factor = saved.factor(traded) if saved is not None and traded is not None else None
        if factor is None or factor == 1:
            continue
        filed = {key: row.get(key) for key in (*prices, *shares)}
        row["split"] = {
            "factor": plain(factor),
            "events": [_event(split_day, ratio) for split_day, ratio in saved.after(traded)],
            "reported_price": _text(filed[prices[0]]),
            "reported_shares": _text(filed[shares[0]]),
            "reported_shares_after": _text(filed.get("shares_after")),
        }
        for key in (key for key in prices if key in row):
            row[key] = _scaled(filed[key], factor, divide=True)
        for key in (key for key in shares if key in row):
            row[key] = _scaled(filed[key], factor)
    return rows


def _event(day, ratio):
    shares = as_shares(ratio)
    return {"date": day.isoformat(), "ratio": plain(ratio),
            "new": shares[0] if shares else None, "old": shares[1] if shares else None}


def _text(value):
    number = decimal_value(value)
    return None if number is None else plain(number)


def in_today_shares(s, rows, *, symbol, day="transaction_date", prices=PRICES,
                    shares=SHARES) -> list:
    """``adjust`` with the splits saved for the rows' codes. ``symbol`` reads a row's provider
    code; ``day`` names its trade day field."""
    if not rows:
        return rows
    splits = saved_splits(s, {symbol(row) for row in rows})
    return adjust(rows, splits, symbol=symbol, day=lambda row: row.get(day), prices=prices,
                  shares=shares)
