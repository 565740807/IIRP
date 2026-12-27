"""Each covered stock's checkup (iirp.checkup.compute) and its read (iirp.checkup.api).

Uses a disposable iirp_v1_test_* database; prices and SEC answers are synthetic or the saved
company facts samples, nothing is requested.
"""

import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from iirp.checkup import compute, fetch
from iirp.checkup.models import CheckupFinancials, CheckupState, StockCheckup
from iirp.db import session
from iirp.jobs import idle
from iirp.jobs.queue import claim
from iirp.market.splits import Saved
from iirp.models import (
    CollectionStrategy,
    IndexConstituent,
    Issuer,
    LongPriceBar,
    LongPriceSeries,
    Security,
    WatchlistItem,
    now,
)
from sqlalchemy import select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

SAMPLES = json.loads((Path(__file__).parent / "companyfacts_samples.json").read_text())
APPLE, JPMORGAN = "0000320193", "0000019617"
TODAY = date(2026, 12, 8)


def company(facts, *, member=True, financial=False, sector="information_technology",
            health_insurer=False):
    return {"symbol": "X", "member": member, "financial": financial, "sector": sector,
            "health_insurer": health_insurer,
            "sector_source": "sp500_gics", "facts": facts, "missing": {}, "session": None,
            "history": [], "financials": {"status": "ok"}}


def item(result, key):
    return next(entry for entry in result["items"] if entry["key"] == key)


def test_ranks_and_bars_among_the_members():
    companies = {f"{index:010d}": company({
        "accruals": (index / 100, "2026-09-30", "2026-11-01"),
        "momentum": (index / 10, "2026-12-07"),
        "net_income": (index - 3.0, "2026-09-30", "2026-11-01"),
        "liquidity": (index * 1e6, "2026-12-07"),
        "dilution": (0.11 if index == 5 else 0.0, "2026-10-20", "2026-11-01"),
    }) for index in range(1, 31)}
    companies["0000000099"] = company({"accruals": (0.5, "2026-09-30", "2026-11-01")},
                                      member=False)
    result = compute.judge(companies)
    top, bottom = result["0000000030"], result["0000000001"]
    # Accruals: the three highest of thirty are the top 10%.
    assert [result[f"{index:010d}"]["items"][2]["below"] for index in (27, 28, 30)] == [
        False, True, True]
    assert item(top, "accruals")["percentile"] == pytest.approx(29 / 30)
    assert item(top, "accruals")["group_size"] == 30
    assert item(bottom, "momentum")["below"] is True and item(top, "momentum")["below"] is False
    assert item(bottom, "net_income")["below"] is True
    assert item(result["0000000003"], "net_income")["below"] is True  # zero is not a profit
    assert item(result["0000000004"], "net_income")["below"] is False
    assert item(result["0000000019"], "liquidity")["below"] is True
    assert item(result["0000000020"], "liquidity")["below"] is False
    assert item(result["0000000005"], "dilution")["below"] is True
    # A company outside the S&P 500 is ranked against the members, not counted among them.
    outside = result["0000000099"]
    assert item(outside, "accruals")["percentile"] == pytest.approx(30 / 30)
    assert item(outside, "accruals")["below"] is True
    assert item(outside, "net_income") == {"key": "net_income", "bar": "not_positive",
                                           "compared": None, "state": "missing",
                                           "reason": "no_value"}
    assert top["below"] == 1 and top["judged"] == 5
    assert item(top, "accruals")["end"] == "2026-09-30"
    assert item(top, "momentum")["session"] == "2026-12-07"


def test_banks_are_not_judged_on_four_items_and_small_groups_are_not_ranked():
    companies = {f"{index:010d}": company({
        "leverage": (index / 10, "2026-09-30", "2026-11-01"),
        "cash_flow": (-1.0, "2026-09-30", "2026-11-01"),
    }, sector="utilities") for index in range(1, 6)}
    companies["0000000009"] = company({"leverage": (0.9, "2026-09-30", "2026-11-01"),
                                       "cash_flow": (-1.0, "2026-09-30", "2026-11-01")},
                                      financial=True, sector="financials")
    result = compute.judge(companies)
    small = item(result["0000000001"], "leverage")
    assert (small["below"], small["percentile"], small["reason"]) == (None, None, "small_group")
    assert item(result["0000000001"], "cash_flow")["below"] is True
    bank = result["0000000009"]
    assert {entry["key"] for entry in bank["items"] if entry["state"] == "not_applicable"} == {
        "cash_flow", "accruals", "leverage", "gross_profit"}
    assert bank["below"] == 0
    # Ten companies are enough to rank within a sector (twenty across the S&P 500).
    ten = {f"{index:010d}": company({"leverage": (index / 10, "2026-09-30", "2026-11-01")},
                                    sector="materials") for index in range(1, 11)}
    ranked = compute.judge(ten)
    assert item(ranked["0000000010"], "leverage")["below"] is True
    assert item(ranked["0000000009"], "leverage")["below"] is False
    assert item(ranked["0000000010"], "leverage")["percentile"] == pytest.approx(0.9)


