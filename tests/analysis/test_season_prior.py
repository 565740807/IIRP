"""A month's estimated chance to rise: the stock's up years shrunk toward its peers' prior.

The members' bars are the seasonality tests' synthetic series; starting them on different
days shifts their pattern, so the members' months differ.
"""

import random
from datetime import date, datetime, timedelta, timezone
from math import lgamma

from fastapi.testclient import TestClient
from iirp.analysis import season_prior
from iirp.db import session
from iirp.jobs import idle
from iirp.models import IndexConstituent, IndexMembership, PageSnapshot, Security, SourcePoll
from sqlalchemy import select

from tests.analysis.test_seasonality import AT, read, store
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

TECH = ("AAA", "BBB", "CCC", "DDD")


def _loglik(cells, a, b):
    return sum(lgamma(k + a) + lgamma(n - k + b) - lgamma(n + a + b)
               - lgamma(a) - lgamma(b) + lgamma(a + b) for k, n in cells)


def test_the_fit_is_the_grid_maximum_of_the_beta_binomial_likelihood():
    rng = random.Random(3)
    for _ in range(4):
        cells = []
        for _ in range(60):
            p, n = rng.betavariate(6, 5), rng.randint(1, 10)
            cells.append((sum(rng.random() < p for _ in range(n)), n))
        a, b = season_prior.fit(cells)
        best = max(((m * k, (1 - m) * k) for k in season_prior.SIZES for m in season_prior.MEANS),
                   key=lambda pair: _loglik(cells, *pair))
        assert abs(_loglik(cells, a, b) - _loglik(cells, *best)) < 1e-9


def test_the_grid_bounds_how_far_the_prior_pulls():
    # No spread beyond chance: the prior's weight stops at the grid's largest α + β.
    a, b = season_prior.fit([(5, 10)] * 40)
    assert round(a + b) == 2000 and abs(a / (a + b) - 0.5) < 1e-9
    # All or nothing: the smallest α + β, so the stock's own years decide.
    a, b = season_prior.fit([(10, 10)] * 20 + [(0, 10)] * 20)
    assert abs(a + b - 0.5) < 1e-9
    assert season_prior.fit([(0, 0)]) == (1.0, 1.0)


def test_a_small_sector_and_a_stock_without_one_use_every_stock_in_the_month(monkeypatch):
    monkeypatch.setattr(season_prior, "MIN_STOCKS", 3)
    cells = [{"month": month, "sector": sector, "up": up, "n": 10, "median": "0.01"}
             for month in range(1, 13)
             for sector, up in (("tech", 6), ("tech", 7), ("tech", 8), ("energy", 2))]
    priors = season_prior.priors(cells)
    assert set(priors[0]["sectors"]) == {"tech"} and priors[0]["all"]["stocks"] == 4
    data = {"months": priors}
    tech = season_prior.estimate(data, {"month": 1, "up": 7, "n": 10}, "tech")
    energy = season_prior.estimate(data, {"month": 1, "up": 2, "n": 10}, "energy")
    fund = season_prior.estimate(data, {"month": 1, "up": 2, "n": 10}, None)
    assert tech["peer"] == "sector" and energy["peer"] == fund["peer"] == "all"
    assert energy == fund
    prior = priors[0]["all"]
    chance = (2 + prior["alpha"]) / (10 + prior["alpha"] + prior["beta"])
    assert fund["up_chance"] == f"{chance:.4f}"
    assert tech["peer_median"] == "0.010000"


def _members():
    with session() as s, s.begin():
        for ticker in (*TECH, "ENE"):
            s.add(IndexMembership(index_name="sp500", ticker=ticker, joined_on=date(2015, 1, 2)))
            s.add(IndexConstituent(
                index_name="sp500", ticker=ticker, name=ticker, classification="GICS",
                industry="Energy" if ticker == "ENE" else "Information Technology",
                updated_at=AT))
    for offset, ticker in enumerate((*TECH, "ENE")):
        store(ticker, date(2015, 1, 2) + timedelta(days=3 * offset))
    store("XLK", date(2015, 1, 2))
    with session() as s, s.begin():
        s.scalar(select(Security).where(Security.symbol == "XLK")).instrument = "ETF"


