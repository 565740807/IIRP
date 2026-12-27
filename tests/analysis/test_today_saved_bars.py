"""Today in a study whose stock or reference already holds today's daily bar.

Same synthetic store as ``test_provisional``: long-term sessions through Wednesday 2026-10-28,
the clock Thursday. AAA is compared with ^GSPC and XLK. A series can hold Thursday's bar
(close 151) before the others: saved on demand after the close (the sectors page asks for
its ETFs'), or early in the 17:30 daily update. A study made then stops on Wednesday and
waits for the others; until they come, today shows the saved bar and the closing quotes:
150.5 (AAA), 149.5 (XLK) and 5020 (^GSPC).
"""

import json
import uuid
from datetime import date, datetime
from decimal import Decimal

import pytest
from iirp.analysis import freshness, requests
from iirp.analysis.calendar import ET
from iirp.db import session
from iirp.events import service as event_service
from iirp.jobs.batches import _create
from iirp.models import AnalysisRequest, Job, Security
from sqlalchemy import select

from tests.analysis.test_closing_bar_wait import latest_jobs, set_status
from tests.analysis.test_provisional import (
    INTRADAY,
    TODAY,
    index,
    quote,
    save_today,
    strip_quote,
    this_october,
)
from tests.analysis.test_provisional_windows import EVENTS, close, near, rows
from tests.analysis.test_provisional_windows import clocked as windows_clock
from tests.analysis.test_seasonality import store
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

# The daily update is running: it has saved the bars of some series, not all.
UPDATING = datetime(2026, 10, 29, 17, 35, tzinfo=ET)
EVENING = datetime(2026, 10, 29, 16, 50, tzinfo=ET)
CLOSE = datetime(2026, 10, 29, 16, 2, tzinfo=ET)
QUOTES = {"AAA": "150.5", "XLK": "149.5", "^GSPC": "5020"}


def clocked(monkeypatch, clock):
    """The test clock, the sector reference's price copy included."""
    from iirp.analysis import sector_benchmarks
    windows_clock(monkeypatch, clock)
    monkeypatch.setattr(sector_benchmarks, "now", lambda: clock["at"])


def securities():
    store("AAA", date(2016, 1, 1))
    store("XLK", date(2016, 1, 1))
    index("^GSPC")
    with session() as s, s.begin():
        s.scalar(select(Security).where(Security.symbol == "XLK")).instrument = "ETF"


def updating(saved):
    """The daily update has saved Thursday's bar of ``saved`` and is still to save the others',
    whose closing quotes are saved."""
    for symbol in saved:
        save_today(symbol, UPDATING)
    rest = [symbol for symbol in QUOTES if symbol not in saved]
    with session() as s, s.begin():
        _create(s, {"kind": "market_history", "request_id": "daily-update", "tickers": rest,
                    "long_prices": True, "start_date": "2016-01-01", "end_date": str(TODAY)},
                trigger="automatic", policy_key="market")
    quotes(rest, CLOSE)


def research():
    """A monthly research of AAA against ^GSPC and XLK, computed."""
    from iirp.jobs import planner

    from tests.analysis.test_performance_pipeline import finish_compute, params
    made = requests.create_analysis(params(kind="monthly", tickers=["AAA"], current_year=2026,
                                           historical_years=1, benchmark="^GSPC",
                                           sector_benchmark="XLK"))
    planner.plan_tick()
    finish_compute()
    return made["id"]


def quotes(symbols, at):
    for symbol in symbols:
        if symbol == "^GSPC":
            strip_quote(symbol, at, fetched=at)
        else:
            quote(symbol, at, fetched=at, price_=QUOTES[symbol])


def quote_jobs():
    with session() as s:
        return [target.get("symbols", [target.get("symbol")]) for target in s.scalars(
            select(Job.target).where(Job.kind.in_(("market_quote", "market_stock_quotes"))))]


@pytest.mark.parametrize(("saved", "field"), [
    (("XLK",), "sector_close"), (("^GSPC",), "benchmark_close"), (("AAA",), "close"),
    (("XLK", "^GSPC"), "benchmark_close"),
], ids=["sector", "benchmark", "stock", "references"])
def test_a_saved_bar_of_today_stands_for_today_beside_the_closing_quotes(monkeypatch, saved, field):
    clocked(monkeypatch, {"at": UPDATING})
    securities()
    updating(saved)
    made = research()
    saved_view = requests.get_analysis(made)
    assert saved_view["params"]["cutoff_date"] == "2026-10-28"
    assert saved_view["params"]["daily_update_pending"] == str(TODAY)
    assert not saved_view["freshness"]["superseded"]
    assert saved_view["today"]["status"] == "excluded"
    view = requests.today_view(made)
    today = view["today"]
    assert (today["status"], today["state"]) == ("included", "closing")
    assert today["references_pending"] is False
    current = this_october(view)
    assert current["end_date"] == str(TODAY)
    # The saved bar is today's value; the others are their closing quotes.
    assert Decimal(current[field]) == 151
    for key, symbol in {"close": "AAA", "sector_close": "XLK", "benchmark_close": "^GSPC"}.items():
        if symbol not in saved:
            assert Decimal(current[key]) == Decimal(QUOTES[symbol]), key
    assert current["excess"] is not None and current["sector_excess"] is not None
    # No quote is asked for a series that holds today's bar.
    assert not any(set(symbols) & set(saved) for symbols in quote_jobs())


