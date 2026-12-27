"""The research the monthly and interval pages open with: SPY and QQQ, made ahead.

The long-term store holds synthetic sessions of SPY, QQQ and the S&P 500 through Wednesday
2026-10-28; the clock is Thursday's session, then Thursday after the daily update.
"""

from datetime import date, datetime, timedelta

import pytest
from iirp.analysis import freshness, requests, seasonal_defaults
from iirp.analysis.calendar import ET
from iirp.db import session
from iirp.jobs import planner
from iirp.market import cache, long_prices, stock_quotes
from iirp.models import (
    AnalysisRequest,
    AnalysisResult,
    Batch,
    CollectionStrategy,
    Job,
    LongPriceSeries,
    PriceCache,
    RequestScope,
    Security,
)
from sqlalchemy import select

from tests.analysis.test_provisional import TODAY, save_today
from tests.analysis.test_seasonality import store
from tests.jobs.test_lifecycle import (  # noqa: F401
    clean_lifecycle,
    lifecycle_client,
    lifecycle_database,
)

INTRADAY = datetime(2026, 10, 29, 11, tzinfo=ET)
UPDATED = datetime(2026, 10, 29, 17, 40, tzinfo=ET)


@pytest.fixture
def clock(monkeypatch):
    from tests.clock import set_clock
    at = {"at": INTRADAY}
    set_clock(monkeypatch, lambda: at["at"])
    for module in (cache, freshness, stock_quotes, long_prices, seasonal_defaults):
        monkeypatch.setattr(module, "now", lambda: at["at"])
    return at


@pytest.fixture
def market():
    """SPY, QQQ and the S&P 500 kept long-term from 1920 (bars from their listings), as the market
    environment keeps them; the funds' identities checked (no sector); market collection on."""
    from iirp.jobs.batches import defaults as strategies
    for symbol, first in (("SPY", date(1993, 1, 29)), ("QQQ", date(1999, 3, 10)),
                          ("^GSPC", date(1950, 1, 3))):
        store(symbol, first)
    with session() as s, s.begin():
        for security in s.scalars(select(Security)):
            security.instrument = "INDEX" if security.symbol == "^GSPC" else "ETF"
            security.metadata_json = {} if security.symbol == "^GSPC" else {"sector": None}
        for series in s.scalars(select(LongPriceSeries)):
            series.retain_from = series.start_date = date(1920, 1, 1)
        strategies(s)
        s.get(CollectionStrategy, "market").enabled = True


def tick():
    """One scheduler round of the defaults, its throttle passed."""
    seasonal_defaults._looked = 0.0
    with session() as s, s.begin():
        seasonal_defaults.schedule(s)


def defaults():
    with session() as s:
        return s.execute(select(Batch.request_id, Batch.trigger, Batch.status)
                         .where(Batch.request_id.like("seasonal:%"))
                         .order_by(Batch.created_at, Batch.request_id)).all()


def made(kind, day, number):
    """The request id of a round under the current default conditions."""
    return seasonal_defaults.request_id(kind, date.fromisoformat(day), number)


def compute_all():
    from tests.analysis.test_performance_pipeline import finish_compute
    planner.plan_tick()
    for _ in range(8):
        with session() as s:
            if s.scalar(select(Job.id).where(Job.kind == "research_compute",
                                             Job.status == "QUEUED").limit(1)) is None:
                return
        finish_compute()


def test_each_kind_is_made_once_for_a_cutoff_and_reused(clock, market):
    tick()
    assert sorted(defaults()) == [
        (made("interval", "2026-10-28", 0), "automatic", "QUEUED"),
        (made("monthly", "2026-10-28", 0), "automatic", "QUEUED"),
    ]
    with session() as s:
        opened = s.scalars(select(AnalysisRequest)).all()
        assert {request.params["kind"] for request in opened} == {"monthly", "interval"}
        for request in opened:
            assert request.params["tickers"] == ["SPY", "QQQ"]
            assert request.params["historical_years"] == 10
            assert request.params["benchmark"] == "^GSPC"
            assert request.params["cutoff_date"] == "2026-10-28"
    # While it computes, and once it has, the same cutoff makes nothing more.
    tick()
    compute_all()
    tick()
    clock["at"] += timedelta(hours=2)
    tick()
    assert len(defaults()) == 2
    shown = seasonal_defaults.latest("monthly")["analysis"]
    assert shown["params"]["cutoff_date"] == "2026-10-28"
    assert [item["symbol"] for item in shown["results"]] == ["SPY", "QQQ"]


