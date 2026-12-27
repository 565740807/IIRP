"""Guests' analyses (``iirp.guest.requests`` kinds ``analysis``, ``analysis_refresh``,
``event_analysis``, ``event_refresh`` and ``event_variant``): asked by the guest process on the
real guest role, carried out, planned and computed by the worker on the owner's role from the
guests' own price caches, read only by the guest who asked, and removed with the sandbox.

Disposable iirp_v1_test_* database; the guest role is created on the temporary test server and
dropped afterwards. Logins, codes, prices and events are synthetic; the computations run in the
real operation pool, and no job reaches a provider.
"""

import json
from collections import Counter
from contextlib import closing
from datetime import date, timedelta

import pytest
from iirp.analysis import requests as analysis_requests
from iirp.db import session
from iirp.guest import DAILY_LIMITS, cleanup, requests
from iirp.jobs import planner
from iirp.jobs.handlers import execute_business
from iirp.jobs.operation_pool import OperationPool
from iirp.jobs.queue import claim
from iirp.models import (
    AnalysisRequest,
    AnalysisResult,
    Batch,
    GuestPriceCache,
    GuestPriceCacheBar,
    GuestSandbox,
    Job,
    PriceCache,
    PriceCacheBar,
    ResearchTrack,
)
from sqlalchemy import func, insert, select, update

from tests.analysis.test_performance_pipeline import params
from tests.analysis.test_shared_compute import RealRunner
from tests.jobs.test_lifecycle import (
    clean_lifecycle,
    lifecycle_database,
    seed_prices,
    seed_security,
)
from tests.test_guest_requests import carried_out
from tests.test_guest_role import guest_role
from tests.test_guest_sandbox import A, B, shift
from tests.test_guest_watchlist import client, code, guest_process

# The guest database role is server-wide: files that use it run one after another.
pytestmark = pytest.mark.xdist_group("guest_role")

__all__ = ["clean_lifecycle", "guest_process", "guest_role", "lifecycle_database"]


def prices():
    """AAPL's synthetic daily bars in the owner's cache and, as a guest's fetch saves them, in
    the guests' caches."""
    security = seed_security()
    seed_prices(security, date(2022, 1, 1), date(2027, 1, 1))
    with session() as s, s.begin():
        owner = s.scalar(select(PriceCache).where(PriceCache.security_id == security))
        copy = GuestPriceCache(**{column.key: getattr(owner, column.key)
                                  for column in PriceCache.__table__.columns if column.key != "id"})
        s.add(copy)
        s.flush()
        s.execute(insert(GuestPriceCacheBar), [
            {**{column.key: getattr(bar, column.key) for column in PriceCacheBar.__table__.columns},
             "cache_id": copy.id}
            for bar in s.scalars(select(PriceCacheBar).where(PriceCacheBar.cache_id == owner.id))])
        return owner.id, copy.id


def computed():
    """The worker's planning and computations, on the owner's role, until none is left."""
    planner.plan_tick()
    with closing(OperationPool()) as pool:
        while (job := claim({"research_compute"})) is not None:
            execute_business(job, runner=RealRunner(pool))
    planner.plan_tick()


def answered(guest, response, guest_process):
    """Carry out the guest's request; its state."""
    assert response.status_code == 202, response.text
    carried_out(guest_process)
    return guest.get(f"/api/v1/guest/requests/{response.json()['id']}").json()


def done(state):
    assert state["status"] == "done", state
    return state["reply"]


def failed(state):
    assert state["status"] == "failed", state
    return state["message"]["code"]


