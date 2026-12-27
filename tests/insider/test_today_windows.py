"""Insider trade windows ending on today's session use its provisional close; nothing is saved.

The long-term store holds synthetic sessions through Wednesday 2026-10-28; the clock is
Thursday's session. The quote snapshot gives Thursday's open 150 and latest price 151.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal

from iirp.analysis import insider_windows, provisional
from iirp.analysis.calendar import ET, last_completed_session, sessions
from iirp.analysis.transaction_windows import transaction_price_context
from iirp.db import session
from iirp.insider import transactions
from iirp.market import cache
from iirp.models import LongPriceBar, LongPriceSeries, MarketQuote, PriceCacheBar
from sqlalchemy import func, select

from tests.analysis.test_seasonality import price, store
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

INTRADAY = datetime(2026, 10, 29, 14, tzinfo=ET)
TODAY = date(2026, 10, 29)
ITEMS = [{"ticker": "AAA", "date": "2026-10-22"},   # t+5 is today
         {"ticker": "AAA", "date": "2026-10-29"},   # today: its before window ends today
         {"ticker": "AAA", "date": "2026-10-01"}]   # complete


def close(day: date) -> Decimal:
    return price(sessions(date(2016, 1, 1), date(2026, 10, 28)).index(day), 19)


def near(value, expected) -> bool:
    return abs(Decimal(value) - expected) < Decimal("1e-20")


def quote(at, fetched=None):
    with session() as s, s.begin():
        s.merge(MarketQuote(symbol="AAA", fetched_at=fetched or at - timedelta(seconds=30), data={
            "quote_kind": "stock_snapshot", "regular_value": "151", "previous_close": "140",
            "regular_time": (at - timedelta(minutes=1)).isoformat(), "day_open": "150",
            "day_high": "152", "day_low": "149"}))


INTERVAL = timedelta(seconds=provisional.config()["cache_seconds"])


def held(block):
    return datetime.fromisoformat(block["hold_until"])


def windows(monkeypatch, at, include_today=True):
    for module in (insider_windows, cache):
        monkeypatch.setattr(module, "now", lambda: at)
    monkeypatch.setattr(insider_windows, "completed_through",
                        lambda today=None, calendar="XNYS": last_completed_session(at, calendar))
    with session() as s:
        result = insider_windows.trade_windows(s, [dict(item) for item in ITEMS], 5,
                                               include_today=include_today)
    return result, {item["date"]: item for item in result["items"]}


def test_a_window_ending_today_uses_the_provisional_close(monkeypatch):
    store("AAA", date(2016, 1, 1))
    quote(INTRADAY)
    result, rows = windows(monkeypatch, INTRADAY)
    assert result["today"]["status"] == "included" and result["today"]["state"] == "intraday"
    assert result["quote_symbols"] == ["AAA"]
    # The page keeps this read while the next quote is on its way, until twice the interval.
    assert held(result["today"]) == INTRADAY - timedelta(seconds=30) + 2 * INTERVAL
    after = rows["2026-10-22"]["after"]
    assert after["status"] == "provisional"
    assert near(after["value"], Decimal(151) / close(date(2026, 10, 22)) - 1)
    before = rows["2026-10-29"]["before"]
    assert before["status"] == "provisional"
    assert near(before["value"], Decimal(151) / close(date(2026, 10, 22)) - 1)
    assert rows["2026-10-29"]["after"]["status"] == "pending"
    assert rows["2026-10-01"]["after"]["status"] == "available"
    with session() as s:
        assert sum(s.scalar(select(func.count()).select_from(model)
                            .where(model.session_date == TODAY))
                   for model in (LongPriceBar, PriceCacheBar)) == 0


def test_without_a_usable_quote_or_switched_off_the_window_waits_for_the_close(monkeypatch):
    store("AAA", date(2016, 1, 1))
    off, rows = windows(monkeypatch, INTRADAY, include_today=False)
    assert off["today"]["status"] == "excluded"
    assert rows["2026-10-22"]["after"]["status"] == "intraday"
    quote(INTRADAY, fetched=INTRADAY - timedelta(minutes=10))
    stale, rows = windows(monkeypatch, INTRADAY)
    assert stale["today"]["status"] == "unavailable" and stale["today"]["reason"] == "stale"
    assert rows["2026-10-22"]["after"]["status"] == "intraday"


def test_before_the_open_no_ticker_joins_the_quote_request(monkeypatch):
    store("AAA", date(2016, 1, 1))
    morning = datetime(2026, 10, 29, 8, tzinfo=ET)
    result, _ = windows(monkeypatch, morning)
    assert result["quote_symbols"] == [] and result["today"]["status"] == "none"


def test_a_transaction_with_today_says_until_when_it_may_be_held(monkeypatch):
    days = sessions(date(2026, 9, 1), date(2026, 10, 28))
    bars = [{"date": str(day), "open": "140", "high": "141", "low": "139", "close": "140",
             "status": "VALID"} for day in days]
    monkeypatch.setattr(transactions, "now", lambda: INTRADAY)
    quote(INTRADAY)
    with session() as s:
        block = transactions._with_today(s, "AAA", bars, True)
    assert block["status"] == "included" and block["bars"][-1]["date"] == str(TODAY)
    assert held(block) == INTRADAY - timedelta(seconds=30) + 2 * INTERVAL
    quote(INTRADAY, fetched=INTRADAY - timedelta(minutes=10))
    with session() as s:
        stale = transactions._with_today(s, "AAA", bars, True)
    assert stale["status"] == "unavailable" and stale["reason"] == "stale" and "bars" not in stale


def test_once_the_daily_bar_is_saved_the_window_is_complete(monkeypatch):
    store("AAA", date(2016, 1, 1))
    evening = datetime(2026, 10, 29, 20, tzinfo=ET)
    quote(datetime(2026, 10, 29, 16, 1, tzinfo=ET))
    with session() as s, s.begin():
        series = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "AAA"))
        s.add(LongPriceBar(cache_id=series.id, session_date=TODAY, open=150, high=152, low=149,
                           close=151, status="VALID"))
        series.end_date = series.complete_through = TODAY
    result, rows = windows(monkeypatch, evening)
    assert result["today"]["status"] == "none" and result["quote_symbols"] == []
    assert rows["2026-10-22"]["after"]["status"] == "available"


def test_a_transaction_marks_the_values_ending_today():
    days = sessions(date(2026, 9, 1), TODAY)
    bars = [{"date": str(day), "open": "100", "high": "101", "low": "99", "close": str(100 + index),
             "status": "VALID"} for index, day in enumerate(days)]
    context = transaction_price_context(bars, "2026-10-22", "2026-10-22T18:30:00-04:00", n=5,
                                        provisional=True)
    trade = context["transaction"]
    assert context["cutoff_date"] == str(TODAY)
    assert trade["after_date"] == str(TODAY) and trade["after_status"] == "provisional"
    assert trade["day_5_status"] == "provisional" and trade["day_1_status"] == "available"
    assert trade["before_status"] == "available"
