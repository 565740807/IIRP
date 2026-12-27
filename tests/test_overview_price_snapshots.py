"""Watched companies' price windows and seasonality read ahead: equal to a read, finished with
today's quote on request, stale after a daily update, used only for the page's own request.

The long-term store holds synthetic sessions (``tests.analysis.test_seasonality.store``).
"""

import json
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from iirp import overview_snapshots as snapshots
from iirp.analysis import insider_windows, provisional, seasonality
from iirp.analysis.calendar import ET, last_completed_session, sessions
from iirp.analysis.dependencies import research_ranges
from iirp.analysis.research import compute_research
from iirp.api.app import app
from iirp.db import session
from iirp.insider import entities
from iirp.jobs.queue import claim
from iirp.market import cache
from iirp.market.cache import price_bars
from iirp.models import (
    LongPriceBar,
    LongPriceSeries,
    OverviewSnapshot,
    Security,
    WatchlistItem,
    now,
)
from sqlalchemy import delete, select

from tests.analysis.test_provisional import quote
from tests.analysis.test_seasonality import price, store
from tests.insider.test_overview import seed
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

COMPANY = "0000000100"
LAST = date(2026, 10, 28)
INTRADAY = datetime(2026, 10, 29, 14, tzinfo=ET)


@pytest.fixture
def watched(monkeypatch):
    # The synthetic filings have no source rows to page, so the history lists no trades; the
    # page's windows request is that of the one trade (``window_query`` is tested on its own).
    monkeypatch.setattr(entities, "_immutable_rows", lambda s, references: [])
    monkeypatch.setattr(snapshots, "window_query",
                        lambda pages, n: {"items": f"TEST|{LAST}|{COMPANY}", "n": n})
    snapshots._last_check = 0.0
    monkeypatch.setattr(snapshots, "_busy", lambda s: None)
    with session() as s, s.begin():
        seed(s, code="S", price="10", shares="100", day=LAST, accepted=now() - timedelta(days=9))
    store("TEST", date(2016, 1, 1), LAST)
    with session() as s, s.begin():
        s.scalar(select(Security).where(Security.symbol == "TEST")).issuer_id = COMPANY
        s.add(WatchlistItem(ticker="TEST", added_at=now()))


def compute():
    with session() as s, s.begin():
        snapshots.request(COMPANY, "TEST", s)
    assert snapshots.run(claim({snapshots.KIND}), lambda: False) is True


def get(path, **query):
    with TestClient(app) as client:
        response = client.get(path, params=query)
    assert response.status_code == 200
    return response.headers.get(snapshots.HEADER), response.json()


def page_query():
    """The windows request the page makes (its trades from the history, the default n)."""
    with session() as s:
        query = s.get(OverviewSnapshot, (COMPANY, "windows")).inputs["query"]
    assert query == {"items": f"TEST|2026-10-28|{COMPANY}", "n": 5}
    return query


def page_windows(query=None):
    return get("/api/v1/insider/windows", **(query or page_query()))


def page_season():
    return get("/api/v1/securities/TEST/seasonality")


def page_class():
    return get("/api/v1/securities/test/classification")


def page_bars(**query):
    """The chart's read as the page opens: its code from six months back."""
    return get("/api/v1/insider/bars", ticker="test",
               start_date=snapshots.params("history", now())["start_date"], **query)


def drop():
    with session() as s, s.begin():
        s.execute(delete(OverviewSnapshot))


def test_the_snapshots_are_the_reads_at_their_time(watched):
    compute()
    query = page_query()
    windows, season, chart = page_windows(query), page_season(), page_bars()
    sector = page_class()
    assert windows[0] == season[0] == chart[0] == sector[0] == "current"
    assert season[1]["status"] == "available" and windows[1]["items"][0]["anchor_date"]
    assert chart[1]["status"] == "ready" and chart[1]["bars"][-1]["date"] == str(LAST)
    drop()
    assert page_windows(query) == (None, windows[1])
    assert page_season() == (None, season[1])
    assert page_bars() == (None, chart[1])
    assert page_class() == (None, sector[1])


def test_a_daily_bar_saved_later_is_not_in_them_and_makes_them_stale(watched):
    compute()
    query = page_query()
    windows, season = page_windows(query), page_season()
    with session() as s, s.begin():
        series = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "TEST"))
        s.add(LongPriceBar(cache_id=series.id, session_date=date(2026, 10, 29), open=150,
                           high=152, low=149, close=151, status="VALID"))
        series.end_date = series.complete_through = date(2026, 10, 29)
        series.fetched_at = now()
    # Until the scheduler compares the inputs, the snapshot is the read at its time.
    assert page_season() == season
    chart = page_bars()
    with session() as s, s.begin():
        snapshots.schedule(s)
    assert page_windows(query) == ("stale", windows[1])
    assert page_season() == ("stale", season[1])
    assert page_bars() == ("stale", chart[1])
    drop()
    assert page_season()[1]["complete_through"] == "2026-10-29" != season[1]["complete_through"]


