"""A stock's past earnings releases, from the saved 8-K filings and Yahoo dates alone."""
from datetime import date, datetime, timezone

import pytest
from iirp.analysis.calendar import next_session, sessions
from iirp.db import session
from iirp.events.past import _releases, _results, past_earnings
from iirp.models import EarningsSource, LongPriceBar, LongPriceSeries, MarketQuote, Security
from iirp.sec.clock import ET

from tests.events.test_earnings_dates import filing
from tests.jobs.test_lifecycle import (  # noqa: F401
    clean_lifecycle,
    lifecycle_client,
    lifecycle_database,
)
from tests.test_watchlist_marks import saved_earnings

AT = datetime(2026, 12, 15, 18, tzinfo=timezone.utc)


def record(day, session="after_close"):
    return {"date": day, "session": session, "announced_at": f"{day}T16:05:00-05:00",
            "source_url": f"https://www.sec.gov/{day}"}


def yahoo(day, actual=None, estimate=None):
    return {"date": day, "announced_at": f"{day}T16:00:00-05:00", "session": "after_close",
            "earnings": {"eps_actual": actual, "eps_estimate": estimate}}


def test_a_yahoo_release_joins_the_filing_a_session_away_and_else_stands_alone():
    rows = _releases([record("2026-04-24"), record("2026-07-23", "unknown")],
                     {"2026-04-27": yahoo("2026-04-27", 1.2, 1.0), "2026-07-23": yahoo("2026-07-23", 2.0),
                      "2026-10-22": yahoo("2026-10-22", 3.0)})
    assert [(row["date"], row["earnings"].get("eps_actual"), row["session"], bool(row["url"])) for row in rows] == [
        ("2026-04-24", 1.2, "after_close", True), ("2026-07-23", 2.0, "after_close", True),
        ("2026-10-22", 3.0, "after_close", False)]


@pytest.mark.parametrize("days,eps,coming,kept", [
    # Delivery figures three weeks before the results: the later filing is the results.
    (["2026-07-02", "2026-07-22"], {}, None, ["2026-07-22"]),
    # A restated year filed after them carries no figure.
    (["2026-07-22", "2026-08-20"], {"2026-07-22": 1.0}, None, ["2026-07-22"]),
    # Two quarters are never one run.
    (["2026-04-22", "2026-07-22"], {}, None, ["2026-04-22", "2026-07-22"]),
    # Close before the coming release: no results yet, unless it carries a figure.
    (["2026-07-22", "2026-10-02"], {}, date(2026, 10, 21), ["2026-07-22"]),
    (["2026-07-22", "2026-10-02"], {"2026-10-02": 1.0}, date(2026, 10, 21), ["2026-07-22", "2026-10-02"]),
])
def test_one_release_stands_for_each_quarters_results(days, eps, coming, kept):
    rows = [{**record(day), "earnings": {"eps_actual": eps[day]} if day in eps else {}} for day in days]
    assert [row["date"] for row in _results(rows, coming)] == kept


def stored(s, code, filings, records, closes):
    """The code's saved filing list and Yahoo dates, and its long-term daily closes."""
    fetched = datetime(2026, 12, 14, tzinfo=timezone.utc)
    s.add(EarningsSource(symbol=code, provider="sec_page", key="recent", fetched_at=fetched, data={
        "rows": [filing(day, clock, accessionNumber=f"0000000001-26-{number:06d}",
                        url=f"https://www.sec.gov/{day}")
                 for number, (day, clock) in enumerate(filings)], "fiscalYearEnd": "1231"}))
    if records:
        s.add(EarningsSource(symbol=code, provider="yahoo", key="dates", fetched_at=fetched,
                             data={"records": records}))
    security = Security(symbol=code, name=code)
    s.add(security)
    s.flush()
    series = LongPriceSeries(security_id=security.id, symbol=code, active=True, fetched_at=fetched,
                             retain_from=min(closes), start_date=min(closes), end_date=max(closes),
                             complete_through=max(closes), details={})
    s.add(series)
    s.flush()
    s.add_all([LongPriceBar(cache_id=series.id, session_date=day, open=close, high=close, low=close,
                            close=close, volume=1000, status="VALID") for day, close in closes.items()])


