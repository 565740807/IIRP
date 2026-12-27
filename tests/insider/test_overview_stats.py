"""The overview's totals: drawn from the rows its lists show, by side, plan and sector."""

from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from iirp.api.app import app
from iirp.db import session
from iirp.insider.overview import overview
from iirp.models import WatchlistItem, now

from tests.insider.test_overview import AT, DAY, read, seed
from tests.insider.test_overview_prices import quote
from tests.insider.test_sector_activity import companies, member
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

YESTERDAY = AT - timedelta(days=1)


def mixed():
    """Two companies, three filers, both sides, a plan sale and a suspect price."""
    with session() as s, s.begin():
        seed(s, issuer="0000000101", ticker="AAA", owners=("0000000201", "0000000202"),
             price="10", shares="100", roles={"is_officer": "1", "officer_title": "CEO"})
        seed(s, issuer="0000000101", ticker="AAA", owners=("0000000201",), price="2272653",
             shares="1000")
        seed(s, issuer="0000000101", ticker="AAA", owners=("0000000203",), code="S",
             price="10", shares="300", plan=True)
        seed(s, issuer="0000000102", ticker="BBB", owners=("0000000203",), code="S",
             price="20", shares="50", day=DAY - timedelta(days=10))
        seed(s, issuer="0000000102", ticker="BBB", owners=("0000000204",), price="5",
             shares="40", roles={"is_director": "1"})
        quote(s, "AAA", "10")


def by_hand(result):
    """Each side's totals as the company list gives them."""
    items = result["companies"]["items"]
    assert len(items) == result["companies"]["total"]
    sides = {}
    for side in ("buy", "sell"):
        rows = [item for item in items if item[f"{side}_amount"] is not None]
        sides[side] = (str(sum((Decimal(item[f"{side}_amount"]) for item in rows), Decimal(0))),
                       len(rows))
    return sides


def test_totals_count_the_rows_of_the_lists():
    mixed()
    result = read()
    stats = result["stats"]
    buy, sell = stats["buy"], stats["sell"]
    # The suspect AAA purchase counts as a trade and a filer, never in the amount.
    assert (buy["amount"], buy["trades"], buy["people"], buy["companies"]) == ("1200.00", 3, 3, 2)
    assert buy["price_mismatch_rows"] == 1 and buy["plan_trades"] == 0
    assert (sell["amount"], sell["trades"], sell["people"], sell["companies"]) == ("4000.00", 2, 1, 2)
    assert (sell["plan_amount"], sell["plan_trades"]) == ("3000.00", 1)
    assert stats["net_amount"] == "-2800.00"
    hand = by_hand(result)
    assert Decimal(hand["buy"][0]) == Decimal(buy["amount"]) and hand["buy"][1] == buy["companies"]
    assert Decimal(hand["sell"][0]) == Decimal(sell["amount"]) and hand["sell"][1] == sell["companies"]
    assert result["large_buys"]["total"] + buy["price_mismatch_rows"] == buy["trades"]
    assert result["large_sales"]["total"] == sell["trades"]
    assert (stats["basis"], stats["start_date"], stats["end_date"]) == ("trade_date", "2026-09-09", "2026-10-08")
    assert stats["latest_filing_day"] is None


@pytest.mark.parametrize("filters,buy,sell", [
    ({"exclude_plans": True}, ("1200.00", 3), ("1000.00", 1)),
    ({"min_amount": Decimal(500)}, ("1000.00", 1), ("4000.00", 2)),
    ({"role": "director"}, ("200.00", 1), (None, 0)),
    ({"role": "executive"}, ("1000.00", 1), (None, 0)),
    ({"days": 7}, ("1200.00", 3), ("3000.00", 1)),
])
def test_totals_follow_every_filter(filters, buy, sell):
    mixed()
    result = read(**filters)
    stats = result["stats"]
    assert (stats["buy"]["amount"], stats["buy"]["trades"]) == buy
    assert (stats["sell"]["amount"], stats["sell"]["trades"]) == sell
    hand = by_hand(result)
    assert Decimal(hand["buy"][0]) == Decimal(buy[0] or 0)
    assert Decimal(hand["sell"][0]) == Decimal(sell[0] or 0)
    if filters.get("exclude_plans"):
        assert stats["sell"]["plan_trades"] == 0


def test_totals_follow_the_index_watchlist_and_size_filters():
    mixed()
    with session() as s, s.begin():
        member(s, "BBB", "Energy", "Integrated Oil & Gas")
        s.add(WatchlistItem(ticker="AAA", added_at=now()))
    stats = read(index="sp500")["stats"]
    assert (stats["buy"]["amount"], stats["sell"]["amount"]) == ("200.00", "1000.00")
    assert stats["buy"]["companies"] == stats["sell"]["companies"] == 1
    stats = read(watchlist=True)["stats"]
    assert (stats["buy"]["amount"], stats["buy"]["trades"], stats["sell"]["amount"]) == ("1000.00", 2, "3000.00")
    # BBB's newest counted trade price is 5: below a minimum price of 8.
    stats = read(min_price=Decimal(8))["stats"]
    assert (stats["buy"]["companies"], stats["sell"]["companies"]) == (1, 1)
    assert (stats["buy"]["amount"], stats["sell"]["amount"]) == ("1000.00", "3000.00")