def test_a_guest_analyses_from_their_own_caches_and_reads_only_their_own(guest_process):
    owner_cache, guest_cache = prices()
    theirs = analysis_requests.create_analysis(params())["id"]
    guest_process()
    a, b = client(A), client(B)
    mine = done(answered(a, a.post("/api/v1/analyses", json=params()), guest_process))["id"]
    guest_process(False)
    computed()
    guest_process()
    view = a.get(f"/api/v1/analyses/{mine}")
    assert view.status_code == 200, view.text
    assert [item["symbol"] for item in view.json()["results"]] == ["AAPL"]
    assert a.get(f"/api/v1/analyses/{mine}/export", params={"table": "stats"}).status_code == 200
    assert [item["id"] for item in a.get("/api/v1/analyses").json()["items"]] == [mine]
    assert b.get(f"/api/v1/analyses/{mine}").status_code == 404
    assert a.get(f"/api/v1/analyses/{theirs}").status_code == 404
    # Nobody refreshes an analysis that is not theirs.
    assert failed(answered(b, b.post(f"/api/v1/analyses/{mine}/refresh"), guest_process)) \
        == "analysis.not_found"
    assert failed(answered(a, a.post(f"/api/v1/analyses/{theirs}/refresh"), guest_process)) \
        == "analysis.not_found"
    again = done(answered(a, a.post(f"/api/v1/analyses/{mine}/refresh", params={"force": True}),
                          guest_process))
    assert again["id"] != mine
    assert a.get(f"/api/v1/analyses/{again['id']}").status_code == 200
    guest_process(False)
    assert [item["id"] for item in client().get("/api/v1/analyses").json()["items"]] == [theirs]
    with session() as s:
        inputs = {row.analysis_id: row.inputs["dataset_id"] for row in s.scalars(
            select(AnalysisResult))}
        audiences = Counter(job.target.get("audience", "owner") for job in s.scalars(
            select(Job).where(Job.kind == "research_compute")))
        kinds = dict(s.execute(select(Batch.trigger, func.count()).group_by(Batch.trigger)).all())
    # The same question computed twice: the owner's from the owner's cache, the guest's from
    # the guests'; the guest's fetched again reuses the guest's result at once.
    assert inputs == {theirs: owner_cache, mine: guest_cache, again["id"]: guest_cache}
    assert audiences == {"owner": 1, "guest": 1}
    assert kinds == {"manual": 1, "guest": 2}


def test_the_cleanup_removes_a_guests_analyses_with_the_sandbox(guest_process):
    prices()
    theirs = analysis_requests.create_analysis(params())["id"]
    guest_process()
    a = client(A)
    mine = done(answered(a, a.post("/api/v1/analyses", json=params()), guest_process))["id"]
    guest_process(False)
    computed()
    guest_process()
    done(answered(a, a.post(f"/api/v1/analyses/{mine}/refresh", params={"force": True}),
                  guest_process))
    guest_process(False)
    with session() as s:
        sandbox = s.scalar(select(GuestSandbox.id))
    shift(sandbox, timedelta(hours=3, minutes=1))
    # The refreshed analysis's batch is still open: cancelled first, removed the next round.
    assert cleanup.purge() == 0
    assert cleanup.purge() == 1
    with session() as s:
        assert s.scalars(select(AnalysisRequest.id)).all() == [theirs]
        assert {row.analysis_id for row in s.scalars(select(AnalysisResult))} == {theirs}
        assert s.scalar(select(func.count()).select_from(ResearchTrack)) == 0
    # A batch that could not go yet (its planning signal still there) stays a guest's, for the
    # release of batches no sandbox refers to.
    with session() as s, s.begin():
        s.execute(update(Batch).where(Batch.trigger == "guest").values(
            created_at=Batch.created_at - cleanup.ORPHAN_AGE))
    planner.plan_tick()
    cleanup.orphans()
    cleanup.orphans()
    with session() as s:
        assert s.scalars(select(Batch.trigger)).all() == ["manual"]


def events(*days):
    return json.dumps({"events": [{"ticker": "AAPL", "date": day, "session": "during",
                                   "name": f"Event {day}"} for day in days]})


