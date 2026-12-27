"""A research made once a session's daily bar is final, before the daily update has saved it.

The long-term store holds synthetic sessions through Wednesday 2026-10-28; the clock is
Thursday after the close, once Thursday's bar is final (``close_settle_minutes``) and before
the daily time. Each research fetches Thursday's recent sessions for its series.
"""

from datetime import date, datetime

from iirp.analysis import requests
from iirp.analysis.calendar import ET
from iirp.db import session
from iirp.jobs import planner
from iirp.market import cache, long_prices, stock_quotes
from iirp.models import AnalysisRequest, Job
from sqlalchemy import select

from tests.analysis.test_provisional import TODAY, index, save_today
from tests.analysis.test_seasonality import store
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

SETTLED = datetime(2026, 10, 29, 16, 50, tzinfo=ET)


def made_at(monkeypatch, clock, benchmark=None):
    from iirp.analysis import freshness

    from tests.analysis.test_performance_pipeline import params
    from tests.clock import set_clock
    set_clock(monkeypatch, lambda: clock["at"])
    for module in (cache, freshness, stock_quotes, long_prices):
        monkeypatch.setattr(module, "now", lambda: clock["at"])
    store("AAA", date(2016, 1, 1))
    created = requests.create_analysis(params(kind="monthly", tickers=["AAA"], current_year=2026,
                                              historical_years=1, benchmark=benchmark, sector_benchmark=None))
    planner.plan_tick()
    return created["id"]


def latest_jobs(symbol=None):
    with session() as s:
        return s.scalars(select(Job).where(Job.kind == "market_long_history")).all() if symbol is None else [
            job for job in s.scalars(select(Job).where(Job.kind == "market_long_history"))
            if job.target["symbol"] == symbol]


def set_status(job_id, status):
    with session() as s, s.begin():
        s.get(Job, job_id).status = status


def test_a_research_whose_closing_bar_came_late_says_so_and_updates_once_it_is_saved(monkeypatch):
    from iirp.analysis.freshness import freshness

    from tests.analysis.test_performance_pipeline import finish_compute
    clock = {"at": SETTLED}
    made = made_at(monkeypatch, clock)
    [job] = latest_jobs()
    assert job.target["round"] == f"close:{TODAY}"
    # The source answered without Thursday (published late): the research reads through
    # Wednesday and says Thursday follows with the daily update.
    set_status(job.id, "SUCCEEDED")
    planner.plan_tick()
    finish_compute()
    with session() as s:
        request = s.get(AnalysisRequest, made)
        assert request.params["cutoff_date"] == request.params["daily_update_pending"] == str(TODAY)
        fresh = freshness(s, request)
        assert "freshness.daily_update_pending" in fresh["note"] and not fresh["superseded"]
    view = requests.get_analysis(made)
    october = next(period for period in view["results"][0]["data"]["periods"] if period["month"] == 10)
    assert october["years"][-1]["end_date"] == "2026-10-28"
    # Opening it again does not start the same research over while Thursday is missing.
    assert requests.refresh_analysis(made)["id"] == made
    # The daily update saves Thursday: the page fetches again once.
    clock["at"] = datetime(2026, 10, 29, 17, 40, tzinfo=ET)
    save_today("AAA", clock["at"])
    with session() as s:
        assert freshness(s, s.get(AnalysisRequest, made))["superseded"]


def test_a_research_does_not_wait_for_a_reference_fetch_that_waits_to_retry(monkeypatch):
    index("^GSPC")
    clock = {"at": SETTLED}
    made = made_at(monkeypatch, clock, benchmark="^GSPC")
    with session() as s:
        request = s.get(AnalysisRequest, made)
        computing = select(Job.id).where(Job.kind == "research_compute")
        assert s.scalar(computing) is None
    # The stock's Thursday arrived; the benchmark's fetch backs off before trying again.
    for job in latest_jobs("AAA"):
        set_status(job.id, "SUCCEEDED")
    save_today("AAA", SETTLED)
    [benchmark] = latest_jobs("^GSPC")
    planner.plan_tick()
    with session() as s:
        assert s.scalar(computing) is None, "waits while the reference's fetch is queued"
    set_status(benchmark.id, "RETRY_WAIT")
    planner.plan_tick()
    with session() as s:
        assert s.scalar(computing) is not None, "the stock's result comes first"
        assert s.get(AnalysisRequest, request.id).params["cutoff_date"] == str(TODAY)