def test_bars_rewritten_in_place_make_them_stale(watched):
    # A full fetch again (a split, a refill) rewrites saved sessions without moving the
    # series' last session: only the bars' version tells.
    compute()
    query = page_query()
    with session() as s, s.begin():
        series = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "TEST"))
        bar = s.scalar(select(LongPriceBar).where(LongPriceBar.cache_id == series.id,
                                                  LongPriceBar.session_date == LAST))
        bar.close = bar.close / 2
        series.generation += 1
        series.fetched_at = now()
    with session() as s:
        # The chart's own inputs tell, not only the other blocks of the company.
        assert not snapshots.current(s, s.get(OverviewSnapshot, (COMPANY, "bars")), now())
    with session() as s, s.begin():
        snapshots.schedule(s)
    assert page_windows(query)[0] == "stale"
    assert page_season()[0] == "stale"
    assert page_bars()[0] == "stale"


def test_the_schedulers_comparison_reads_large_tables_through_indexes(watched):
    # The scheduler compares every snapshot's inputs each minute (about 40 statements a
    # company): a full read of a growing table there would cost its size every minute.
    from tests.jobs.test_probe_scans import LARGE, captured, plans

    compute()

    def compare():
        snapshots._last_check = 0.0
        with session() as s:
            snapshots.schedule(s)

    statements = captured([compare])
    assert any("long_price_bar" in statement for statement, _ in statements)
    full = {statement for statement, parameters in statements
            for step in plans(statement, parameters or {})
            if step["Node Type"] == "Seq Scan" and step["Relation Name"] in LARGE}
    assert full == set()


def test_other_trades_or_another_n_are_read_on_request(watched):
    compute()
    query = page_query()
    assert get("/api/v1/insider/windows", items=query["items"], n=query["n"] + 1)[0] is None
    assert get("/api/v1/insider/windows", items=query["items"] + ",TEST|2026-10-01|" + COMPANY,
               n=query["n"])[0] is None
    assert get("/api/v1/securities/OTHER/seasonality")[0] is None
    # Another span of the chart, or one with an end.
    assert get("/api/v1/insider/bars", ticker="TEST", start_date="2026-01-02")[0] is None
    assert page_bars(end_date=str(LAST))[0] is None


def test_a_successors_page_with_its_predecessors_trades_reads_its_snapshot(watched, monkeypatch):
    # Each trade keeps its issuer: the request names the predecessor's too.
    items = f"TEST|2026-10-27|0000000099,TEST|{LAST}|{COMPANY}"
    monkeypatch.setattr(snapshots, "window_query", lambda pages, n: {"items": items, "n": n})
    compute()
    assert get("/api/v1/insider/windows", items=items, n=5)[0] == "current"


def test_the_windows_query_is_the_pages():
    rows = [{"ticker": "GOOGL", "transaction_date": "2026-10-02T00:00:00", "issuer_id": "1"},
            {"ticker": "goog", "transaction_date": "2026-10-03", "issuer_id": "1"},
            {"ticker": "GOOG", "transaction_date": "2026-10-03", "issuer_id": None},
            {"ticker": "GOOG", "transaction_date": "2026-10-04", "date_anomaly": True},
            {"ticker": None, "transaction_date": "2026-10-05"},
            {"ticker": "BRK.B", "transaction_date": "2026-10-01", "issuer_id": "2"},
            {"ticker": "BRK-B", "transaction_date": "2026-10-01", "issuer_id": "2"}]
    pages = [{"data": {"items": rows[:3]}}, {"data": {"items": rows[3:]}}]
    # Each code and day once (the later row's fields), ordered as the browser compares the keys:
    # "-" before "." before "|" before digits before letters.
    assert snapshots.window_query(pages, 5) == {
        "items": "BRK-B|2026-10-01|2,BRK.B|2026-10-01|2,GOOG|2026-10-03|,GOOGL|2026-10-02|1",
        "n": 5}


def windows_at(monkeypatch, at, items):
    for module in (insider_windows, cache):
        monkeypatch.setattr(module, "now", lambda: at)
    monkeypatch.setattr(insider_windows, "completed_through",
                        lambda today=None, calendar="XNYS": last_completed_session(at, calendar))
    with session() as s:
        saved = json.loads(json.dumps(insider_windows.stored_windows(s, items, 5)))
        return (insider_windows.with_today(s, saved, include_today=True, stamp=at),
                insider_windows.trade_windows(s, [dict(i) for i in items], 5, include_today=True))


def test_a_saved_windows_read_ends_today_as_a_read_does(monkeypatch):
    store("AAA", date(2016, 1, 1))
    quote("AAA", INTRADAY)
    items = [{"ticker": "AAA", "date": day} for day in ("2026-10-22", "2026-10-29", "2026-10-01")]
    finished, read = windows_at(monkeypatch, INTRADAY, items)
    assert finished == read and read["today"]["status"] == "included"
    assert [item["after"]["status"] for item in read["items"]] == ["provisional", "pending",
                                                                     "available"]


