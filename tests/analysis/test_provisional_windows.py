"""Today's provisional bar in event windows and the sector rotation; when a page holds a view.

Same synthetic store and quote as ``test_provisional``: sessions through Wednesday 2026-10-28,
the clock in Thursday's session, the quote giving Thursday's open 150 and latest price 151.
"""

import json
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

from iirp.analysis import freshness, provisional, rotation
from iirp.analysis.calendar import ET, sessions
from iirp.analysis.event_windows import analyze_events, project_result, reaches
from iirp.db import session
from iirp.events import service as event_service
from iirp.market import cache, long_prices, stock_quotes
from iirp.models import Job, MarketQuote, Security
from sqlalchemy import select

from tests.analysis.test_provisional import (
    INTRADAY,
    TODAY,
    market_jobs,
    quote,
    save_today,
    saved_today,
)
from tests.analysis.test_seasonality import price, store
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

EVENTS = [{"ticker": "AAA", "date": "2026-10-29", "session": "during", "name": "today"},       # R today
          {"ticker": "AAA", "date": "2026-10-27", "session": "during", "name": "two ago"},     # R+2 today
          {"ticker": "AAA", "date": "2026-10-01", "session": "during", "name": "complete"}]


def close(day: date) -> Decimal:
    return price(sessions(date(2016, 1, 1), date(2026, 10, 28)).index(day), 19)


def near(value, expected) -> bool:
    return abs(Decimal(value) - expected) < Decimal("1e-20")


def clocked(monkeypatch, clock):
    from tests.clock import set_clock
    set_clock(monkeypatch, lambda: clock["at"])
    for module in (cache, freshness, stock_quotes, long_prices, event_service):
        monkeypatch.setattr(module, "now", lambda: clock["at"])


def event_analysis(monkeypatch, clock):
    from iirp.jobs import planner
    clocked(monkeypatch, clock)
    store("AAA", date(2016, 1, 1))
    created = event_service.create_set({"kind": "custom", "text": json.dumps({"events": EVENTS}), "title": None,
                                        "request_id": str(uuid.uuid4()), "analyze": True, "n": 2,
                                        "benchmark": None, "sector_benchmark": None})
    planner.plan_tick()
    return created["analysis"]["analysis_id"]


def rows(view):
    return {row["name"]: row for row in view["tickers"][0]["result"]["rows"]}


def test_event_windows_ending_today_use_its_provisional_bar_and_are_not_counted(monkeypatch):
    clock = {"at": INTRADAY}
    made = event_analysis(monkeypatch, clock)
    saved = event_service.get_analysis(made)
    assert saved["today"]["status"] == "excluded" and rows(saved)["today"]["windows"]["reaction"]["status"] == "pending"
    assert event_service.today_analysis(made)["today"]["status"] == "waiting"
    assert market_jobs() == ["market_stock_quotes"]
    with session() as s, s.begin():
        s.execute(Job.__table__.update().values(status="SUCCEEDED"))
    quote("AAA", INTRADAY)
    view = event_service.today_analysis(made)
    assert view["today"]["status"] == "included" and view["today"]["state"] == "intraday"
    shown = rows(view)
    reaction, gap = shown["today"]["windows"]["reaction"], shown["today"]["windows"]["gap"]
    assert reaction["status"] == gap["status"] == "provisional"
    assert near(reaction["value"], Decimal(151) / close(date(2026, 10, 28)) - 1)
    assert near(gap["value"], Decimal(150) / close(date(2026, 10, 28)) - 1)
    assert shown["today"]["windows"]["after"]["status"] == "pending"
    assert shown["today"]["reaction_candle"]["provisional"]
    after = shown["two ago"]["windows"]["after"]
    assert after["status"] == "provisional" and after["end_date"] == "2026-10-29"
    assert near(after["value"], Decimal(151) / close(date(2026, 10, 27)) - 1)
    assert shown["two ago"]["path"][-1]["provisional"]
    # Shown, never counted: the statistics are those of the complete windows only.
    summary = view["tickers"][0]["result"]["summary"]
    assert summary["reaction"]["n"] == 2 and summary["after"]["n"] == 1
    assert summary == saved["tickers"][0]["result"]["summary"]
    assert shown["complete"] == rows(saved)["complete"]
    assert saved_today() == 0
    # Once the daily bar is saved, the page fetches again; no provisional line.
    clock["at"] = datetime(2026, 10, 29, 20, tzinfo=ET)
    assert not event_service.get_analysis(made)["freshness"]["superseded"]
    save_today("AAA", clock["at"])
    evening = event_service.get_analysis(made)
    assert evening["freshness"]["superseded"] and evening["today"]["status"] == "none"