def test_the_interval_is_the_month_from_the_session_after_the_cutoff(clock, market):
    """Wednesday's cutoff opens on Thursday (today) to the same day next month; after Thursday's
    own update the next round starts on Friday, Wednesday's shown until it is computed."""
    tick()
    compute_all()

    def interval():
        params = seasonal_defaults.latest("interval")["analysis"]["params"]
        return params["start_mmdd"], params["end_mmdd"], params["cutoff_date"]
    assert interval() == ("10-29", "11-29", "2026-10-28")
    # This year's has not begun: it is listed apart, with the ten years before it counted.
    shown = seasonal_defaults.latest("interval")["analysis"]
    assert shown["params"]["current_year"] == 2026
    clock["at"] = UPDATED
    for symbol in ("SPY", "QQQ", "^GSPC"):
        save_today(symbol, UPDATED)
    tick()
    assert interval() == ("10-29", "11-29", "2026-10-28")
    compute_all()
    assert interval() == ("10-30", "11-30", str(TODAY))
    monthly = seasonal_defaults.conditions("monthly", TODAY)
    assert (monthly["start_mmdd"], monthly["end_mmdd"]) == ("09-20", "10-15")


@pytest.mark.parametrize(("cutoff", "start", "end"), [
    ("2026-12-21", "12-22", "01-22"),  # across the year end
    ("2026-12-24", "12-28", "01-28"),  # a Thursday before Christmas Day and a weekend
    ("2027-01-28", "01-29", "02-28"),  # a month without that day
    ("2028-01-28", "01-31", "02-29"),
])
def test_the_month_ahead_of_a_cutoff(cutoff, start, end):
    assert seasonal_defaults.month_ahead(date.fromisoformat(cutoff)) == {
        "start_mmdd": start, "end_mmdd": end}


def test_nothing_is_made_while_market_collection_is_off(clock, market):
    with session() as s, s.begin():
        s.get(CollectionStrategy, "market").enabled = False
    tick()
    assert defaults() == []
    assert seasonal_defaults.latest("interval") == {"analysis": None}


def test_the_daily_update_starts_the_next_round_and_the_page_shows_it(clock, market):
    tick()
    compute_all()
    first = seasonal_defaults.latest("monthly")["analysis"]["id"]
    # After the close, before the daily update has saved Thursday: still Wednesday's.
    clock["at"] = datetime(2026, 10, 29, 16, 50, tzinfo=ET)
    tick()
    assert len(defaults()) == 2
    assert seasonal_defaults.latest("monthly")["analysis"]["id"] == first
    clock["at"] = UPDATED
    for symbol in ("SPY", "QQQ", "^GSPC"):
        save_today(symbol, UPDATED)
    tick()
    assert sorted(row.request_id for row in defaults()[2:]) == [
        made("interval", str(TODAY), 0), made("monthly", str(TODAY), 0)]
    with session() as s:
        new = s.scalar(select(AnalysisRequest).join(Batch, Batch.id == AnalysisRequest.batch_id)
                       .where(Batch.request_id == made("monthly", str(TODAY), 0)))
        # It reads Thursday from the saved bars.
        assert new.params["cutoff_date"] == str(TODAY) and not new.params["daily_update_pending"]
    # While it computes, or is held, the page keeps Wednesday's result.
    assert seasonal_defaults.latest("monthly")["analysis"]["id"] == first
    with session() as s, s.begin():
        s.get(Batch, new.batch_id).status = "PAUSED"
    assert seasonal_defaults.latest("monthly")["analysis"]["id"] == first
    tick()
    assert len(defaults()) == 4
    # Once Wednesday's results lapse, the new round shows (still computing).
    with session() as s, s.begin():
        for result in s.scalars(select(AnalysisResult)):
            result.expires_at = clock["at"] - timedelta(minutes=1)
    assert seasonal_defaults.latest("monthly")["analysis"]["id"] == new.id


def test_bars_saved_after_the_close_start_the_next_round_before_the_daily_time(clock, market):
    tick()
    compute_all()
    # Thursday's bars saved at 16:50 by an update asked for after the close.
    clock["at"] = datetime(2026, 10, 29, 16, 50, tzinfo=ET)
    for symbol in ("SPY", "QQQ", "^GSPC"):
        save_today(symbol, clock["at"])
    tick()
    assert sorted(row.request_id for row in defaults()[2:]) == [
        made("interval", str(TODAY), 0), made("monthly", str(TODAY), 0)]