def test_a_guest_analyses_their_own_event_lists(guest_process):
    prices()
    owner = client()
    theirs = owner.post("/api/v1/events/sets", json={"kind": "custom", "text": events(
        "2024-06-10")}).json()["set"]["id"]
    guest_process()
    a, b = client(A), client(B)
    saved = a.post("/api/v1/events/sets", json={"kind": "custom",
                                                "text": events("2024-06-10", "2025-06-09")})
    assert saved.status_code == 201, saved.text
    mine = saved.json()["set"]["id"]
    body = {"request_id": "event-1", "n": 5, "benchmark": None, "sector_benchmark": None}
    analysis = done(answered(a, a.post(f"/api/v1/events/sets/{mine}/analyses", json=body),
                             guest_process))["analysis_id"]
    # Only one's own lists.
    assert failed(answered(b, b.post(f"/api/v1/events/sets/{mine}/analyses",
                                     json={**body, "request_id": "event-b"}), guest_process)) \
        == "events.not_found"
    assert failed(answered(a, a.post(f"/api/v1/events/sets/{theirs}/analyses",
                                     json={**body, "request_id": "event-2"}), guest_process)) \
        == "events.not_found"
    guest_process(False)
    computed()
    guest_process()
    view = a.get(f"/api/v1/events/analyses/{analysis}")
    assert view.status_code == 200, view.text
    assert [item["status"] for item in view.json()["tickers"]] == ["READY"]
    assert [item["id"] for item in a.get(f"/api/v1/events/sets/{mine}").json()["analyses"]] \
        == [analysis]
    assert b.get(f"/api/v1/events/analyses/{analysis}").status_code == 404
    # A variant keeps what it is not given: no benchmark stays none.
    variant = done(answered(a, a.post(f"/api/v1/events/analyses/{analysis}/variant",
                                      json={"request_id": "event-3", "n": 3}), guest_process))
    found = a.get(f"/api/v1/events/analyses/{variant['analysis_id']}").json()
    assert (found["n"], found["benchmark"]) == (3, None)
    assert failed(answered(b, b.post(f"/api/v1/events/analyses/{analysis}/variant",
                                     json={"request_id": "event-4"}), guest_process)) \
        == "events.not_found"
    again = done(answered(a, a.post(f"/api/v1/events/analyses/{analysis}/refresh",
                                    params={"force": True}), guest_process))
    assert again["id"] != analysis
    guest_process(False)
    # The owner's list shows only the owner's analyses.
    assert client().get(f"/api/v1/events/sets/{theirs}").json()["analyses"] == []


def test_a_guests_analyses_count_against_their_daily_limit(guest_process, monkeypatch):
    prices()
    monkeypatch.setitem(DAILY_LIMITS, "analysis", 1)
    guest_process()
    a = client(A)
    done(answered(a, a.post("/api/v1/analyses", json=params()), guest_process))
    refused = answered(a, a.post("/api/v1/analyses", json=params()), guest_process)
    assert refused["status"] == "refused"
    assert refused["message"]["code"] == "guest.daily_limit"
    assert requests.KINDS["analysis"].limit == "analysis"


def test_another_guests_same_question_is_computed_for_them(guest_process):
    prices()

    def ask(who, request_id):
        guest_process()
        guest = client(who)
        reply = done(answered(guest, guest.post("/api/v1/analyses",
                                                json=params(request_id=request_id)), guest_process))
        guest_process(False)
        return reply["id"]

    first = ask(A, "shared")
    computed()
    # The same guest asking again reuses their own result at once.
    again = ask(A, "again")
    other = ask(B, "shared")
    computed()
    with session() as s:
        rows = {row.analysis_id: row for row in s.scalars(select(AnalysisResult))}
    assert rows[again].inputs.get("reused_from") == rows[first].id
    # Another guest's is computed for them: it does not tell them someone asked the same.
    assert other != first and rows[other].inputs.get("reused_from") is None
    assert rows[other].input_key != rows[first].input_key


def test_orphaned_guest_batches_go_with_their_analyses():
    from iirp.models import BatchPlanSignal

    from tests.test_guest_event_sets import analysis

    seed_security()
    with session() as s, s.begin():
        made = {name: s.get(AnalysisRequest, analysis(s, name, "guest")).batch_id
                for name in ("settled", "cancelling", "signalled")}
        cancelling = s.get(Batch, made["cancelling"])
        cancelling.status, cancelling.requested_action = "CANCEL_REQUESTED", "cancel"
        s.add(BatchPlanSignal(batch_id=made["signalled"], token="t"))
        s.flush()
        s.execute(update(Batch).values(created_at=Batch.created_at - cleanup.ORPHAN_AGE * 2,
                                       updated_at=Batch.updated_at - cleanup.ORPHAN_AGE * 2))

    def left():
        with session() as s:
            return set(s.scalars(select(Batch.request_id)))

    # A settled one goes with its analyses; one being cancelled or still signalled waits.
    assert cleanup.orphans() == 1
    assert left() == {"cancelling", "signalled"}
    with session() as s, s.begin():
        s.execute(update(Batch).where(Batch.id == made["cancelling"]).values(
            status="CANCELLED", requested_action=None))
        s.execute(BatchPlanSignal.__table__.delete())
    assert cleanup.orphans() == 2
    assert left() == set()
    with session() as s:
        for model in (AnalysisRequest, AnalysisResult, ResearchTrack):
            assert s.scalar(select(func.count()).select_from(model)) == 0


