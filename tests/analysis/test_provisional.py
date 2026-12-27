"""Today's session as a provisional bar in studies: read from the saved quote, never saved.

The long-term store holds synthetic sessions through Wednesday 2026-10-28; the
clock is Thursday's session (or its close). The quote snapshot gives Thursday's
open 150, high 152, low 149 and the latest price 151.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from iirp.analysis import provisional, requests
from iirp.analysis import seasonality as seasonality_module
from iirp.analysis.calendar import ET, sessions
from iirp.analysis.seasonality import seasonality
from iirp.db import session
from iirp.market import cache, stock_quotes
from iirp.models import (
    Job,
    LongPriceBar,
    LongPriceSeries,
    MarketQuote,
    PriceCacheBar,
    Subscription,
)
from sqlalchemy import func, select

from tests.analysis.test_seasonality import price, store
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

INTRADAY = datetime(2026, 10, 29, 14, tzinfo=ET)
TODAY = date(2026, 10, 29)


def quote(symbol, at, *, fetched=None, opening="150", price_="151", previous="140",
          high="152", low="149"):
    with session() as s, s.begin():
        s.merge(MarketQuote(symbol=symbol, fetched_at=fetched or at - timedelta(seconds=30), data={
            "quote_kind": "stock_snapshot", "regular_value": price_, "previous_close": previous,
            "regular_time": (at - timedelta(minutes=1)).isoformat(), "day_open": opening,
            "day_high": high, "day_low": low}))


def saved_today():
    with session() as s:
        return sum(s.scalar(select(func.count()).select_from(model).where(model.session_date == TODAY))
                   for model in (LongPriceBar, PriceCacheBar))


def october_open() -> Decimal:
    days = sessions(date(2016, 1, 1), date(2026, 10, 28))
    return price(days.index(date(2026, 10, 1)), 0)


def test_the_overview_includes_today_without_saving_it():
    store("AAA", date(2016, 1, 1))
    quote("AAA", INTRADAY)
    with session() as s:
        result = seasonality(s, "AAA", at=INTRADAY, include_today=True)
        plain = seasonality(s, "AAA", at=INTRADAY)
    assert result["today"]["status"] == "included" and result["today"]["state"] == "intraday"
    assert datetime.fromisoformat(result["today"]["quoted_at"]) == INTRADAY - timedelta(minutes=1)
    assert result["cutoff_date"] == "2026-10-29" and plain["cutoff_date"] == "2026-10-28"
    # Read without today, the overview says today could be added.
    assert plain["today"]["status"] == "excluded"
    assert result["year_to_date"]["end_date"] == "2026-10-29"
    october = result["years"][0]["cells"][9]
    assert october["status"] == "in_progress"
    assert abs(Decimal(october["change"]) - (Decimal(151) / october_open() - 1)) < Decimal("1e-20")
    # The past years' statistics do not change.
    assert result["months"] == plain["months"]
    assert saved_today() == 0


@pytest.mark.parametrize(("case", "reason"), [("stale", "stale"), ("incomplete", "incomplete"),
                                              ("gap", "gap"), ("none", "no_quote")])
def test_a_quote_that_cannot_stand_for_today_is_not_used(case, reason):
    store("AAA", date(2016, 1, 1), date(2026, 10, 27) if case == "gap" else date(2026, 10, 28))
    if case != "none":
        quote("AAA", INTRADAY, opening=None if case == "incomplete" else "150",
              fetched=INTRADAY - timedelta(minutes=10) if case == "stale" else None)
    with session() as s:
        result = seasonality(s, "AAA", at=INTRADAY, include_today=True)
    assert result["today"]["status"] == "unavailable" and result["today"]["reason"] == reason
    assert result["cutoff_date"] != "2026-10-29"


def test_a_study_leaves_a_splits_first_day_out_until_the_saved_bars_are_adjusted():
    store("AAA", date(2016, 1, 1))
    last = price(sessions(date(2016, 1, 1), date(2026, 10, 28)).index(date(2026, 10, 28)), 19)
    quote("AAA", INTRADAY, opening="150", price_="151", previous=str(last * 10))
    assert abs(last - 151) < abs(last * 10 - 151)  # Nearer the saved close: no split.
    with session() as s:
        assert seasonality(s, "AAA", at=INTRADAY, include_today=True)["today"]["status"] == "included"
    # 1-for-10 this morning: the quote and its previous close are ten times the saved bars.
    quote("AAA", INTRADAY, opening="1500", price_="1510", high="1520", low="1490",
          previous=str(last * 10))
    with session() as s:
        result = seasonality(s, "AAA", at=INTRADAY, include_today=True)
        candle, _reason = provisional.snapshot(s, "AAA", INTRADAY)
    assert result["today"]["status"] == "unavailable" and result["cutoff_date"] == "2026-10-28"
    assert provisional.extend([{"date": "2026-10-28", "close": str(last)}], candle) is None


def test_a_saved_read_keeps_every_field_an_earlier_version_finishes_it_with():
    """The page's snapshots outlive a rollback: the version before reads the ones saved by this one."""
    store("AAA", date(2016, 1, 1))
    with session() as s:
        tail = seasonality_module.stored(s, "AAA", INTRADAY)["tail"]
    assert {"cutoff", "params", "quote_symbol", "sector", "retain_from", "first", "last", "bars"} <= set(tail)
    assert tail["last"] == tail["bars"][-1]["date"] == "2026-10-28"


