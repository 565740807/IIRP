"""Insider trades in today's shares after a split: rows, checks, totals and notes."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from iirp.db import session
from iirp.insider import entities
from iirp.insider.common import _group_date
from iirp.insider.entities import read_entity_history
from iirp.insider.feed import feed as read_feed
from iirp.insider.prices import feed_prices
from iirp.insider.splits import adjust
from iirp.insider.summary import insider_summary
from iirp.insider.transactions import transaction_detail
from iirp.insider.views import _refresh_groups
from iirp.market.split_reads import saved_splits
from iirp.market.splits import Saved, as_shares
from iirp.models import LongPriceBar, LongPriceSeries, PriceCache, PriceCacheBar, Security, now
from sqlalchemy import select

from tests.insider.test_overview import AT, DAY, read, seed
from tests.insider.test_overview_prices import quote
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

SPLIT_DAY = DAY - timedelta(days=3)
TRADED = DAY - timedelta(days=7)
# One fifteenth as Yahoo saves it: a 1-for-15 reverse split.
FIFTEENTH = Decimal("0.066666666667")


def long_series(s, symbol, splits, start=date(2026, 1, 2)):
    """A long-term series from ``start`` with a bar on each split day."""
    security = s.scalar(select(Security).where(Security.symbol == symbol))
    if security is None:
        security = Security(symbol=symbol)
        s.add(security)
        s.flush()
    series = LongPriceSeries(symbol=symbol, security_id=security.id, retain_from=start,
                             start_date=start)
    s.add(series)
    s.flush()
    for day, ratio in splits.items():
        s.add(LongPriceBar(cache_id=series.id, session_date=day, open=1, high=1, low=1, close=1,
                           splits=ratio, status="VALID"))
    s.flush()


def rows(*days, price="800", shares="100"):
    return [{"ticker": "SPLT", "transaction_date": day.isoformat(), "price": price,
             "price_per_share": price, "shares": shares, "shares_after": "1000",
             "shares_before": "900", "amount": "80000"} for day in days]


def adjusted(found, splits):
    return adjust(found, {"SPLT": splits}, symbol=lambda row: row["ticker"],
                  day=lambda row: row["transaction_date"])


def test_a_split_after_the_trade_day_divides_prices_and_multiplies_shares():
    splits = Saved(date(2026, 1, 2), ((SPLIT_DAY, Decimal(8)),))
    [row] = adjusted(rows(TRADED), splits)
    assert (row["price"], row["price_per_share"]) == ("100", "100")
    assert (row["shares"], row["shares_after"], row["shares_before"]) == ("800", "8000", "7200")
    assert row["amount"] == "80000"
    assert row["split"] == {"factor": "8", "events": [{"date": SPLIT_DAY.isoformat(),
                                                       "ratio": "8", "new": 8, "old": 1}],
                            "reported_price": "800", "reported_shares": "100",
                            "reported_shares_after": "1000"}


def test_reverse_and_successive_splits_multiply_and_the_split_day_is_already_new():
    reverse = Saved(date(2026, 1, 2), ((SPLIT_DAY, FIFTEENTH),))
    [row] = adjusted(rows(TRADED, price="1", shares="1500"), reverse)
    assert (row["price"], row["shares"]) == ("15", "100")
    assert (row["split"]["events"][0]["new"], row["split"]["events"][0]["old"]) == (1, 15)
    successive = Saved(date(2026, 1, 2), ((TRADED, Decimal(2)), (SPLIT_DAY, Decimal(3))))
    before, on_first, on_second = adjusted(
        rows(TRADED - timedelta(days=1), TRADED, SPLIT_DAY, price="600"), successive)
    assert (before["price"], before["shares"], before["split"]["factor"]) == ("100", "600", "6")
    assert [event["ratio"] for event in before["split"]["events"]] == ["2", "3"]
    assert (on_first["price"], on_first["split"]["factor"]) == ("200", "3")
    assert on_second["price"] == "600" and "split" not in on_second


def test_a_spin_off_ratio_adjusts_like_the_bars_and_twice_changes_nothing():
    splits = Saved(date(2026, 1, 2), ((SPLIT_DAY, Decimal("1.253")),))
    [row] = adjusted(rows(TRADED, price="125.3", shares="1000"), splits)
    assert (row["price"], row["shares"]) == ("100", "1253")
    assert (row["split"]["events"][0]["new"], row["split"]["events"][0]["old"]) == (None, None)
    assert adjusted([row], splits)[0]["price"] == "100"


@pytest.mark.parametrize(("ratio", "shares"), [("8", (8, 1)), ("1.5", (3, 2)), ("0.25", (1, 4)),
                                                ("0.333333333333", (1, 3)), ("1.253", None),
                                                ("6.665", None)])
def test_a_ratio_as_new_and_old_shares(ratio, shares):
    assert as_shares(Decimal(ratio)) == shares


def test_a_trade_before_the_saved_bars_or_without_bars_stays_as_filed():
    splits = Saved(SPLIT_DAY - timedelta(days=1), ((SPLIT_DAY, Decimal(8)),))
    [row] = adjusted(rows(TRADED), splits)
    assert row["price"] == "800" and "split" not in row
    [row] = adjust(rows(TRADED), {}, symbol=lambda row: row["ticker"],
                   day=lambda row: row["transaction_date"])
    assert row["price"] == "800" and "split" not in row


def test_saved_splits_prefer_the_long_series_and_skip_expired_caches():
    with session() as s, s.begin():
        long_series(s, "SPLT", {SPLIT_DAY: 8})
        for symbol, hours, ratio in (("SPLT", 1, 2), ("CACH", 1, 4), ("OLD", -1, 5)):
            security = s.scalar(select(Security).where(Security.symbol == symbol))
            if security is None:
                security = Security(symbol=symbol)
                s.add(security)
                s.flush()
            cache = PriceCache(security_id=security.id, start_date=date(2026, 5, 1),
                               end_date=DAY, complete_through=DAY,
                               expires_at=now() + timedelta(hours=hours))
            s.add(cache)
            s.flush()
            s.add(PriceCacheBar(cache_id=cache.id, session_date=SPLIT_DAY, close=1,
                                splits=ratio, status="VALID"))
    with session() as s:
        found = saved_splits(s, ["SPLT", "CACH", "OLD", "NONE", None])
    assert found == {"SPLT": Saved(date(2026, 1, 2), ((SPLIT_DAY, Decimal(8)),)),
                     "CACH": Saved(date(2026, 5, 1), ((SPLIT_DAY, Decimal(4)),))}


def test_overview_checks_and_shows_trades_in_todays_shares():
    with session() as s, s.begin():
        seed(s, issuer="0000000101", ticker="SPLT", price="1000", shares="100", day=TRADED,
             data={"shares_after": "500"})
        seed(s, issuer="0000000102", ticker="RVRS", price="1", shares="1500", day=TRADED)
        long_series(s, "SPLT", {SPLIT_DAY: 10})
        long_series(s, "RVRS", {SPLIT_DAY: FIFTEENTH})
        quote(s, "SPLT", "100")
        quote(s, "RVRS", "15")
    trades = {item["ticker"]: item for item in read()["large_buys"]["items"]}
    split, reverse = trades["SPLT"], trades["RVRS"]
    assert split["price"]["price"] == "100.00" and split["price"]["price_check"] == "ok"
    assert split["shares"] == "1000" and split["amount"] == "100000.00"
    assert split["split"]["factor"] == "10" and split["split"]["reported_price"] == "1000"
    assert split["split"]["reported_shares"] == "100"
    assert reverse["price"]["price"] == "15.00" and reverse["price"]["price_check"] == "ok"
    assert reverse["shares"] == "100" and reverse["amount"] == "1500.00"


def test_company_headline_summary_and_record_are_in_todays_shares(monkeypatch):
    with session() as s, s.begin():
        first = seed(s, price="1000", shares="100", day=TRADED, code="S", data={"ticker": "TEST"})
        seed(s, price="100", shares="50", code="S", owners=("0000000201",))
        long_series(s, "TEST", {SPLIT_DAY: 10})
        quote(s, "TEST", "100")
    monkeypatch.setattr(entities, "_immutable_rows", lambda s, references: [])
    with session() as s, s.begin():
        data = read_entity_history(s, "company", "0000000100", (DAY - timedelta(days=30))
                                   .isoformat(), DAY.isoformat(), limit=1)["data"]
        summary = insider_summary(s, "0000000100", at=AT)
    [sell] = data["headline"]
    assert sell["price_mismatch_rows"] == 0 and sell["message"] is None
    assert sell["shares"] == "1050" and Decimal(sell["known_amount"]) == 105000
    filing = next(item for item in summary["filings"] if item["transaction_id"] == first.id)
    [side] = filing["sides"]
    assert (side["shares"], side["average"]) == ("1000", "100.00")
    assert side["split"]["factor"] == "10"
    assert (side["split"]["reported_shares"], side["split"]["reported_price"]) == ("100",
                                                                                 "1000.00")
    assert summary["sell"]["amount"] == "105000.00"
    record = transaction_detail(first.id)["data"]["transaction"]
    assert (record["price"], record["shares"]) == ("100", "1000")
    assert record["split"]["reported_price"] == "1000"


@pytest.mark.parametrize("accepted", [AT - timedelta(days=6), AT])
def test_feed_rows_and_price_lines_are_in_todays_shares(accepted):
    """Filed before or after the split, a trade before it is in that day's shares."""
    with session() as s, s.begin():
        event = seed(s, issuer="0000000101", ticker="SPLT", data={"ticker": "SPLT"},
                     price="1000", shares="100", day=TRADED, accepted=accepted)
        long_series(s, "SPLT", {SPLIT_DAY: 10})
        quote(s, "SPLT", "100")
        _refresh_groups(s, {("0000000101", _group_date(event))})
    with session() as s, s.begin():
        [group] = read_feed(s)["groups"]
        [line] = feed_prices(s, [group["revision_id"]])["items"].values()
    [row] = group["transactions"]
    assert (row["price"], row["shares"], row["split"]["factor"]) == ("100", "1000", "10")
    assert group["summary"][0]["shares"] == "1000"
    assert line["price"] == "100.00" and line["price_check"] == "ok"
    assert line["change_percent"] == "0.00" and line["amount"] == "100000.00"