def test_changed_conditions_or_calculation_start_a_new_round_at_once(clock, market, monkeypatch):
    from iirp.analysis import research
    tick()
    compute_all()
    before = seasonal_defaults.latest("monthly")["analysis"]["id"]
    monkeypatch.setattr(seasonal_defaults, "TICKERS", ("SPY",))
    # Rounds of other conditions are neither shown nor reused.
    assert seasonal_defaults.latest("monthly") == {"analysis": None}
    tick()
    assert len(defaults()) == 4
    shown = seasonal_defaults.latest("monthly")["analysis"]
    assert shown["id"] != before and shown["params"]["tickers"] == ["SPY"]
    monkeypatch.setattr(research, "CALCULATION_VERSION", research.CALCULATION_VERSION + "-next")
    tick()
    assert len(defaults()) == 6


def test_expired_results_start_another_round_of_the_same_cutoff(clock, market):
    tick()
    compute_all()
    with session() as s, s.begin():
        for result in s.scalars(select(AnalysisResult)):
            result.expires_at = clock["at"] - timedelta(minutes=1)
    assert seasonal_defaults.latest("monthly") == {"analysis": None}
    tick()
    assert sorted(row.request_id for row in defaults()[2:]) == [
        made("interval", "2026-10-28", 1), made("monthly", "2026-10-28", 1)]


def test_a_round_without_a_result_is_tried_again_an_hour_later(clock, market):
    tick()
    with session() as s, s.begin():
        for batch in s.scalars(select(Batch).where(Batch.request_id.like("seasonal:%"))):
            batch.status, batch.updated_at = "FAILED", clock["at"]
    clock["at"] += timedelta(minutes=30)
    tick()
    assert len(defaults()) == 2
    clock["at"] += timedelta(minutes=31)
    tick()
    assert len(defaults()) == 4


def test_spy_against_the_sp500_is_the_market_itself(clock, market):
    tick()
    compute_all()
    shown = seasonal_defaults.latest("monthly")["analysis"]
    spy, qqq = shown["results"]
    assert spy["tracks_benchmark"] and not qqq["tracks_benchmark"]
    for period in spy["data"]["periods"]:
        assert period["stats"]["paired_n"] == 0 and period["stats"]["beat"] == 0
        assert all(year["excess"] is None for year in period["years"])
    # QQQ is compared with the S&P 500 as before.
    assert any(period["stats"]["paired_n"] for period in qqq["data"]["periods"])
    rows = requests.export_analysis(shown["id"], "stats").splitlines()
    assert all(",SPY," not in row or row.count(",,") for row in rows)


def test_thirty_years_read_the_local_long_term_series(clock, market):
    from tests.analysis.test_performance_pipeline import params
    created = requests.create_analysis(params(kind="monthly", tickers=["SPY", "QQQ"], historical_years=30,
                                              current_year=2026, benchmark="^GSPC"))
    compute_all()
    with session() as s:
        fetched = s.scalars(select(Job).where(
            Job.kind.in_(("market_history", "market_long_history", "market_identity")))).all()
        assert [(job.kind, job.target) for job in fetched] == []
        providers = {cache.provider for cache in s.scalars(select(PriceCache))}
        assert providers == {"local_long_prices"}
    view = requests.get_analysis(created["id"])
    spy = view["results"][0]["data"]["periods"][0]
    assert spy["stats"]["n"] == 30 and spy["years"][0]["year"] == 1996
    # QQQ was listed in 1999: its earlier years are missing, not fetched.
    qqq = view["results"][1]["data"]["periods"][0]
    assert qqq["stats"]["n"] == 26


def test_a_code_kept_for_fewer_years_fetches_as_before(clock, market):
    from tests.analysis.test_performance_pipeline import params
    store("AAA", date(2016, 1, 1))
    requests.create_analysis(params(kind="monthly", tickers=["AAA"], historical_years=30,
                                    current_year=2026, benchmark=None, sector_benchmark=None))
    planner.plan_tick()
    with session() as s:
        [job] = s.scalars(select(Job).where(Job.kind == "market_history")).all()
        assert job.target["symbol"] == "AAA" and job.target["start_date"] < "1996-01-01"
        assert s.scalar(select(RequestScope.status).where(RequestScope.symbol == "AAA")) != "READY"


def test_the_default_endpoint_is_read_by_guests_and_answers_null_before_the_first(
        clock, market, lifecycle_client):  # noqa: F811
    from iirp.access import GUEST_READ, mark_of
    from iirp.api.research import default_analysis
    assert mark_of(default_analysis) == GUEST_READ
    assert lifecycle_client.get("/api/v1/analyses/default?kind=monthly").json() == {"analysis": None}
    tick()
    answer = lifecycle_client.get("/api/v1/analyses/default", params={"kind": "interval"})
    assert answer.status_code == 200 and answer.json()["analysis"]["params"]["kind"] == "interval"
    assert lifecycle_client.get("/api/v1/analyses/default?kind=weekly").status_code == 409