def test_a_health_insurer_is_not_judged_on_gross_profit_nor_compared_with():
    gross = {"gross_profit": (0.5, "2026-09-30", "2026-11-01"),
             "leverage": (0.6, "2026-09-30", "2026-11-01")}
    companies = {f"{index:010d}": company(gross, sector="health_care") for index in range(1, 11)}
    companies["0000000099"] = company({**gross, "gross_profit": (1.3, "2026-09-30", "2026-11-01")},
                                      sector="health_care", health_insurer=True)
    result = compute.judge(companies)
    insurer = result["0000000099"]
    assert [entry["key"] for entry in insurer["items"] if entry["state"] == "not_applicable"] == [
        "gross_profit"]
    assert item(insurer, "leverage")["state"] == "ok"
    assert item(result["0000000001"], "gross_profit")["group_size"] == 10
    assert item(result["0000000001"], "leverage")["group_size"] == 11


@pytest.mark.parametrize(("symbol", "sub_industry", "group", "yahoo", "financial"), [
    ("JPM", "Diversified Banks", "banks", "Banks - Diversified", True),
    ("GS", "Investment Banking & Brokerage", "financial_services", "Capital Markets", True),
    ("SYF", "Consumer Finance", "financial_services", "Credit Services", True),
    ("STT", "Asset Management & Custody Banks", "financial_services", "Asset Management", True),
    ("BLK", "Asset Management & Custody Banks", "financial_services", "Asset Management", False),
    ("V", "Transaction & Payment Processing Services", "financial_services", "Credit Services",
     False),
    # Outside the S&P 500: Yahoo's industry.
    ("NOTIN", None, None, "Capital Markets", True), ("NOTIN", None, None, "Credit Services", False),
    ("NOTIN", None, None, "", False),
])
def test_which_companies_are_financial(symbol, sub_industry, group, yahoo, financial):
    assert compute._financial(symbol, sub_industry, group, sub_industry is not None,
                              yahoo) is financial


def test_price_facts_from_the_saved_bars():
    day = date(2025, 1, 1)
    bars = [(day + timedelta(days=index), Decimal(100 + index), Decimal(1_000_000), None)
            for index in range(260)]
    bars[200] = (bars[200][0], bars[200][1], bars[200][2], Decimal(1))
    found = compute.price_facts(bars)
    assert found["session"] == bars[-1][0]
    assert found["liquidity"] == pytest.approx(349.5 * 1e6)
    # The total return from 252 sessions back to 21 sessions back, the dividend reinvested.
    assert found["momentum"] == pytest.approx(338 / 107 * 301 / 300 - 1)
    assert found["volatility"] > 0
    assert compute.price_facts(bars[-100:])["momentum"] is None


def test_share_counts_compared_after_splits_and_stale_values_left_out():
    values = {"ttm": {"net_income": {"value": 5.0, "end": "2024-06-30", "filed": "2024-08-01"}},
              "shares": {"value": 400.0, "end": "2026-10-20", "filed": "2026-11-01"},
              "shares_prior": {"value": 100.0, "end": "2025-10-20", "filed": "2025-11-01"}}
    splits = Saved(date(2016, 1, 4), ((date(2026, 6, 1), Decimal(4)),))
    found = compute.financial_facts(values, splits, TODAY)
    assert found["dilution"] == (0.0, "2026-10-20", "2026-11-01")
    assert "net_income" not in found  # its year ended more than 15 months ago
    assert compute.financial_facts(values, None, TODAY)["dilution"] == (3.0, "2026-10-20",
                                                                        "2026-11-01")