def test_opening_a_replaced_event_analysis_again_shows_its_replacement(monkeypatch):
    from iirp.jobs import planner
    clock = {"at": INTRADAY}
    made = event_analysis(monkeypatch, clock)
    clock["at"] = datetime(2026, 10, 29, 20, tzinfo=ET)
    save_today("AAA", clock["at"])
    first = event_service.refresh_analysis(made)
    assert first["id"] != made and first["event_kind"] == "custom"
    # Another tab or a saved link refreshes the old id while the replacement runs, then after.
    assert event_service.refresh_analysis(made)["id"] == first["id"]
    planner.plan_tick()
    again = event_service.refresh_analysis(made)
    assert again["id"] == first["id"] and again["cutoff_date"] == "2026-10-29"
    assert not again["freshness"]["superseded"]


def test_an_event_analysis_without_a_window_reaching_today_stays_as_it_is():
    events = [{"date": "2026-09-01", "session": "during"}, {"date": "2026-10-23", "session": "after_close"}]
    # R = 10-26 and R+2 = 10-28: nothing after Wednesday.
    assert not reaches(events, 2, date(2026, 10, 28), TODAY)
    assert reaches(events, 3, date(2026, 10, 28), TODAY)
    # Earnings also show ten sessions either side of publication.
    assert reaches(events[:1], 2, date(2026, 9, 10), date(2026, 9, 15), earnings=True)


def test_a_provisional_reaction_is_left_out_of_ranks_and_the_direction_filter():
    bars = [{"date": str(day), "open": "100", "high": "101", "low": "99", "close": str(100 + index),
             "status": "VALID"} for index, day in enumerate(sessions(date(2026, 10, 1), TODAY))]
    result = analyze_events([{"ticker": "AAA", "date": "2026-10-29", "session": "during", "name": "x"},
                             {"ticker": "AAA", "date": "2026-10-15", "session": "during", "name": "y"}],
                            bars, n=2, cutoff=TODAY, provisional=TODAY)
    projected = project_result(result, direction="up")
    assert [row["name"] for row in projected["rows"]] == ["y"]
    every = project_result(result)
    assert {row["name"]: row["ranks"].get("reaction_desc") for row in every["rows"]} == {"x": None, "y": 1}


def etfs(*symbols):
    for symbol in symbols:
        store(symbol, date(2016, 1, 1))
        with session() as s, s.begin():
            s.scalar(select(Security).where(Security.symbol == symbol)).instrument = "ETF"


def test_the_rotation_includes_today_in_the_current_year_only(monkeypatch):
    rows_ = [{"id": "tech", "etf": "XLK"}, {"id": "energy", "etf": "XLE"}]
    monkeypatch.setattr(rotation, "chart_rows", lambda level: rows_)
    etfs("XLK", "XLE")
    quote("XLK", INTRADAY)
    with session() as s, s.begin():
        snapshots = {symbol: provisional.snapshot(s, symbol, INTRADAY)
                     for symbol in ("XLK", "XLE", "^GSPC")}
        plain = rotation.read_rotation(s, at=INTRADAY)
        partial = rotation.read_rotation(s, at=INTRADAY, snapshots=snapshots, jobs=[])
    # XLE has no quote: the current year would compare XLK through today with XLE through
    # Wednesday, so today waits for every ETF.
    assert partial["today"]["status"] == "unavailable" and partial["today"]["reason"] == "no_quote"
    assert partial["cutoff_date"] == "2026-10-28"
    quote("XLE", INTRADAY)
    with session() as s, s.begin():
        snapshots = {symbol: provisional.snapshot(s, symbol, INTRADAY)
                     for symbol in ("XLK", "XLE", "^GSPC")}
        view = rotation.read_rotation(s, at=INTRADAY, snapshots=snapshots, jobs=[])
    assert plain["today"]["status"] == "excluded" and plain["cutoff_date"] == "2026-10-28"
    assert view["today"]["status"] == "included" and view["cutoff_date"] == "2026-10-29"
    detail = {row["etf"]: row for row in view["detail"]["rows"]}
    assert {etf: row["years"][-1]["end_date"] for etf, row in detail.items()} == \
        {"XLK": "2026-10-29", "XLE": "2026-10-29"}
    # The ranks and counts of the complete past years do not change.
    before = {row["etf"]: row for row in plain["detail"]["rows"]}
    for etf in ("XLK", "XLE"):
        assert (detail[etf]["rank"], detail[etf]["stats"], detail[etf]["top"]) == \
            (before[etf]["rank"], before[etf]["stats"], before[etf]["top"])
    assert [period["cells"] for period in view["periods"]] == [period["cells"] for period in plain["periods"]]