@pytest.mark.parametrize("at", [datetime(2026, 10, 31, 12, tzinfo=ET),   # Saturday
                                datetime(2026, 10, 29, 9, tzinfo=ET)])   # before the open
def test_nothing_is_added_when_the_market_has_not_opened_today(at):
    store("AAA", date(2016, 1, 1))
    quote("AAA", at)
    with session() as s:
        assert seasonality(s, "AAA", at=at, include_today=True)["today"]["status"] == "none"


def test_after_the_close_the_closing_quote_stands_in_until_the_bar_is_saved():
    store("AAA", date(2016, 1, 1))
    closing = datetime(2026, 10, 29, 16, 0, 1, tzinfo=ET) + timedelta(minutes=1)
    quote("AAA", closing, fetched=closing)
    at = datetime(2026, 10, 29, 16, 10, tzinfo=ET)
    with session() as s:
        result = seasonality(s, "AAA", at=at, include_today=True)
    assert result["today"]["status"] == "included" and result["today"]["state"] == "closing"
    store_today = datetime(2026, 10, 29, 17, 40, tzinfo=ET)
    with session() as s, s.begin():
        series = s.scalar(select(LongPriceBar.cache_id).limit(1))
        s.add(LongPriceBar(cache_id=series, session_date=TODAY, open=150, high=152, low=149,
                           close=151, status="VALID"))
        row = s.get(LongPriceSeries, series)
        row.end_date = row.complete_through = TODAY
    with session() as s:
        saved = seasonality(s, "AAA", at=store_today, include_today=True)
    # The saved bar replaces the provisional one.
    assert saved["today"]["status"] == "none" and saved["cutoff_date"] == "2026-10-29"


def research(monkeypatch, clock, benchmark=None):
    """A monthly research of AAA made at ``clock["at"]``, computed; the clock stays settable."""
    from iirp.analysis import freshness
    from iirp.jobs import planner
    from iirp.market import long_prices

    from tests.analysis.test_performance_pipeline import finish_compute, params
    from tests.clock import set_clock
    set_clock(monkeypatch, lambda: clock["at"])
    for module in (cache, freshness, stock_quotes, long_prices):
        monkeypatch.setattr(module, "now", lambda: clock["at"])
    store("AAA", date(2016, 1, 1))
    created = requests.create_analysis(params(kind="monthly", tickers=["AAA"], current_year=2026,
                                              historical_years=1, benchmark=benchmark, sector_benchmark=None))
    planner.plan_tick()
    finish_compute()
    return created["id"]