def whole_read(symbol, at):
    """The year row and year to date of one study of the whole series ending on today's bar."""
    today = at.astimezone(ET).date()
    with session() as s:
        found = seasonality.stored_inputs(s, symbol, at)
        params = found["params"]
        bars, _ = price_bars(s, found["security"].id, found["series"].id,
                             ranges=research_ranges(params, "XNYS"))
        bars = provisional.extend(bars, provisional.snapshot(s, symbol, at)[0])
    result = compute_research({**params, "cutoff_date": str(today)}, bars, today=today,
                              provisional=True)
    return (seasonality._heat(result["periods"]),
            seasonality._year_to_date(bars, today, found["series"].retain_from))


@pytest.mark.parametrize(("first", "last", "at"), [
    (date(2016, 1, 1), LAST, INTRADAY),                                       # within a month
    (date(2016, 1, 1), date(2026, 10, 30), datetime(2026, 11, 2, 14, tzinfo=ET)),  # a new month
    (date(2016, 1, 1), date(2026, 12, 31), datetime(2027, 1, 4, 14, tzinfo=ET)),   # a new year
    (date(2026, 3, 2), LAST, INTRADAY),                                       # listed this year
])
def test_a_saved_seasonality_ends_today_as_one_study_of_the_whole_series(first, last, at):
    store("AAA", first, last)
    # Yahoo's previous close is the last saved one.
    quote("AAA", at, previous=str(price(len(sessions(first, last)) - 1, 19)))
    with session() as s:
        saved = json.loads(json.dumps(seasonality.stored(s, "AAA", at)))
        finished = seasonality.with_today(s, saved, at, include_today=True)
        assert finished == seasonality.seasonality(s, "AAA", at=at, include_today=True)
        # Every field is that of one study of the whole series ending on today's bar.
        whole = seasonality.stored(s, "AAA", at, provisional.snapshot(s, "AAA", at)[0])
        assert finished == {**{key: value for key, value in whole.items() if key != "tail"},
                            "today": finished["today"]}
    years, year_to_date = whole_read("AAA", at)
    assert finished["today"]["status"] == "included"
    assert finished["years"] == years and finished["year_to_date"] == year_to_date
    assert finished["cutoff_date"] == str(at.date())


def test_an_optional_features_block_is_read_ahead_and_checked_like_the_others(watched,
                                                                              monkeypatch):
    from iirp.extensions import OverviewBlock

    version = {"value": 1}
    spec = OverviewBlock("extra",
                         lambda s, symbol, at: {"symbol": symbol, "read": version["value"]},
                         lambda s, symbol, at: [symbol, version["value"]])
    monkeypatch.setattr(snapshots, "_features", lambda: {"extra": spec})
    assert snapshots.blocks()[-1] == "extra" and snapshots.priced("extra")
    compute()
    found = snapshots.lookup_prices("extra", COMPANY, {"symbol": "TEST"})
    assert found == ({"symbol": "TEST", "read": 1}, False)
    # Another code is not this read.
    assert snapshots.lookup_prices("extra", COMPANY, {"symbol": "OTHER"}) is None
    version["value"] = 2
    with session() as s, s.begin():
        snapshots.schedule(s)
    assert snapshots.lookup_prices("extra", COMPANY, {"symbol": "TEST"})[1] is True
    # Without its feature the scheduler reads the overview's own blocks only.
    monkeypatch.setattr(snapshots, "_features", lambda: {})
    assert snapshots.blocks() == snapshots.BLOCKS


def test_a_classification_is_current_until_it_changes_and_never_while_it_waits(watched):
    from iirp.models import IndexConstituent, Job

    compute()
    assert page_class()[0] == "current"
    with session() as s, s.begin():
        s.add(IndexConstituent(index_name="sp500", ticker="TEST", cik=COMPANY, name="Test",
                               industry="Information Technology", updated_at=now()))
    with session() as s, s.begin():
        snapshots.schedule(s)
    header, stale = page_class()
    assert header == "stale" and stale["source"] != "sp500_gics"
    drop()
    assert page_class()[1]["source"] == "sp500_gics"
    # A classification waiting for its identity refresh is read live, as the page polls it.
    with session() as s, s.begin():
        s.execute(delete(IndexConstituent))
        security = s.scalar(select(Security).where(Security.symbol == "TEST"))
        security.metadata_json = {}
        s.add(Job(kind="market_identity", title="t", target={"security_id": security.id},
                  idempotency_key="identity-test", status="QUEUED"))
    compute()
    with session() as s:
        assert s.get(OverviewSnapshot, (COMPANY, "classification")).data["refresh"] == "pending"
    assert page_class() == (None, page_class()[1])