def test_once_every_series_holds_today_the_research_is_superseded(monkeypatch):
    clock = {"at": INTRADAY}
    clocked(monkeypatch, clock)
    securities()
    made = research()
    quotes(QUOTES, INTRADAY)
    view = requests.today_view(made)
    assert (view["today"]["status"], view["today"]["state"]) == ("included", "intraday")
    current = this_october(view)
    # In the session every value of today is a quote.
    assert [Decimal(current[key]) for key in ("close", "sector_close", "benchmark_close")] == [
        Decimal(QUOTES[symbol]) for symbol in ("AAA", "XLK", "^GSPC")]
    # After the close the bars come one by one; the research made in the session reads its
    # own copies, so today stays the closing quotes until all three are saved.
    clock["at"] = EVENING
    quotes(QUOTES, CLOSE)
    for symbol in ("XLK", "AAA"):
        save_today(symbol, EVENING)
        assert requests.today_view(made)["today"]["status"] == "included", symbol
        with session() as s:
            assert not freshness.superseded(s, s.get(AnalysisRequest, made).params, EVENING)
    save_today("^GSPC", EVENING)
    view = requests.get_analysis(made)
    assert view["freshness"]["superseded"] and view["today"]["status"] == "none"
    assert requests.today_view(made)["today"]["status"] == "none"


def test_a_research_whose_reference_copy_lapses_after_the_close_is_fetched_again(monkeypatch):
    """A research made in the session reads the copy of XLK's prices made the evening before:
    it lapses at 16:48, a minute after the sectors page saved XLK's Thursday. Until then today
    stays the closing quotes; its read with today then says it expired, so the page fetches it
    again, and the new research reads Thursday's bars through the close."""
    from iirp.analysis import freshness as fresh
    from iirp.jobs import planner
    from iirp.market import long_prices
    from iirp.models import LongPriceSeries

    from tests.analysis.test_performance_pipeline import finish_compute
    clock = {"at": datetime(2026, 10, 28, 16, 48, tzinfo=ET)}
    clocked(monkeypatch, clock)
    securities()
    with session() as s, s.begin():
        long_prices.materialize(s, s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "XLK")))
    clock["at"] = INTRADAY
    made = research()
    quotes(QUOTES, INTRADAY)
    assert requests.today_view(made)["today"]["status"] == "included"
    clock["at"] = datetime(2026, 10, 29, 16, 46, tzinfo=ET)
    quotes(QUOTES, CLOSE)
    save_today("XLK", datetime(2026, 10, 29, 16, 47, tzinfo=ET))
    view = requests.today_view(made)
    assert (view["today"]["status"], view["today"]["state"]) == ("included", "closing")
    assert Decimal(this_october(view)["sector_close"]) == Decimal(QUOTES["XLK"])
    clock["at"] = datetime(2026, 10, 29, 16, 49, tzinfo=ET)
    lapsed = requests.today_view(made)
    assert lapsed["freshness"]["expired"] and not lapsed["results"]
    assert lapsed["today"]["status"] == "none"
    # Opened again (or followed) after the close: one request for the session just closed
    # of each series still without it, not XLK's.
    replaced = fresh.refresh_analysis(made)["id"]
    assert replaced != made
    planner.plan_tick()
    jobs = latest_jobs()
    assert sorted(job.target["symbol"] for job in jobs) == ["AAA", "^GSPC"]
    for job in jobs:
        save_today(job.target["symbol"], clock["at"])
        set_status(job.id, "SUCCEEDED")
    planner.plan_tick()
    finish_compute()
    view = requests.get_analysis(replaced)
    assert view["params"]["cutoff_date"] == str(TODAY) and view["today"]["status"] == "none"
    assert not view["freshness"]["expired"] and not view["freshness"]["superseded"]
    current = this_october(view)
    assert current["end_date"] == str(TODAY)
    assert [Decimal(current[key]) for key in ("close", "benchmark_close", "sector_close")] == [151] * 3


def test_an_event_window_reaching_today_reads_a_saved_bar_of_today(monkeypatch):
    from iirp.jobs import planner
    clocked(monkeypatch, {"at": UPDATING})
    securities()
    updating(["AAA", "XLK"])
    made = event_service.create_set({
        "kind": "custom", "text": json.dumps({"events": EVENTS}), "title": None,
        "request_id": str(uuid.uuid4()), "analyze": True, "n": 2, "benchmark": "^GSPC",
        "sector_benchmark": None})["analysis"]["analysis_id"]
    planner.plan_tick()
    view = event_service.today_analysis(made)
    assert (view["today"]["status"], view["today"]["state"]) == ("included", "closing")
    after = rows(view)["two ago"]["windows"]["after"]
    assert after["status"] == "provisional" and after["end_date"] == str(TODAY)
    assert near(after["value"], Decimal(151) / close(date(2026, 10, 27)) - 1)
    assert not any("AAA" in symbols for symbols in quote_jobs())
