"""A company's six months of open-market Insider trades: figures, filings and the headline."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from iirp.analysis.calendar import ET
from iirp.api.app import app
from iirp.db import session
from iirp.insider import entities
from iirp.insider.entities import read_entity_history
from iirp.insider.summary import insider_summary
from iirp.insider.typed import typed_fields
from iirp.market import stock_quotes, yahoo
from iirp.messages import msg
from iirp.models import Batch, FilingOwner, Job, SourceObservation, TransactionEvent, now
from sqlalchemy import func, select

from tests.insider.test_overview import AT, DAY, seed
from tests.insider.test_overview_prices import bar, quote
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

COMPANY = "0000000100"
START = date(2026, 4, 8)  # six calendar months before DAY
PRICED = {"estimated": False, "missing_price_rows": 0}


def read(months=6):
    with session() as s:
        return insider_summary(s, COMPANY, months=months, at=AT)


def more(s, first, index, *, day=DAY, code="S", price="10", shares="100", plan=False):
    """Another row of the filing that ``first`` (made by ``seed``) belongs to."""
    data = {**first.data, "code": code, "direction": "A" if code == "P" else "D",
            "shares": shares, "price_per_share": price, "raw_10b5_1_flag": "1" if plan else "0"}
    relationships = list(s.scalars(select(FilingOwner.relationship)
                                   .where(FilingOwner.version_id == first.version_id)))
    s.add(TransactionEvent(issuer_id=first.issuer_id, accession=first.accession,
                           version_id=first.version_id, row_key=f"I:{index}",
                           transaction_date=day, accepted_at=first.accepted_at,
                           owner_ids=first.owner_ids, data=data, status=first.status,
                           **typed_fields(data, relationships)))
    s.flush()


def headline(monkeypatch):
    # Only the headline is compared; the synthetic filings have no source rows to page.
    monkeypatch.setattr(entities, "_immutable_rows", lambda s, references: [])
    with session() as s, s.begin():
        data = read_entity_history(s, "company", COMPANY, START.isoformat(), DAY.isoformat(),
                                   limit=1)["data"]
    return {item["side"]: item for item in data["headline"]}


def test_the_rows_and_numbers_are_the_headlines(monkeypatch):
    with session() as s, s.begin():
        seed(s, code="P", price="10", shares="100", owners=("0000000200", "0000000201"))
        seed(s, code="S", price="20", shares="30", owners=("0000000202",), day=START)
        seed(s, code="S", price="20", shares="10", owners=("0000000202",),
             day=DAY - timedelta(days=3))
        # None of these is an open-market purchase or sale of the range.
        seed(s, code="A", price="0", shares="500", owners=("0000000203",))
        seed(s, code="M", price="5", shares="50", owners=("0000000203",))
        seed(s, code="P", owners=("0000000204",), data={"table": "II"})
        seed(s, code="P", owners=("0000000205",), status="NEEDS_REVIEW")
        seed(s, code="P", owners=("0000000206",), visible=False)
        seed(s, code="S", owners=("0000000207",), day=START - timedelta(days=1))
        seed(s, code="S", owners=("0000000208",), day=DAY + timedelta(days=1))
        seed(s, issuer="0000000101", ticker="OTHER", owners=("0000000209",))
    result, totals = read(), headline(monkeypatch)
    assert (result["start_date"], result["end_date"]) == (START.isoformat(), DAY.isoformat())
    assert result["trades"] == sum(item["rows"] for item in totals.values()) == 3
    for side in ("buy", "sell"):
        assert result[side]["trades"] == totals[side]["rows"]
        assert result[side]["people"] == totals[side]["owners"]
        assert Decimal(result[side]["amount"]) == Decimal(totals[side]["known_amount"])
    assert result["buy"] == {"people": 2, "trades": 1, "amount": "1000.00", **PRICED}
    assert result["sell"] == {"people": 1, "trades": 2, "amount": "800.00", **PRICED}
    assert result["trade_days"] == 3 and result["last_date"] == DAY.isoformat()
    assert result["filing_count"] == 3 and len(result["filings"]) == 3


def test_a_filing_over_several_days_is_one_line_with_its_totals():
    with session() as s, s.begin():
        first = seed(s, code="S", price="10", shares="100", owners=("0000000200",),
                     day=DAY - timedelta(days=2), plan=True,
                     roles={"is_officer": "1", "officer_title": "CEO"})
        more(s, first, 1, day=DAY - timedelta(days=1), price="12", shares="300", plan=True)
        more(s, first, 2, day=DAY, price="11", shares="100", plan=True)
    [filing] = read()["filings"]
    assert filing["accession"] == first.accession
    assert (filing["start_date"], filing["end_date"]) == (
        (DAY - timedelta(days=2)).isoformat(), DAY.isoformat())
    [owner] = filing["owners"]
    assert (owner["id"], owner["name"], owner["roles"]) == ("0000000200", "Owner 0000000200",
                                                            ["CEO"])
    # 1000 + 3600 + 1100 over 500 shares.
    assert filing["sides"] == [{"side": "sell", "trades": 3, "plan": True, "shares": "500",
                                "amount": "5700.00", "average": "11.40", "split": None,
                                **PRICED}]


def test_a_filing_with_purchases_and_sales_gives_each_side():
    with session() as s, s.begin():
        first = seed(s, code="P", price="10", shares="100", owners=("0000000200",))
        more(s, first, 1, code="S", price="12", shares="50")
        more(s, first, 2, code="S", price="14", shares="50", plan=True)
    result = read()
    [filing] = result["filings"]
    assert [side["side"] for side in filing["sides"]] == ["sell", "buy"]
    assert filing["sides"][0] == {"side": "sell", "trades": 2, "plan": True, "shares": "100",
                                  "amount": "1300.00", "average": "13.00", "split": None,
                                  **PRICED}
    assert filing["sides"][1] == {"side": "buy", "trades": 1, "plan": False, "shares": "100",
                                  "amount": "1000.00", "average": "10.00", "split": None,
                                  **PRICED}
    assert result["trades"] == 3 and result["filing_count"] == 1


def test_a_price_failing_the_check_counts_as_a_trade_but_not_in_amounts():
    with session() as s, s.begin():
        first = seed(s, code="S", price="1000", shares="10", owners=("0000000200",))
        more(s, first, 1, price="10", shares="30")
        bar(s, "TEST", 10)
    result = read()
    assert result["price_mismatch_rows"] == 1
    assert result["sell"] == {"people": 1, "trades": 2, "amount": "300.00", **PRICED}
    [side] = result["filings"][0]["sides"]
    # The shares are as filed; the amount and the average leave the suspect price out.
    assert (side["shares"], side["amount"], side["average"]) == ("40", "300.00", "10.00")
    assert result["top_seller"]["amount"] == "300.00"


def test_plan_share_is_by_counted_amount():
    with session() as s, s.begin():
        seed(s, code="S", price="10", shares="300", owners=("0000000200",), plan=True)
        seed(s, code="S", price="10", shares="50", owners=("0000000201",))
        seed(s, code="P", price="10", shares="50", owners=("0000000202",))
    assert read()["plan_share"] == "75.00"
    with session() as s, s.begin():
        seed(s, issuer="0000000101", ticker="NOPLAN", code="S", owners=("0000000203",))
    with session() as s:
        assert insider_summary(s, "101", at=AT)["plan_share"] == "0.00"


def test_top_seller_and_the_latest_ten_filings():
    with session() as s, s.begin():
        for index in range(12):
            seed(s, code="S", price="10", shares=str(10 + index), owners=(f"00000002{index:02}",),
                 day=DAY - timedelta(days=index),
                 roles={"is_director": "1"} if index == 11 else None)
        seed(s, code="P", price="10", shares="900", owners=("0000000299",))
    result = read()
    assert result["filing_count"] == 13 and len(result["filings"]) == 10
    ends = [filing["end_date"] for filing in result["filings"]]
    assert ends == sorted(ends, reverse=True) and ends[0] == DAY.isoformat()
    # Purchases never make the top seller.
    seller = result["top_seller"]
    assert (seller["id"], seller["amount"], seller["trades"]) == ("0000000211", "210.00", 1)
    assert seller["roles"] == [msg("insider.role.director")] and seller["side"] == "sell"


def test_no_trades_in_the_range():
    with session() as s, s.begin():
        seed(s, code="S", owners=("0000000200",), day=START - timedelta(days=1))
    result = read()
    assert result["trades"] == 0 == result["trade_days"] == result["filing_count"]
    assert result["sell"] == {"people": 0, "trades": 0, "amount": None, **PRICED}
    assert result["filings"] == [] and result["top_seller"] is None
    assert result["plan_share"] is None and result["last_date"] is None
    assert read(months=7)["trades"] == 1


@pytest.mark.parametrize("today,months,start", [
    ("2026-10-07", 6, "2026-04-07"), ("2026-08-31", 6, "2026-02-28"),
    ("2026-03-31", 13, "2025-02-28"), ("2028-08-31", 6, "2028-02-29"),
])
def test_the_range_starts_on_the_same_day_or_the_months_last(today, months, start):
    # The same examples as the chart's monthsBefore (frontend/tests/insiderPrefs.test.mjs).
    at = datetime.combine(date.fromisoformat(today), datetime.min.time(), timezone.utc)
    with session() as s:
        result = insider_summary(s, COMPANY, months=months, at=at + timedelta(hours=18))
    assert (result["start_date"], result["end_date"]) == (start, today)


def test_joint_filers_are_one_line_in_filing_order_and_people_once():
    with session() as s, s.begin():
        seed(s, code="S", owners=("0000000202", "0000000200", "0000000201"))
        seed(s, code="S", owners=("0000000200",), day=DAY - timedelta(days=1))
    result = read()
    assert result["sell"]["people"] == 3 and result["trades"] == 2
    joint, single = result["filings"]
    assert [owner["id"] for owner in joint["owners"]] == ["0000000202", "0000000200",
                                                          "0000000201"]
    assert [owner["id"] for owner in single["owners"]] == ["0000000200"]


def test_filings_of_one_day_are_newest_accepted_first():
    with session() as s, s.begin():
        early = seed(s, code="S", owners=("0000000200",), accepted=AT - timedelta(hours=3))
        late = seed(s, code="S", owners=("0000000201",), accepted=AT - timedelta(hours=1))
        middle = seed(s, code="S", owners=("0000000202",), accepted=AT - timedelta(hours=2))
    assert [filing["accession"] for filing in read()["filings"]] == [
        late.accession, middle.accession, early.accession]


def test_a_trade_dated_after_its_acceptance_day_is_not_counted():
    with session() as s, s.begin():
        seed(s, code="S", owners=("0000000200",), day=DAY - timedelta(days=1))
        seed(s, code="S", owners=("0000000201",), accepted=AT - timedelta(days=1))
    result = read()
    assert result["trades"] == 1 and result["sell"]["people"] == 1
    assert [filing["end_date"] for filing in result["filings"]] == [
        (DAY - timedelta(days=1)).isoformat()]


def test_estimated_and_missing_prices_are_marked_by_side_and_filing():
    with session() as s, s.begin():
        # Without a filed price: the trade day's bar prices one, the other has no bar.
        first = seed(s, code="P", price=None, shares="100", owners=("0000000200",))
        more(s, first, 1, code="P", price=None, shares="50", day=DAY - timedelta(days=1))
        seed(s, code="S", price="10", shares="20", owners=("0000000201",))
        bar(s, "TEST", 10)
    result = read()
    assert result["buy"] == {"people": 1, "trades": 2, "amount": "1000.00",
                             "estimated": True, "missing_price_rows": 1}
    assert result["sell"] == {"people": 1, "trades": 1, "amount": "200.00",
                              "estimated": False, "missing_price_rows": 0}
    assert result["amount_estimated"] is True and result["missing_price_rows"] == 1
    buy = next(filing for filing in result["filings"] if filing["accession"] == first.accession)
    [side] = buy["sides"]
    assert (side["estimated"], side["missing_price_rows"], side["amount"]) == (True, 1, "1000.00")
    assert side["shares"] == "150" and side["average"] == "10.00"


def test_endpoint_reads_locally(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("the summary must not call a provider")

    monkeypatch.setattr(yahoo, "fetch_market", forbidden)
    monkeypatch.setattr(stock_quotes, "fetch_stock_quotes", forbidden)
    today = now().astimezone(ET).date()
    with session() as s, s.begin():
        seed(s, code="S", day=today, accepted=now())
    path = f"/api/v1/companies/{COMPANY}/insider-summary"
    with TestClient(app) as client:
        body = client.get(path).json()
        assert (body["months"], body["trades"], body["end_date"]) == (6, 1, today.isoformat())
        assert client.get(path, params={"months": 0}).status_code == 422
        assert client.get(path, params={"months": 25}).status_code == 422
        assert client.get("/api/v1/companies/abc/insider-summary").status_code == 409
        assert client.get("/api/v1/companies/999/insider-summary").json()["trades"] == 0
    with session() as s:
        assert s.scalar(select(func.count()).select_from(SourceObservation)) == 0
        assert s.scalar(select(func.count()).select_from(Job)) == 0
        assert s.scalar(select(func.count()).select_from(Batch)) == 0


@pytest.mark.parametrize("code,side", [("P", "buy"), ("S", "sell")])
@pytest.mark.parametrize("reference", ["bar", "quote"])
def test_headline_excludes_suspect_amounts_and_matches_summary(monkeypatch, code, side, reference):
    with session() as s, s.begin():
        seed(s, code=code, price="1000", shares="10", owners=("0000000200",))
        seed(s, code=code, price="10", shares="30", owners=("0000000201",))
        if reference == "bar":
            bar(s, "TEST", 10)
        else:
            quote(s, "TEST", 10)
    result = read()
    total = headline(monkeypatch)[side]
    # The whole range is checked even though headline() requests only one row.
    assert total["rows"] == result[side]["trades"] == 2
    assert total["owners"] == result[side]["people"] == 2
    assert Decimal(total["shares"]) == 40
    assert Decimal(total["known_amount"]) == Decimal(result[side]["amount"]) == 300
    assert total["price_mismatch_rows"] == result["price_mismatch_rows"] == 1
    assert total["missing_price_rows"] == 0
    assert total["message"] == msg("insider.headline_price_excluded", count=1)


def test_headline_with_only_suspect_prices_has_no_known_amount(monkeypatch):
    with session() as s, s.begin():
        seed(s, code="P", price="1000", shares="10")
        bar(s, "TEST", 10)
    total = headline(monkeypatch)["buy"]
    assert total["known_amount"] is None
    assert total["price_mismatch_rows"] == 1
    assert total["rows"] == 1


def test_headline_keeps_filed_amounts_without_a_reference_and_does_not_estimate(monkeypatch):
    with session() as s, s.begin():
        seed(s, code="P", price="1000", shares="10")
        seed(s, ticker="NOFILED", issuer="0000000101", code="P", price=None,
             owners=("0000000201",))
        bar(s, "NOFILED", 10)
    total = headline(monkeypatch)["buy"]
    assert Decimal(total["known_amount"]) == 10000
    assert total["price_mismatch_rows"] == 0 and total["message"] is None
    monkeypatch.setattr(entities, "_immutable_rows", lambda s, references: [])
    with session() as s, s.begin():
        data = read_entity_history(s, "company", "101", START.isoformat(), DAY.isoformat())["data"]
    [total] = data["headline"]
    assert total["known_amount"] is None and total["missing_price_rows"] == 1
    assert total["price_mismatch_rows"] == 0


def test_headline_price_check_is_frozen_across_pages(monkeypatch):
    monkeypatch.setattr(entities, "_immutable_rows", lambda s, references: [])
    with session() as s, s.begin():
        seed(s, code="P", price="1000", shares="10")
        bar(s, "TEST", 10)
        first = read_entity_history(s, "company", COMPANY, START.isoformat(), DAY.isoformat())
        cursor = first["data"]["session_id"] + ":0"
    with session() as s, s.begin():
        # The new quote makes the price acceptable only for new reading sessions.
        from iirp.models import PriceCache
        for cache in s.scalars(select(PriceCache)):
            cache.expires_at = now() - timedelta(seconds=1)
        quote(s, "TEST", 1000)
    with session() as s, s.begin():
        frozen = read_entity_history(s, "company", COMPANY, START.isoformat(), DAY.isoformat(),
                                     cursor=cursor)
        fresh = read_entity_history(s, "company", COMPANY, START.isoformat(), DAY.isoformat())
    assert frozen["data"]["headline"] == first["data"]["headline"]
    assert fresh["data"]["headline"][0]["price_mismatch_rows"] == 0
    assert Decimal(fresh["data"]["headline"][0]["known_amount"]) == 10000


def history(monkeypatch, kind="company", identifier=COMPANY, limit=1):
    monkeypatch.setattr(entities, "_immutable_rows", lambda s, references: [])
    with session() as s, s.begin():
        return read_entity_history(s, kind, identifier, START.isoformat(), DAY.isoformat(),
                                   limit=limit)["data"]


def side(rows=0, amount=None, missing=0, mismatch=0):
    return {"rows": rows, "known_amount": amount, "missing_price_rows": missing,
            "price_mismatch_rows": mismatch}


def test_people_are_each_filers_totals_of_the_whole_range(monkeypatch):
    officer = {"is_officer": "1", "officer_title": "CEO"}
    with session() as s, s.begin():
        seed(s, code="S", price="20", shares="100", owners=("0000000200",), roles=officer)
        seed(s, code="P", price="20", shares="10", owners=("0000000200",), roles=officer,
             day=DAY - timedelta(days=5))
        # A joint purchase counts for both filers and once in the total.
        seed(s, code="P", price="10", shares="30", owners=("0000000201", "0000000202"))
        # Neither an open-market trade nor in the range.
        seed(s, code="A", price="0", shares="500", owners=("0000000203",))
        seed(s, code="P", owners=("0000000204",), day=START - timedelta(days=1))
    data = history(monkeypatch)
    assert (Decimal(data["net"]), data["net_currency"]) == (Decimal(200 + 300 - 2000), "USD")
    first, *joint = data["people"]
    assert (first["id"], first["name"], first["roles"]) == (
        "0000000200", "Owner 0000000200", ["CEO"])
    assert (Decimal(first["net"]), first["currency"]) == (Decimal(-1800), "USD")
    assert first["last_date"] == DAY.isoformat()
    assert (first["buy"]["rows"], first["sell"]["rows"]) == (1, 1)
    assert [item["id"] for item in joint] == ["0000000201", "0000000202"]
    assert [Decimal(item["net"]) for item in joint] == [300, 300]
    assert all(item["sell"] == side() for item in joint)
    # The people's sides are the headline's when nobody files jointly.
    sold = next(item for item in data["headline"] if item["side"] == "sell")
    assert Decimal(first["sell"]["known_amount"]) == Decimal(sold["known_amount"])


def test_unknown_amounts_leave_the_net_unknown_and_come_last(monkeypatch):
    with session() as s, s.begin():
        seed(s, code="S", price=None, owners=("0000000200",))
        seed(s, code="P", price="1000", shares="10", owners=("0000000201",))
        seed(s, code="P", price="10", shares="5", owners=("0000000202",))
        bar(s, "TEST", 10)
    data = history(monkeypatch)
    assert data["net"] is None
    assert [(item["id"], item["net"] is None) for item in data["people"]] == [
        ("0000000202", False), ("0000000200", True), ("0000000201", True)]
    by_id = {item["id"]: item for item in data["people"]}
    assert by_id["0000000200"]["sell"] == side(rows=1, missing=1)
    assert by_id["0000000201"]["buy"] == side(rows=1, mismatch=1)


def test_trades_in_several_currencies_have_no_net(monkeypatch):
    with session() as s, s.begin():
        seed(s, code="P", price="10", shares="5", owners=("0000000200",))
        seed(s, code="P", price="10", shares="5", owners=("0000000201",), data={"currency": "CAD"})
    data = history(monkeypatch)
    assert (data["net"], data["net_currency"]) == (None, None)
    assert {item["id"]: (Decimal(item["net"]), item["currency"]) for item in data["people"]} == {
        "0000000200": (50, "USD"), "0000000201": (50, "CAD")}


def test_a_persons_history_has_a_net_and_no_people(monkeypatch):
    with session() as s, s.begin():
        seed(s, code="S", price="10", shares="5", owners=("0000000200", "0000000201"))
    data = history(monkeypatch, "person", "0000000200")
    assert Decimal(data["net"]) == -50 and data["people"] == []


def test_people_are_frozen_with_their_reading_session(monkeypatch):
    with session() as s, s.begin():
        seed(s, code="P", price="10", shares="5", owners=("0000000200",))
    first = history(monkeypatch)
    with session() as s, s.begin():
        seed(s, code="P", price="10", shares="5", owners=("0000000201",))
        later = read_entity_history(s, "company", COMPANY, START.isoformat(), DAY.isoformat(),
                                    cursor=first["session_id"] + ":0")["data"]
    assert (later["people"], later["net"]) == (first["people"], first["net"])
