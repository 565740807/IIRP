"""The automatic sector reference holds a research's cutoff and its refetch like any series.

Same synthetic store as ``test_provisional``: long-term sessions through Wednesday 2026-10-28,
the clock Thursday evening. AAA is a technology stock, so "auto" compares it with XLK.
"""

import json
import uuid
from datetime import date, datetime

from iirp.analysis import freshness, requests
from iirp.analysis.calendar import ET
from iirp.db import session
from iirp.events import service as event_service
from iirp.jobs.batches import _create
from iirp.market import cache, long_prices, stock_quotes
from iirp.models import AnalysisRequest, LongPriceBar, LongPriceSeries, Security
from sqlalchemy import select

from tests.analysis.test_provisional import TODAY, index, save_today
from tests.analysis.test_provisional_windows import EVENTS
from tests.analysis.test_seasonality import store
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

# The 17:30 daily update is running: it has saved some series' Thursday, not all.
UPDATING = datetime(2026, 10, 29, 17, 35, tzinfo=ET)


def technology_stock_with_references(monkeypatch):
    from tests.clock import set_clock
    set_clock(monkeypatch, lambda: UPDATING)
    for module in (cache, freshness, stock_quotes, long_prices, event_service):
        monkeypatch.setattr(module, "now", lambda: UPDATING)
    store("AAA", date(2016, 1, 1))
    store("XLK", date(2016, 1, 1))
    index("^GSPC")
    with session() as s, s.begin():
        aaa = s.scalar(select(Security).where(Security.symbol == "AAA"))
        aaa.metadata_json = {"sector": "Technology"}
        s.scalar(select(Security).where(Security.symbol == "XLK")).instrument = "ETF"
        _create(s, {"kind": "market_history", "request_id": "daily-XLK", "tickers": ["XLK"],
                    "long_prices": True, "start_date": "2016-01-01", "end_date": str(TODAY)},
                trigger="automatic", policy_key="market")
    save_today("AAA", UPDATING)
    save_today("^GSPC", UPDATING)


def test_a_research_waits_for_the_daily_bar_of_its_automatic_sector_reference(monkeypatch):
    from tests.analysis.test_performance_pipeline import params
    technology_stock_with_references(monkeypatch)
    made = requests.create_analysis(params(kind="monthly", tickers=["AAA"], current_year=2026,
                                           historical_years=1, benchmark="^GSPC",
                                           sector_benchmark="auto"))
    events = event_service.create_set({
        "kind": "custom", "text": json.dumps({"events": EVENTS}), "title": None,
        "request_id": str(uuid.uuid4()), "analyze": True, "n": 2, "benchmark": "^GSPC",
        "sector_benchmark": "auto"})["analysis"]["analysis_id"]
    with session() as s:
        for analysis in (made["id"], events):
            request = s.get(AnalysisRequest, analysis)
            # XLK's Thursday is still to come: no sector excess would be paired with Thursday.
            assert request.params["cutoff_date"] == "2026-10-28"
            assert request.params["daily_update_pending"] == str(TODAY)
            assert not freshness.superseded(s, request.params, UPDATING)
    save_today("XLK", UPDATING)
    with session() as s:
        for analysis in (made["id"], events):
            assert freshness.superseded(s, s.get(AnalysisRequest, analysis).params, UPDATING)


def test_a_research_from_the_session_is_superseded_only_once_its_last_series_arrives(monkeypatch):
    technology_stock_with_references(monkeypatch)
    for symbol in ("AAA", "^GSPC"):
        # Undo the saves: the research was made in Thursday's session.
        with session() as s, s.begin():
            row = s.scalar(select(LongPriceSeries).where(
                LongPriceSeries.symbol == symbol))
            s.execute(LongPriceBar.__table__.delete().where(
                LongPriceBar.cache_id == row.id,
                LongPriceBar.session_date == TODAY))
            row.end_date = row.complete_through = date(2026, 10, 28)
    monthly = {"kind": "monthly", "tickers": ["AAA"], "benchmark": "^GSPC",
               "sector_benchmark": "auto", "cutoff_date": "2026-10-28"}
    event = {"kind": "event_dates", "events": EVENTS, "n": 2, "event_kind": "custom",
             "benchmark": "^GSPC", "sector_benchmark": "auto", "cutoff_date": "2026-10-28"}
    evening = datetime(2026, 10, 29, 20, tzinfo=ET)
    for symbol, last in (("AAA", False), ("^GSPC", False), ("XLK", True)):
        save_today(symbol, evening)
        with session() as s:
            found = [freshness.superseded(s, params, evening) for params in (monthly, event)]
            assert found == [last, last], symbol


def test_a_stock_without_a_sector_has_no_sector_reference_to_wait_for(monkeypatch):
    from iirp.analysis.requests import cutoff_symbols
    technology_stock_with_references(monkeypatch)
    with session() as s, s.begin():
        s.scalar(select(Security).where(Security.symbol == "AAA")).metadata_json = {"sector": None}
        assert cutoff_symbols(s, {"tickers": ["AAA"], "benchmark": "^GSPC",
                                  "sector_benchmark": "auto"}) == ["AAA", "^GSPC"]
        assert cutoff_symbols(s, {"tickers": ["AAA"], "benchmark": "^GSPC",
                                  "sector_benchmark": "XLE"}) == ["AAA", "^GSPC", "XLE"]