def save_today(symbol, at):
    """The daily update saved today's bar of a symbol's series at ``at``."""
    with session() as s, s.begin():
        row = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == symbol))
        s.add(LongPriceBar(cache_id=row.id, session_date=TODAY, open=150, high=152, low=149,
                           close=151, status="VALID"))
        row.end_date = row.complete_through = TODAY
        row.fetched_at = at


def index(symbol):
    """A home-strip index with long-term bars through Wednesday, usable as a benchmark."""
    from iirp.models import Security
    store(symbol, date(2016, 1, 1))
    with session() as s, s.begin():
        s.scalar(select(Security).where(Security.symbol == symbol)).instrument = "INDEX"


def market_jobs():
    with session() as s:
        return s.scalars(select(Job.kind).where(Job.kind.like("market_%"))).all()


def test_a_research_includes_today_with_one_coalesced_quote_request(monkeypatch):
    created = {"id": research(monkeypatch, {"at": INTRADAY})}
    official = requests.get_analysis(created["id"])
    assert official["today"]["status"] == "excluded"
    assert official["results"][0]["data"]["metadata"]["cutoff_date"] == "2026-10-28"
    # No snapshot yet: one quote request, shared by a second read while it runs.
    first = requests.today_view(created["id"])
    second = requests.today_view(created["id"])
    assert first["today"]["status"] == second["today"]["status"] == "waiting"
    # Read again soon while the quote is on its way.
    assert first["today"]["refresh_seconds"] == 3
    with session() as s:
        jobs = s.scalars(select(Job).where(Job.kind == "market_stock_quotes")).all()
        assert [job.target["symbols"] for job in jobs] == [["AAA"]]
        s.execute(Job.__table__.update().values(status="SUCCEEDED"))
        s.commit()
    quote("AAA", INTRADAY)
    view = requests.today_view(created["id"])
    assert view["today"]["status"] == "included" and view["today"]["state"] == "intraday"
    data = view["results"][0]["data"]
    assert data["metadata"]["cutoff_date"] == "2026-10-29"
    october = next(period for period in data["periods"] if period["month"] == 10)
    current = october["years"][-1]
    assert current["end_date"] == "2026-10-29" and current["close"] == "151"
    assert october["stats"] == next(period for period in official["results"][0]["data"]["periods"]
                                    if period["month"] == 10)["stats"]
    # Read without today, the research is unchanged; nothing was saved.
    assert requests.get_analysis(created["id"])["results"][0]["data"]["metadata"]["cutoff_date"] == "2026-10-28"
    assert saved_today() == 0


def test_a_research_made_in_the_session_reads_the_saved_bar_once_it_is_saved(monkeypatch):
    from iirp.jobs import planner

    from tests.analysis.test_performance_pipeline import finish_compute
    clock = {"at": INTRADAY}
    index("^GSPC")
    made = research(monkeypatch, clock, benchmark="^GSPC")
    quote("AAA", INTRADAY)
    with session() as s, s.begin():
        s.merge(MarketQuote(symbol="^GSPC", fetched_at=INTRADAY - timedelta(seconds=30), data={
            "as_of": str(TODAY), "source_time": (INTRADAY - timedelta(minutes=1)).isoformat(), "records": [
                {"date": "2026-10-28", "open": "5980", "high": "5995", "low": "5970", "close": "5990"},
                {"date": str(TODAY), "open": "5995", "high": "6010", "low": "5980", "close": "6001"}]}))
    assert requests.today_view(made)["today"]["status"] == "included"
    # Evening: the closing quotes are saved, and so is the stock's daily bar, not yet the benchmark's.
    clock["at"] = datetime(2026, 10, 29, 20, tzinfo=ET)
    closing = datetime(2026, 10, 29, 16, 2, tzinfo=ET)
    quote("AAA", closing, fetched=closing)
    save_today("AAA", clock["at"])
    view = requests.get_analysis(made)
    assert not view["freshness"]["superseded"] and view["today"]["status"] == "excluded"
    # Once every stock and reference holds today, the page fetches again; no provisional line.
    save_today("^GSPC", clock["at"])
    view = requests.get_analysis(made)
    assert view["freshness"]["superseded"] and view["today"]["status"] == "none"
    assert requests.today_view(made)["today"]["status"] == "none"
    before = market_jobs()
    child = requests.refresh_analysis(made)
    assert child["id"] != made
    planner.plan_tick()
    finish_compute()
    saved = requests.get_analysis(child["id"])
    data = saved["results"][0]["data"]
    assert data["metadata"]["cutoff_date"] == str(TODAY)
    assert Decimal(next(period for period in data["periods"] if period["month"] == 10)["years"][-1]["close"]) == 151
    assert saved["today"]["status"] == "none" and not saved["freshness"]["superseded"]
    # Read from the long-term bars only: no new fetch.
    assert market_jobs() == before