def test_a_split_between_the_quarters_end_and_the_count_is_not_taken_twice():
    # 25 for 1 on 6 April: the first quarter's cover (20 April) counts the new shares already.
    splits = Saved(date(2016, 1, 4), ((date(2026, 4, 6), Decimal(25)),))
    quarters = [{"end": "2025-12-31", "shares": 32.0, "shares_basis": "2026-02-10"},
                {"end": "2026-03-31", "shares": 790.0, "shares_basis": "2026-04-20"},
                {"end": "2026-06-30", "shares": None}]
    assert [row["shares"] for row in compute._history(quarters, splits)] == [800.0, 790.0, None]


@pytest.mark.parametrize("kept", [True, False], ids=["basis kept", "read before it was"])
def test_a_restated_average_is_not_adjusted_for_the_split_again(kept):
    # Average shares of both years from the report filed after a 5 for 1 split in May.
    points = {"shares": {"value": 740.0, "end": "2026-09-30", "filed": "2026-10-28"},
              "shares_prior": {"value": 731.0, "end": "2025-09-30", "filed": "2026-10-28"}}
    if kept:
        points = {key: {**point, "basis": point["filed"]} for key, point in points.items()}
    splits = Saved(date(2016, 1, 4), ((date(2026, 5, 8), Decimal(5)),))
    values = {"ttm": {}, "shares_source": "average", **points}
    found = compute.financial_facts(values, splits, TODAY)
    assert found["dilution"][0] == pytest.approx(740 / 731 - 1)


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr("iirp.jobs.providers.sec_configured", lambda: True)
    monkeypatch.setattr(idle, "in_window", lambda at: True)
    monkeypatch.setattr(idle, "disk_low", lambda s: False)
    monkeypatch.setattr("iirp.jobs.idle.io_pressure", lambda s: 1.0)
    monkeypatch.setattr("iirp.jobs.operations.fetch_sec",
                        lambda url: json.dumps(SAMPLES[url.rsplit("CIK", 1)[1][:10]]).encode())
    with session() as s, s.begin():
        s.merge(CollectionStrategy(key="sec", enabled=True, options={}))
        for cik, ticker, name, sub in ((APPLE, "AAPL", "Apple", "Technology Hardware, Storage & "
                                        "Peripherals"), (JPMORGAN, "JPM", "JPMorgan",
                                                         "Diversified Banks")):
            s.add(Issuer(id=cik, name=name))
            security = Security(symbol=ticker, issuer_id=cik, instrument="EQUITY")
            s.add(security)
            s.flush()
            sector = "Information Technology" if ticker == "AAPL" else "Financials"
            s.add(IndexConstituent(index_name="sp500", ticker=ticker, cik=cik, name=name,
                                   industry=sector, sub_industry=sub, updated_at=now()))
            series = LongPriceSeries(symbol=ticker, security_id=security.id,
                                     retain_from=date(2016, 1, 1), end_date=TODAY)
            s.add(series)
            s.flush()
            s.add_all([LongPriceBar(cache_id=series.id, session_date=TODAY - timedelta(days=i),
                                    open=1, high=1, low=1, close=Decimal(200 - i / 2),
                                    volume=Decimal(10**8), status="VALID")
                       for i in range(270)])
        s.add(Issuer(id="0000000009", name="Elsewhere"))


def test_a_run_computes_the_covered_checkups(world):
    with session() as s, s.begin():
        fetch.schedule(s)
    fetch.run(claim({fetch.KIND}), lambda: False)
    with session() as s:
        saved = {row.issuer_id: row for row in s.scalars(select(StockCheckup))}
        assert set(saved) == {APPLE, JPMORGAN}
        state = s.get(CheckupState, 1).computed
        assert state["companies"] == 2 and state["inputs"]["session"] == str(TODAY)
        assert s.get(CheckupFinancials, APPLE).status == "ok"
    apple = saved[APPLE].payload
    assert apple["sector"] == "information_technology" and apple["member"] is True
    assert item(apple, "net_income")["below"] is False
    assert item(apple, "accruals")["reason"] == "small_group"
    assert item(apple, "liquidity")["below"] is False
    assert len(apple["history"]) == 20
    bank = saved[JPMORGAN].payload
    assert bank["financial"] is True and item(bank, "leverage")["state"] == "not_applicable"
    # Nothing changed: the next run computes nothing again.
    with session() as s, s.begin():
        s.add(WatchlistItem(ticker="NOPE"))
        assert not compute.due(s, compute.inputs(s, fetch.covered(s), fetch._today()))