def test_a_guests_analysis_takes_the_products_defaults(guest_process):
    from iirp.jobs.batches import product_preferences
    from iirp.jobs.preferences import update_preferences

    prices()
    update_preferences({"history_months": 37})
    guest_process()
    a = client(A)
    mine = done(answered(a, a.post("/api/v1/analyses", json=params()), guest_process))["id"]
    read = a.get(f"/api/v1/analyses/{mine}").json()
    # Not the owner's saved choice.
    assert read["batch"]["params"]["history_months"] == product_preferences()["history_months"]


def test_a_guests_reference_read_from_a_long_term_series_is_a_dependency(guest_process):
    from iirp.analysis.benchmarks import benchmark_snapshot
    from iirp.analysis.dependencies import benchmark_dependency
    from iirp.guest import PLANNING
    from iirp.models import LongPriceBar, LongPriceSeries, Security
    from iirp.models.base import now

    prices()
    spy = seed_security("SPY")
    start, last = date(2023, 1, 1), date(2024, 12, 31)
    with session() as s, s.begin():
        s.get(Security, spy).instrument = "ETF"
        series = LongPriceSeries(symbol="SPY", security_id=spy, retain_from=start,
                                 start_date=start, end_date=last, complete_through=last,
                                 fetched_at=now() - timedelta(days=1), needs_full=False,
                                 details={"records": 1})
        s.add(series)
        s.flush()
        s.add(LongPriceBar(cache_id=series.id, session_date=last, open=1, high=1, low=1,
                           close=1, status="VALID"))
    guest_process()
    a = client(A)
    mine = done(answered(a, a.post("/api/v1/analyses", json=params(
        benchmark="SPY", sector_benchmark=None)), guest_process))["id"]
    guest_process(False)
    token = PLANNING.set(True)
    try:
        with session() as s, s.begin():
            request = s.get(AnalysisRequest, mine)
            stock = s.scalar(select(Security).where(Security.symbol == "AAPL"))
            data = s.scalar(select(GuestPriceCache).where(GuestPriceCache.security_id == stock.id))
            reference = benchmark_snapshot(request.params, stock, s)
            assert reference["dataset_id"] == series.id
            depends = benchmark_dependency(s, reference, [(start, last)])["price_dependency"]
            assert (depends["cache_id"], depends["row_count"]) == (series.id, 1)
            before = planner.research_input_key(request, data, stock, reference)
            # The series revised in place is a new input.
            s.get(LongPriceSeries, series.id).fetched_at = now()
            s.flush()
            assert planner.research_input_key(request, data, stock, reference) != before
    finally:
        PLANNING.reset(token)


def test_the_owners_request_ids_are_not_a_guests(guest_process):
    guest_process(False)
    prices()
    refused = client().post("/api/v1/analyses", json=params(request_id="guest-x-example"))
    assert refused.status_code == 409 and code(refused) == "common.request_id_reserved"


def test_a_guest_reads_the_research_the_seasonal_pages_open_with(guest_process):
    from iirp.analysis import seasonal_defaults
    from iirp.jobs.batches import defaults
    from iirp.market.long_prices import final_session
    from iirp.models import CollectionStrategy, now

    from tests.analysis.test_seasonality import store
    # Bars through the latest final session: a round waits for that day's bar in the hours
    # after the close, so older bars would open none at that time of day.
    for symbol in ("SPY", "QQQ", "^GSPC"):
        store(symbol, date(2016, 1, 1), final_session())
    with session() as s, s.begin():
        defaults(s)
        s.get(CollectionStrategy, "market").enabled = True
        made = seasonal_defaults.keep(s, "monthly", now()).id
    guest_process()
    # An anonymous guest reads it: an automatic batch, through the guest role.
    answer = client().get("/api/v1/analyses/default", params={"kind": "monthly"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["analysis"]["id"] == made
    assert answer.json()["analysis"]["params"]["tickers"] == ["SPY", "QQQ"]
    assert client().get("/api/v1/analyses/default", params={"kind": "interval"}).json() == {
        "analysis": None}