def test_after_the_close_a_snapshot_from_the_session_is_not_the_closing_one(monkeypatch):
    at = datetime(2026, 10, 29, 16, 30, tzinfo=ET)
    made = research(monkeypatch, {"at": at})
    noon = datetime(2026, 10, 29, 13, tzinfo=ET)
    quote("AAA", noon, fetched=noon)
    with session() as s:
        result = seasonality(s, "AAA", at=at, include_today=True)
    assert result["today"]["status"] == "unavailable" and result["today"]["reason"] == "stale"
    assert result["cutoff_date"] == "2026-10-28"
    # A research asks for the closing quote and waits for it.
    view = requests.today_view(made)
    assert view["today"]["status"] == "waiting" and view["today"]["refresh_seconds"] == 3
    assert market_jobs() == ["market_stock_quotes"]


@pytest.mark.parametrize("day", [date(2026, 10, 30), date(2026, 1, 30)], ids=["EDT", "EST"])
@pytest.mark.parametrize("symbol", ["^GSPC", "AAA"], ids=["index", "stock"])
@pytest.mark.parametrize(("hour", "minute", "second", "accepted"), [
    (14, 0, 0, False), (15, 59, 30, True),
])
def test_after_close_snapshots_are_compared_as_instants(
    monkeypatch, day, symbol, hour, minute, second, accepted,
):
    from iirp.analysis import provisional
    from iirp.market import today

    stamp = datetime.combine(day, datetime.min.time(), tzinfo=ET).replace(hour=16, minute=20)
    quoted = stamp.replace(hour=hour, minute=minute, second=second).astimezone(timezone.utc)
    fetched = stamp - timedelta(minutes=3)
    candle = {"date": str(day), "open": "150", "high": "152", "low": "149", "close": "151"}
    data = ({"as_of": str(day), "source_time": quoted.isoformat(), "records": [candle]}
            if symbol == "^GSPC" else {
                "regular_time": quoted.isoformat(), "regular_value": "151", "day_open": "150",
                "day_high": "152", "day_low": "149",
                "next_refresh_at": (stamp - timedelta(minutes=1)).isoformat(),
            })
    monkeypatch.setattr(stock_quotes, "now", lambda: stamp)
    with session() as s, s.begin():
        row = MarketQuote(symbol=symbol, fetched_at=fetched, data=data)
        s.add(row)
        s.flush()
        saved, reason = provisional.snapshot(s, symbol, stamp)
        assert (saved is not None) is accepted
        assert reason == (None if accepted else "stale")
        wanted = (provisional._strip_wanted(symbol, row, stamp) if symbol == "^GSPC"
                  else today.wanted(row, stamp))
        assert wanted is not accepted
        first = provisional.request(s, [symbol], stamp)
        assert provisional.request(s, [symbol], stamp) == first
        assert len(first) == (0 if accepted else 1)
        assert s.scalars(select(Job.kind)).all() == (
            [] if accepted else ["market_quote" if symbol == "^GSPC" else "market_stock_quotes"]
        )