def _without_estimates(study):
    plain = dict(study)
    for name in ("this_month", "next_month"):
        plain[name] = {k: v for k, v in study[name].items() if k != "estimate"}
    plain["months"] = [{k: v for k, v in item.items() if k != "estimate"}
                       for item in study["months"]]
    return plain


def test_the_card_adds_estimates_beside_unchanged_counts(monkeypatch):
    monkeypatch.setattr(season_prior, "MIN_STOCKS", 3)
    _members()
    before = {code: read(code) for code in ("AAA", "ENE", "XLK")}
    assert "estimate" not in before["AAA"]["this_month"]
    with session() as s:
        data = season_prior.compute(s, AT)
    assert data["years"] == [2016, 2025] and data["stocks"] == 5
    with session() as s, s.begin():
        season_prior._save(s, AT, data)
    for code, old in before.items():
        new = read(code)
        assert _without_estimates(new) == old
        assert new["this_month"] == new["months"][9]
    tech = read("AAA")["this_month"]
    prior = data["months"][9]["sectors"]["information_technology"]
    chance = (tech["up"] + prior["alpha"]) / (tech["n"] + prior["alpha"] + prior["beta"])
    assert tech["estimate"] == {
        "up_chance": f"{chance:.4f}", "peer": "sector",
        "peer_up_chance": f"{prior['alpha'] / (prior['alpha'] + prior['beta']):.4f}",
        "peer_median": prior["median"]}
    assert read("ENE")["this_month"]["estimate"]["peer"] == "all"
    assert read("XLK")["this_month"]["estimate"]["peer"] == "all"
    from iirp.api.app import app

    # The page reads at the time of the estimates, whatever year the test runs in.
    monkeypatch.setattr("iirp.analysis.seasonality.now", lambda: AT)
    with TestClient(app) as client:
        body = client.get("/api/v1/securities/AAA/seasonality").json()
    assert body["months"][0]["estimate"]["peer"] == "sector"
    assert body["months"][0]["up"] == before["AAA"]["months"][0]["up"]


def test_the_priors_are_fitted_once_a_month_for_the_card_window():
    data = {"years": [2016, 2025], "stocks": 0, "months": season_prior.priors([])}
    with session() as s, s.begin():
        assert season_prior._due_now(s, AT)
        season_prior._save(s, AT, data)
    with session() as s, s.begin():
        assert not season_prior._due_now(s, AT)
        assert season_prior._due_now(s, AT + timedelta(days=5))  # November
        later = datetime(2027, 1, 2, 3, tzinfo=timezone.utc)  # Next year: a new window.
        assert season_prior.key(season_prior.window(later)) == "season_prior:2017-2026"
        season_prior._save(s, later, {**data, "years": [2017, 2026]})
    with session() as s:
        assert s.scalars(select(PageSnapshot.key).where(
            PageSnapshot.kind == season_prior.KIND)).all() == ["season_prior:2017-2026"]


def test_a_round_saves_under_the_idle_lease_and_frees_it(monkeypatch):
    evening = datetime(2026, 11, 3, 1, tzinfo=timezone.utc)  # Monday evening in New York.
    monkeypatch.setattr(season_prior, "now", lambda: evening)
    monkeypatch.setattr(idle, "now", lambda: evening)
    monkeypatch.setattr(idle, "rules", lambda *_: None)
    store("AAA", date(2016, 1, 4))
    with session() as s, s.begin():
        s.add(IndexMembership(index_name="sp500", ticker="AAA", joined_on=date(2015, 1, 2)))
    season_prior.run(lambda: False)
    with session() as s:
        row = s.get(PageSnapshot, "season_prior:2016-2025")
        assert row.inputs == {"month": "2026-11"} and row.data["stocks"] == 1
        january = row.data["months"][0]
        assert january["sectors"] == {} and january["all"]["stocks"] == 1
        assert (s.get(SourcePoll, idle.KEY).catchup or {}).get("holder") is None
        assert s.get(SourcePoll, season_prior.KIND).next_poll_at > evening
