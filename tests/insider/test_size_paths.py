"""A trade worth more than its company (``overview.size_checked``) is left out of every Insider
amount: the company summary and page headline, a person's headline, the watchlist marks and
new trades, the sector totals and the feed's lines; a share count that a row contradicts is no
count."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from iirp.analysis.calendar import ET
from iirp.db import session
from iirp.insider import entities
from iirp.insider.activity import activity, new_trades, sector_activity
from iirp.insider.entities import read_entity_history
from iirp.insider.feed import feed as read_feed
from iirp.insider.prices import feed_prices
from iirp.insider.summary import insider_summary
from iirp.insider.views import _refresh_groups
from iirp.models import CompanyShares, IndexConstituent, StockSize, WatchlistItem, now
from iirp.watchlist import since

from tests.insider.test_overview import AT, DAY, read, seed
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

COMPANY, BUYER, OTHER = "0000000003", "0000000200", "0000000201"


def count(s, shares, cik=COMPANY):
    s.add(CompanyShares(cik=cik, shares=shares, as_of=date(2026, 9, 30), source="cover",
                        accession="A", updated_at=AT))


def series(s, day=DAY):
    """The code's saved series: 1M shares closing at $10, a $10M cap."""
    s.add(StockSize(symbol="OTC", cik=COMPANY, close=10, close_on=day, dollar_volume=10_000,
                    shares=1_000_000, shares_source="cover", shares_as_of=date(2026, 9, 30),
                    market_cap=10_000_000, computed_at=AT))


def company(day=DAY, accepted=AT):
    """A $10M company (``series``). The buyer's 200,000 shares at $1,000 ($200M, 20× the cap)
    are suspect; another filer's 200,000 at $40 count."""
    with session() as s, s.begin():
        series(s, day)
        s.add(IndexConstituent(index_name="sp500", ticker="OTC", cik=COMPANY, name="OTC",
                               industry="Energy", sub_industry="Integrated Oil & Gas",
                               classification="GICS", updated_at=now()))
        seed(s, issuer=COMPANY, ticker="OTC", price="1000", shares="200000",
             day=day - timedelta(days=2), accepted=accepted, owners=(BUYER,))
        seed(s, issuer=COMPANY, ticker="OTC", price="40", shares="200000",
             day=day - timedelta(days=1), accepted=accepted, owners=(OTHER,))
        seed(s, issuer=COMPANY, ticker="OTC", price="10", shares="100", day=day,
             accepted=accepted, owners=("0000000202",))


def test_the_company_summary_leaves_it_out():
    company()
    with session() as s:
        result = insider_summary(s, COMPANY, at=AT)
    assert result["buy"]["trades"] == 3 and result["buy"]["amount"] == "8001000.00"
    assert result["price_mismatch_rows"] == 1


def test_the_watchlist_mark_and_its_traders_leave_it_out():
    company()
    with session() as s:
        [item] = activity(s, ["OTC"], at=AT)["items"].values()
    assert (item["buy"]["amount"], item["price_mismatch_rows"]) == ("8001000.00", 1)
    assert {trader["id"]: trader["amount"] for trader in item["traders"]}[BUYER] is None


def test_the_sector_totals_leave_it_out():
    company()
    with session() as s:
        sectors = {item["id"]: item for item in sector_activity(s, at=AT)["sectors"]}
    energy = sectors["energy"]
    assert (energy["buy_amount"], energy["net_amount"]) == ("8001000.00", "8001000.00")
    assert energy["price_mismatch_rows"] == 1


def test_the_watchlist_news_line_leaves_it_out():
    company()
    with session() as s, s.begin():
        s.add(WatchlistItem(ticker="OTC", added_at=AT - timedelta(days=20)))
    with session() as s:
        [item] = new_trades(s, since(s), at=AT)
    lines = {line["owners"][0]["id"]: line for line in item["traders"]}
    assert lines[BUYER]["amount"] is None and lines[BUYER]["price_mismatch"] is True
    assert item["amounts"]["buy"] == "8001000.00"


def test_the_feed_line_is_marked_and_keeps_its_filed_amount():
    """The feed reads today's sizes: the series has no close of the last weeks, so the cap is
    the saved count times the newest trade's price ($10M)."""
    company()
    with session() as s, s.begin():
        count(s, 1_000_000)
        _refresh_groups(s, {(COMPANY, DAY)})
    with session() as s, s.begin():
        [group] = read_feed(s)["groups"]
        lines = feed_prices(s, [group["revision_id"]])["items"].values()
    checks = sorted((line["price_check"], line["amount"], line["reported_amount"])
                    for line in lines)
    assert checks == [("outsized", None, "200000000.00"), ("unchecked", "1000.00", None),
                      ("unchecked", "8000000.00", None)]
    assert next(line for line in lines if line["price_check"] == "outsized")[
        "mismatch_ratio"] == "20"


def recent(days):
    day = now().astimezone(ET).date() - timedelta(days=days)
    return day, datetime.combine(day, time(18), tzinfo=ET)


def headline(monkeypatch, kind, identifier):
    monkeypatch.setattr(entities, "_immutable_rows", lambda s, references: [])
    end = now().astimezone(ET).date()
    with session() as s, s.begin():
        data = read_entity_history(s, kind, identifier, (end - timedelta(days=800)).isoformat(),
                                   end.isoformat(), limit=1)["data"]
    return {item["side"]: item for item in data["headline"]}


def test_the_company_and_person_headlines_leave_it_out(monkeypatch):
    company(*recent(10))
    totals = headline(monkeypatch, "company", COMPANY)["buy"]
    assert (Decimal(totals["known_amount"]), totals["price_mismatch_rows"]) == (8001000, 1)
    totals = headline(monkeypatch, "person", BUYER)["buy"]
    assert (totals["known_amount"], totals["price_mismatch_rows"]) == (None, 1)


def test_a_trade_older_than_a_year_is_not_checked_against_todays_cap(monkeypatch):
    """A large owner's sale two years ago at a far higher price is a real trade."""
    day, accepted = recent(400)
    with session() as s, s.begin():
        seed(s, issuer=COMPANY, ticker="OTC", price="1000", shares="200000", day=day,
             accepted=accepted, owners=(BUYER,))
        series(s, recent(0)[0])
    totals = headline(monkeypatch, "person", BUYER)["buy"]
    assert (Decimal(totals["known_amount"]), totals["price_mismatch_rows"]) == (200_000_000, 0)


def test_a_count_below_a_filers_holding_is_no_count():
    """A subsidiary's cover page of 10 shares (its parent took over the listing) under trades of
    millions, and a count filed in thousands (1,000 for a company whose filer holds 50,000):
    neither gives a market cap, so neither marks a trade."""
    with session() as s, s.begin():
        seed(s, issuer="0000000005", ticker="SUBS", price="50", shares="200000",
             data={"shares_after": "16586591"})
        count(s, 10, cik="0000000005")
        seed(s, issuer="0000000006", ticker="THOU", price="50", shares="900",
             day=DAY - timedelta(days=1), data={"shares_after": "50000"})
        seed(s, issuer="0000000006", ticker="THOU", price="10", shares="100",
             owners=("0000000201",))
        count(s, 1000, cik="0000000006")
    result = read()
    caps = {item["ticker"]: (item["market_cap"], item["price_mismatch_rows"])
            for item in result["companies"]["items"]}
    assert caps == {"SUBS": (None, 0), "THOU": (None, 0)}
    assert result["stats"]["buy"]["amount"] == "10046000.00"