def test_today_counts_the_trades_filed_today_whatever_their_trade_day():
    with session() as s, s.begin():
        # Traded three days ago, filed today: new today.
        seed(s, issuer="0000000101", ticker="AAA", day=DAY - timedelta(days=3), accepted=AT)
        # Traded and filed yesterday: in the last seven days, not today.
        seed(s, issuer="0000000102", ticker="BBB", day=DAY - timedelta(days=1),
             accepted=YESTERDAY, price="20")
        # Traded today, filed only tomorrow: not filed yet today.
        seed(s, issuer="0000000103", ticker="CCC", day=DAY, accepted=AT + timedelta(days=1),
             price="30")
    today = read(days="today")
    stats = today["stats"]
    assert [item["ticker"] for item in today["large_buys"]["items"]] == ["AAA"]
    assert (stats["buy"]["amount"], stats["buy"]["trades"]) == ("1000.00", 1)
    assert (stats["basis"], stats["start_date"], stats["end_date"]) == ("accepted", "2026-10-08", "2026-10-08")
    # By trade day, yesterday's filing is in the last seven days.
    week = {item["ticker"] for item in read(days=7)["large_buys"]["items"]}
    assert {"AAA", "BBB"} <= week


def test_today_uses_the_us_eastern_day_of_acceptance():
    with session() as s, s.begin():
        # 23:30 Eastern the evening before (03:30 UTC on the day): yesterday's filing.
        seed(s, issuer="0000000101", ticker="AAA", day=DAY - timedelta(days=1),
             accepted=AT.replace(hour=3, minute=30))
        seed(s, issuer="0000000102", ticker="BBB", day=DAY - timedelta(days=1),
             accepted=AT.replace(hour=4, minute=30))
    assert [item["ticker"] for item in read(days="today")["large_buys"]["items"]] == ["BBB"]


def test_an_empty_today_names_the_latest_filing_day():
    with session() as s, s.begin():
        seed(s, day=DAY - timedelta(days=3), accepted=AT - timedelta(days=2))
    stats = read(days="today")["stats"]
    assert stats["buy"]["trades"] == 0 and stats["buy"]["amount"] is None
    assert stats["net_amount"] is None
    assert stats["latest_filing_day"] == "2026-10-06"
    with session() as s, s.begin():
        seed(s, issuer="0000000102", ticker="BBB", accepted=AT)
    # Filed today, but left out by the filter: today has filings.
    stats = read(days="today", role="director")["stats"]
    assert stats["buy"]["trades"] == 0 and stats["latest_filing_day"] == "2026-10-08"


def test_sector_shares_and_unclassified():
    companies()
    stats = read()["stats"]
    sectors = {item["id"]: item for item in stats["sectors"]}
    assert len(sectors) == 12
    # Buys 1000 NVDA + 300 ARM (technology), 100 XOMX (energy); sales 500 BRK-B, 200 ZZZ.
    # The largest gross amount first; unclassified last, after the sectors without trades.
    assert [item["id"] for item in stats["sectors"][:3]] == [
        "information_technology", "financials", "energy"]
    assert stats["sectors"][-1]["id"] == "unclassified"
    technology = sectors["information_technology"]
    assert (technology["buy_amount"], technology["buy_share"], technology["companies"]) == ("1300.00", "92.86", 2)
    assert technology["sell_share"] is None
    assert (sectors["financials"]["sell_share"], sectors["unclassified"]["sell_share"]) == ("71.43", "28.57")
    assert sectors["utilities"]["companies"] == 0 and sectors["utilities"]["buy_amount"] is None
    groups = {(item["sector"], item["id"]): item for item in stats["groups"]}
    assert groups[("information_technology", "semiconductors")]["buy_amount"] == "1000.00"
    # ARM has a sector from Yahoo but no GICS sub-industry.
    assert groups[("information_technology", "ungrouped")]["buy_amount"] == "300.00"
    assert ("unclassified", "ungrouped") not in groups


def test_a_chosen_sector_breaks_down_by_its_industry_groups():
    companies()
    stats = read(sector="information_technology")["stats"]
    assert stats["buy"]["amount"] == "1300.00" and stats["sell"]["trades"] == 0
    assert [(item["id"], item["buy_share"]) for item in stats["groups"]] == [
        ("semiconductors", "76.92"), ("ungrouped", "23.08")]
    assert [item["id"] for item in stats["sectors"] if item["companies"]] == ["information_technology"]


def test_today_is_a_period_of_the_endpoint():
    with TestClient(app) as client:
        response = client.get("/api/v1/insider/overview", params={"days": "today"})
        assert response.status_code == 200 and response.json()["stats"]["basis"] == "accepted"
        for value in ("1", "7.0", "yesterday"):
            assert client.get("/api/v1/insider/overview", params={"days": value}).status_code == 422


def test_totals_without_trades():
    with session() as s:
        stats = overview(s, at=AT)["stats"]
    assert stats["buy"] == {"amount": None, "trades": 0, "people": 0, "companies": 0,
                            "plan_amount": None, "plan_trades": 0, "amount_estimated": False,
                            "price_mismatch_rows": 0}
    assert stats["groups"] == [] and all(item["companies"] == 0 for item in stats["sectors"])