def test_included_quote_time_uses_the_oldest_instant_across_offsets():
    from iirp.analysis import provisional

    block = provisional.idle(INTRADAY, ["2026-10-28"])
    earlier = "2026-10-29T17:58:00+00:00"
    later = "2026-10-29T13:59:00-04:00"
    provisional.include(block, INTRADAY, [
        {"quoted_at": later, "fetched": later}, {"quoted_at": earlier, "fetched": earlier},
    ])
    assert block["quoted_at"] == earlier
    held = block["hold_until"]
    provisional.include(block, INTRADAY, [{"quoted_at": later, "fetched": later}])
    assert block["quoted_at"] == earlier and block["hold_until"] == held


def test_a_research_with_a_reference_quote_on_its_way_is_read_again_soon(monkeypatch):
    clock = {"at": INTRADAY}
    index("^GSPC")
    made = research(monkeypatch, clock, benchmark="^GSPC")
    quote("AAA", INTRADAY)
    view = requests.today_view(made)
    # The stock's bar is there; the benchmark's quote is being fetched.
    assert view["today"]["status"] == "included" and view["today"]["refresh_seconds"] == 3
    assert market_jobs() == ["market_quote"]
    # The page asked on its own: an automatic job a page waits for.
    with session() as s:
        assert s.scalar(select(Job.trigger).where(Job.kind == "market_quote")) == "automatic"
        assert s.scalars(select(Subscription.source).join(Job, Job.id == Subscription.job_id)
                         .where(Job.kind == "market_quote")).all() == ["page"]


def strip_quote(symbol, at, *, fetched):
    """A home-strip index's saved quote with today's open 5000, high 5050, low 4990, last 5020."""
    candle = {"date": str(TODAY), "open": "5000", "high": "5050", "low": "4990", "close": "5020"}
    with session() as s, s.begin():
        s.merge(MarketQuote(symbol=symbol, fetched_at=fetched, data={
            "as_of": str(TODAY), "source_time": (at - timedelta(minutes=1)).isoformat(),
            "records": [candle]}))


def this_october(view):
    period = next(period for period in view["results"][0]["data"]["periods"] if period["month"] == 10)
    return period["years"][-1]


def test_a_benchmark_quote_being_refreshed_is_marked_pending_until_it_comes(monkeypatch):
    from iirp.analysis import provisional

    clock = {"at": INTRADAY}
    index("^GSPC")
    made = research(monkeypatch, clock, benchmark="^GSPC")
    quote("AAA", INTRADAY)
    strip_quote("^GSPC", INTRADAY, fetched=INTRADAY - timedelta(seconds=30))
    complete = requests.today_view(made)
    assert complete["today"]["status"] == "included"
    assert complete["today"]["references_pending"] is False
    assert this_october(complete)["excess"] is not None
    # Two minutes on, the stock's quote is refreshed first; the benchmark's is being fetched.
    later = INTRADAY + timedelta(minutes=2, seconds=5)
    clock["at"] = later
    quote("AAA", later)
    refreshing = requests.today_view(made)
    assert refreshing["today"]["status"] == "included"
    assert refreshing["today"]["references_pending"] is True
    assert refreshing["today"]["refresh_seconds"] == 3
    assert this_october(refreshing)["excess"] is None
    assert market_jobs() == ["market_quote"]
    # It comes: the comparison is back and nothing is pending.
    with session() as s, s.begin():
        s.execute(Job.__table__.update().values(status="SUCCEEDED"))
    strip_quote("^GSPC", later, fetched=later)
    again = requests.today_view(made)
    assert again["today"]["references_pending"] is False
    assert this_october(again)["excess"] is not None
    # A reference without a usable quote and none on its way is simply missing, not pending.
    assert not provisional.awaited({"^GSPC": (None, "stale")}, ["^GSPC"], set())
    assert provisional.awaited({"^GSPC": (None, "stale")}, ["^GSPC"], {"^GSPC"})


def test_studies_computed_with_today_are_kept_safely_across_threads():
    from concurrent.futures import ThreadPoolExecutor

    from iirp.analysis import provisional
    with ThreadPoolExecutor(8) as pool:
        values = list(pool.map(lambda n: provisional.remembered(("thread", n % 300), lambda: n % 300),
                               range(4000)))
    assert values == [n % 300 for n in range(4000)]
    assert len(provisional._computed) <= provisional.KEEP
