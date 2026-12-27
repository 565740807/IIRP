"""Total return from saved split-adjusted closes and ex-date dividends, on isolated PG."""
from datetime import date
from decimal import Decimal

from iirp.db import session
from iirp.market.total_return import growth, total_return
from iirp.models import LongPriceBar, LongPriceSeries

from tests.market.test_market_lifecycle import (  # noqa: F401
    clean_market,
    market_database,
)
from tests.market.test_market_lifecycle import (
    security_id as security_id,
)

DAYS = [date(2026, 10, 5), date(2026, 10, 6), date(2026, 10, 7), date(2026, 10, 8)]


def saved(s, security_id, bars, *, active=True):
    row = LongPriceSeries(symbol="SYNTH", security_id=security_id, retain_from=DAYS[0],
                          active=active)
    s.add(row)
    s.flush()
    for day, (close, dividend, status) in zip(DAYS, bars, strict=True):
        value = Decimal(close)
        s.add(LongPriceBar(cache_id=row.id, session_date=day, open=value, high=value, low=value,
                           close=value, volume=1, dividends=Decimal(dividend), splits=0,
                           status=status))
    s.flush()
    return row


def test_dividends_are_reinvested_at_the_ex_date_close(security_id):
    with session() as s, s.begin():
        saved(s, security_id, [("100", "0.5", "VALID"), ("101", "1", "VALID"),
                               ("50", "0", "NEEDS_REVIEW"), ("102", "0", "VALID")])
        rows = growth(s, ["synth"], DAYS[0], DAYS[3])["SYNTH"]
        # The first session's dividend went to the seller; the unchecked bar is skipped.
        assert [row["date"] for row in rows] == [DAYS[0], DAYS[1], DAYS[3]]
        assert rows[-1]["price"] == Decimal("1.02")
        assert rows[-1]["total"] == Decimal("102") / 100 * Decimal("102") / 101
        result = total_return(s, "SYNTH", DAYS[0], DAYS[3])
        assert result["dividends"] == 1 and result["sessions"] == 3
        assert result["total_return"] > result["price_return"] == Decimal("0.02")
        assert total_return(s, "SYNTH", DAYS[3], DAYS[3]) is None
        assert growth(s, ["OTHER"], DAYS[0], DAYS[3]) == {}


def test_a_stopped_series_is_not_read(security_id):
    with session() as s, s.begin():
        saved(s, security_id, [("100", "0", "VALID")] * 4, active=False)
        assert total_return(s, "SYNTH", DAYS[0], DAYS[3]) is None