def test_the_move_is_the_reaction_days_and_missing_facts_stay_empty(lifecycle_client):  # noqa: F811
    days = sessions(date(2025, 12, 1), date(2026, 12, 14))
    closes = dict.fromkeys(days, 100)
    # After the close: the next session moves. Before the open: the same one does.
    closes[next_session(date(2026, 1, 29), inclusive=False)] = 110
    closes[date(2026, 4, 28)] = 95
    closes[next_session(date(2026, 7, 28), inclusive=False)] = 103
    closes[next_session(date(2026, 10, 27), inclusive=False)] = 98
    with session() as s, s.begin():
        stored(s, "PAST", [("2026-01-29", "16:05:00"), ("2026-04-28", "07:00:00"),
                           ("2026-07-28", "16:05:00"), ("2026-10-27", "16:05:00")], [
            {"announced_at": "2026-01-29T16:00:00-05:00", "earnings": {"eps_actual": 1.1, "eps_estimate": 1.0}},
            {"announced_at": "2026-04-28T07:00:00-04:00", "earnings": {"eps_actual": 0.8, "eps_estimate": 1.0}},
            # The next release has a date and an estimate, but is still to come.
            {"announced_at": "2027-01-28T16:00:00-05:00", "earnings": {"eps_actual": None, "eps_estimate": 1.4}},
        ], closes)
    with session() as s:
        found = past_earnings(s, "past", at=AT)
    assert [(row["day"], row["session"], str(row["reaction_day"]), row["change"], row["surprise"])
            for row in found["items"]] == [
        ("2026-10-27", "post", "2026-10-28", "-0.02", None), ("2026-07-28", "post", "2026-07-29", "0.03", None),
        ("2026-04-28", "pre", "2026-04-28", "-0.05", "miss"), ("2026-01-29", "post", "2026-01-30", "0.1", "beat")]
    assert [(row["eps_actual"], row["eps_estimate"]) for row in found["items"]] == [
        (None, None), (None, None), (0.8, 1.0), (1.1, 1.0)]
    assert (found["moves"], float(found["typical_move"])) == (4, 0.04)
    assert found["items"][0]["source_url"] == "https://www.sec.gov/2026-10-27"
    body = lifecycle_client.get("/api/v1/market/PAST/past-earnings").json()
    assert body["symbol"] == "PAST" and len(body["items"]) == 4


def test_a_release_without_closes_has_no_move_and_few_moves_no_typical_size(lifecycle_client):  # noqa: F811
    soon = datetime(2027, 1, 14, 16, 5, tzinfo=ET)
    days = sessions(date(2026, 7, 1), date(2026, 12, 14))
    with session() as s, s.begin():
        stored(s, "FEW.B", [("2026-04-28", "16:05:00"), ("2026-07-28", "16:05:00"), ("2026-12-10", "16:05:00")],
               None, dict.fromkeys(days, 50))
        s.add(MarketQuote(symbol="FEW-B", fetched_at=AT, data=saved_earnings(soon, soon, soon)))
    with session() as s:
        found = past_earnings(s, "FEW-B", at=AT)
    # The December filing comes within 45 days of the coming release: no results yet.
    assert [(row["day"], row["change"] and float(row["change"])) for row in found["items"]] == [
        ("2026-07-28", 0.0), ("2026-04-28", None)]
    assert (found["moves"], found["typical_move"]) == (1, None)


def test_a_stock_without_records_has_no_releases(lifecycle_client):  # noqa: F811
    assert lifecycle_client.get("/api/v1/market/NONE/past-earnings").json() == {
        "symbol": "NONE", "items": [], "typical_move": None, "moves": 0}
