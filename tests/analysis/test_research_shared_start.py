"""Where a comparison with a benchmark or sector reference starts.

Both sides start at their first opens, unless the reference's first open is missing or equals
its previous close (older index data repeats the previous close as the open): then both start at
the previous session's close. The stock's own change stays first open → last close. All prices
are synthetic and the expected values hand-computed: March 2024 runs from Friday 1 March to
Thursday 28 March (29 March was Good Friday); the session before is Thursday 29 February.
"""

from datetime import date, timedelta
from decimal import Decimal

from iirp.analysis.calendar import sessions
from iirp.analysis.research import LOOKBACK_DAYS, compute_research, period_ranges

PARAMS = {"kind": "interval", "historical_years": 1, "current_year": 2025,
          "start_mmdd": "03-01", "end_mmdd": "03-31"}
TODAY = date(2025, 6, 2)
PRIOR, FIRST, LAST = date(2024, 2, 29), date(2024, 3, 1), date(2024, 3, 28)


def bars(prior_close, first_open, last_close, *, start=date(2024, 2, 20)):
    """Daily bars from ``start`` through March 2024 at ``prior_close``, with the first open and
    the last close given; no bar before ``start``."""
    output = []
    for day in sessions(start, LAST):
        opening = first_open if day == FIRST else prior_close
        close = last_close if day == LAST else prior_close
        prices = [price for price in (opening, close) if price is not None]
        output.append({"date": str(day), "open": opening, "high": max(prices, key=Decimal),
                       "low": min(prices, key=Decimal), "close": close, "status": "VALID"})
    return output


STOCK = bars("100", "102", "110")


def ratio(last, first):
    return Decimal(last) / Decimal(first) - 1


def near(value, expected):
    """Equal to 20 decimal places (the engine keeps 34 significant digits)."""
    return round(Decimal(value), 20) == round(expected, 20)


def reference(symbol, prices):
    return {"symbol": symbol, "status": "available", "bars": prices}


def candle(stock=STOCK, benchmark=None, sector=None):
    result = compute_research(PARAMS, stock, today=TODAY,
                              benchmark=reference("^GSPC", benchmark) if benchmark else None,
                              sector=reference("XLK", sector) if sector else None)
    found = next(item for item in result["periods"][0]["years"] if item["year"] == 2024)
    assert found["status"] == "complete"
    assert (found["start_date"], found["end_date"]) == (str(FIRST), str(LAST))
    # The stock's own change is always first open → last close.
    assert near(found["change"], ratio("110", "102"))
    return found


def test_a_real_first_open_keeps_both_sides_on_their_first_opens():
    found = candle(benchmark=bars("200", "204", "210"))
    assert found["benchmark_basis"] == "open"
    assert (found["benchmark_open"], found["benchmark_close"]) == ("204", "210")
    assert near(found["benchmark_change"], ratio("210", "204"))
    assert near(found["excess"], ratio("110", "102") - ratio("210", "204"))


def test_a_first_open_equal_to_the_previous_close_starts_both_at_the_previous_close():
    found = candle(benchmark=bars("200", "200", "210"))
    assert (found["benchmark_basis"], found["benchmark_open"]) == ("previous_close", "200")
    # ^GSPC 200 → 210 = +5%; the stock from its previous close 100 → 110 = +10%.
    assert Decimal(found["benchmark_change"]) == Decimal("0.05")
    assert Decimal(found["excess"]) == Decimal("0.05")


def test_a_missing_first_open_starts_both_at_the_previous_close():
    found = candle(benchmark=bars("200", None, "210"))
    assert found["benchmark_basis"] == "previous_close"
    assert Decimal(found["benchmark_change"]) == Decimal("0.05")
    assert Decimal(found["excess"]) == Decimal("0.05")


def test_without_a_previous_close_the_first_opens_are_used():
    # The reference's data begins on the period's first day: nothing to compare its open with.
    found = candle(benchmark=bars("200", "200", "210", start=FIRST))
    assert (found["benchmark_basis"], found["benchmark_open"]) == ("open", "200")
    assert near(found["excess"], ratio("110", "102") - Decimal("0.05"))
    # Without a first open either there is no benchmark change and no excess.
    empty = candle(benchmark=bars("200", None, "210", start=FIRST))
    assert empty["benchmark_change"] is None and empty["excess"] is None


def test_a_stock_without_a_previous_close_has_no_excess_over_a_stale_open():
    found = candle(stock=bars("100", "102", "110", start=FIRST),
                   benchmark=bars("200", "200", "210"))
    assert found["benchmark_basis"] == "previous_close"
    assert Decimal(found["benchmark_change"]) == Decimal("0.05")
    assert found["excess"] is None


def test_the_benchmark_and_the_sector_each_follow_their_own_first_open():
    found = candle(benchmark=bars("200", "204", "210"), sector=bars("50", "50", "51"))
    assert (found["benchmark_basis"], found["sector_basis"]) == ("open", "previous_close")
    assert near(found["excess"], ratio("110", "102") - ratio("210", "204"))
    # XLK 50 → 51 = +2%; the stock +10% from its previous close.
    assert Decimal(found["sector_change"]) == Decimal("0.02")
    assert Decimal(found["sector_excess"]) == Decimal("0.08")


def test_the_statistics_count_the_shared_start_excess():
    result = compute_research(PARAMS, STOCK, today=TODAY,
                              benchmark=reference("^GSPC", bars("200", "200", "210")))
    stats = result["periods"][0]["stats"]
    assert (stats["paired_n"], stats["beat"]) == (1, 1)
    assert Decimal(stats["median_excess"]) == Decimal("0.05")


def test_the_bars_read_reach_back_before_each_period():
    ranges = period_ranges(PARAMS, TODAY)
    lookback = timedelta(days=LOOKBACK_DAYS)
    assert ranges == [(date(2024, 3, 1) - lookback, date(2024, 3, 31)),
                      (date(2025, 3, 1) - lookback, date(2025, 3, 31))]
    assert ranges[0][0] <= PRIOR
    monthly = period_ranges({"kind": "monthly", "historical_years": 1, "current_year": 2025}, TODAY)
    assert monthly == [(date(2024, 1, 1) - lookback, date(2024, 12, 31)),
                       (date(2025, 1, 1) - lookback, date(2025, 12, 31))]