def test_the_rotation_leaves_today_out_on_the_day_one_of_its_etfs_splits(monkeypatch):
    monkeypatch.setattr(rotation, "chart_rows",
                        lambda level: [{"id": "tech", "etf": "XLK"}, {"id": "energy", "etf": "XLE"}])
    etfs("XLK", "XLE")
    quote("XLK", INTRADAY)
    # XLE split 1-for-10 this morning: its quote is ten times the saved bars.
    last = close(date(2026, 10, 28))
    quote("XLE", INTRADAY, opening="1500", price_="1510", high="1520", low="1490",
          previous=str(last * 10))
    with session() as s, s.begin():
        snapshots = {symbol: provisional.snapshot(s, symbol, INTRADAY)
                     for symbol in ("XLK", "XLE", "^GSPC")}
        view = rotation.read_rotation(s, at=INTRADAY, snapshots=snapshots, jobs=[])
    assert view["today"]["status"] == "unavailable" and view["today"]["reason"] == "gap"
    assert view["cutoff_date"] == "2026-10-28"


def test_a_code_without_a_long_term_series_counts_from_the_settle_time():
    store("^GSPC", date(2016, 1, 1))
    with session() as s, s.begin():
        s.add(Security(symbol="ZZZ", instrument="EQUITY", calendar="XNYS", status="VERIFIED"))
    params = {"kind": "monthly", "tickers": ["ZZZ"], "benchmark": "^GSPC", "cutoff_date": "2026-10-28"}
    with session() as s:
        # Before the settle time the session is not final yet.
        assert not freshness.superseded(s, params, datetime(2026, 10, 29, 16, 30, tzinfo=ET))
        evening = datetime(2026, 10, 29, 20, tzinfo=ET)
        # The long-term benchmark does not hold Thursday yet.
        assert not freshness.superseded(s, params, evening)
    save_today("^GSPC", INTRADAY)
    with session() as s:
        assert freshness.superseded(s, params, evening)


def test_a_view_is_held_only_while_its_snapshots_are_recent_and_waits_follow_retries():
    block = provisional.idle(INTRADAY, ["2026-10-28"])
    fetched = INTRADAY - timedelta(seconds=30)
    provisional.include(block, INTRADAY, [{"quoted_at": (INTRADAY - timedelta(minutes=5)).isoformat(),
                                           "fetched": fetched.isoformat()}])
    # Twice cache_seconds (120) after the fetch, not after the last trade.
    assert datetime.fromisoformat(block["hold_until"]) == fetched + timedelta(seconds=240)
    with session() as s, s.begin():
        jobs = [Job(kind="market_stock_quotes", title="q", target={}, idempotency_key=str(n), status=status,
                    available_at=INTRADAY + timedelta(seconds=seconds))
                for n, (status, seconds) in enumerate([("RETRY_WAIT", 40), ("RETRY_WAIT", 500), ("QUEUED", 0)])]
        s.add_all(jobs)
        s.flush()
        assert provisional.poll_seconds(s, [jobs[0].id], INTRADAY) == 40
        assert provisional.poll_seconds(s, [jobs[1].id], INTRADAY) == 120
        assert provisional.poll_seconds(s, [jobs[0].id, jobs[2].id], INTRADAY) == 3
        assert provisional.poll_seconds(s, [], INTRADAY) == 120


def test_a_research_view_with_today_says_until_when_it_may_be_held(monkeypatch):
    from iirp.analysis import requests

    from tests.analysis.test_provisional import research
    made = research(monkeypatch, {"at": INTRADAY})
    quote("AAA", INTRADAY)
    view = requests.today_view(made)
    assert view["today"]["status"] == "included"
    with session() as s:
        fetched = s.get(MarketQuote, "AAA").fetched_at
    assert datetime.fromisoformat(view["today"]["hold_until"]) == fetched + timedelta(seconds=240)
