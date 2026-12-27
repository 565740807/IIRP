"""Hand-computed Nasdaq-100 sector weights and local-only session coverage."""
from datetime import date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from iirp.analysis.calendar import ET
from iirp.analysis.ndx_sectors import performance, weighted_sector
from iirp.db import session
from iirp.market import stock_quotes
from iirp.market.stock_quotes import request_stock_quotes, stock_quote
from iirp.models import CompanyShares, IndexMembership, Job, MarketQuote
from sqlalchemy import select

from tests.analysis.test_sectors import save_cache
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401


def row(symbol, change, capital=None, *, shares=True, updated="2026-10-07T14:30:00+00:00"):
    return {"symbol": symbol, "capital": Decimal(capital) if capital else None,
            "has_shares": shares, "today": {"value": change, "delayed": False},
            "updated_at": updated}


def weighted(rows):
    return weighted_sector(rows, mode="intraday", start="2026-10-06", end="2026-10-07")


def test_market_cap_weights_and_signed_top_three():
    # $100 and $300 caps, +10% and -2% => 2.5% - 1.5% = +1%.
    result = weighted([row("A", ".1", "100"), row("B", "-.02", "300")])
    assert result["today"]["value"] == "0.010000"
    assert [c["symbol"] for c in result["contributors"]] == ["A", "B"]
    assert Decimal(result["contributors"][0]["contribution"]) == Decimal(".025")
    assert Decimal(result["contributors"][1]["contribution"]) == Decimal("-.015")


def test_missing_shares_equal_slot_and_missing_return_excluded():
    # Three quoted: known caps 1:3 divide 2/3; unknown count gets 1/3.
    # 10%/6 - 2%/2 + 6%/3 = 2.666667%; D has no quote, contributes nothing.
    result = weighted([row("A", ".1", "100"), row("B", "-.02", "300"),
                       row("C", ".06", shares=False), row("D", None, shares=False)])
    assert result["today"]["value"] == "0.026667"
    assert result["member_count"] == 4 and result["quoted_count"] == 3
    assert result["fallback_count"] == 1 and result["missing_shares_count"] == 2
    assert len(result["contributors"]) == 3


def test_single_member_all_missing_and_oldest_observation():
    assert weighted([row("A", "-.03", shares=False)])["today"]["value"] == "-0.030000"
    assert weighted([row("A", None, shares=False)])["today"]["value"] is None
    result = weighted([row("A", ".1"), row("B", "-.1", updated="2026-10-07T14:29:00+00:00")])
    assert result["today"]["value"] == "0.000000"
    assert result["updated_at"] == "2026-10-07T14:29:00+00:00"
    assert result["fallback_count"] == 2
    assert weighted([])["quoted_count"] == 0


def seed(s, stamp):
    for symbol, cik, sector, change in [("NDA", "0000000001", "Technology", "110"),
                                        ("NDB", None, "Technology", "98"),
                                        ("NDC", None, "Energy", None)]:
        s.add(IndexMembership(index_name="nasdaq100", ticker=symbol, cik=cik,
                              joined_on=date(2020, 1, 1)))
        save_cache(s, symbol, [{"date": day, "open": value, "high": value,
                               "low": value, "close": value} for day, value in
                              [("2026-10-05", "100"), ("2026-10-06", "102"),
                               ("2026-10-07", "105")]])
        from iirp.models import Security
        security = s.scalar(select(Security).where(Security.symbol == symbol))
        security.metadata_json = {"sector": sector}
        if change:
            data = stock_quote(symbol, {"regularMarketPrice": change,
                "regularMarketPreviousClose": "102", "regularMarketTime": stamp.timestamp()}, stamp)
            s.add(MarketQuote(symbol=symbol, data=data, fetched_at=stamp))
    s.add(CompanyShares(cik="0000000001", shares=100, as_of=date(2026, 9, 30), source="cover"))
    s.add(IndexMembership(index_name="nasdaq100", ticker="REMOVED", joined_on=date(2020, 1, 1),
                          removed_on=date(2026, 1, 1)))
    s.add(IndexMembership(index_name="nasdaq100", ticker="UNKNOWN", joined_on=date(2020, 1, 1)))
    s.flush()


@pytest.mark.parametrize("clock,mode,end,count", [
    ("2026-10-07T10:30:00", "intraday", "2026-10-07", 2),
    ("2026-10-07T18:00:00", "close", "2026-10-07", 2),
    ("2026-10-10T10:30:00", "close", "2026-10-09", 0),
])
def test_read_only_members_sessions_and_api(monkeypatch, clock, mode, end, count):
    stamp = datetime.fromisoformat(clock).replace(tzinfo=ET)
    monkeypatch.setattr(stock_quotes, "now", lambda: stamp)
    with session() as s, s.begin():
        seed(s, stamp)
        result = performance(s, at=stamp)
        assert result["member_count"] == 4
        assert result["unclassified_count"] == 1
        assert "REMOVED" not in result["quote_symbols"]
        tech = next(item for item in result["items"] if item["id"] == "information_technology")
        assert tech["today"]["mode"] == mode and tech["today"]["end_date"] == end
        assert tech["quoted_count"] == count
        if count:
            assert tech["today"]["value"] == ("0.019608" if mode == "intraday" else "0.029412")
        assert len(result["items"]) == 11
        assert list(s.scalars(select(Job))) == []
    from iirp.api.app import app
    with TestClient(app) as client:
        response = client.get("/api/v1/sectors/ndx100")
    assert response.status_code == 200
    assert response.json()["member_count"] == 4


def test_regular_session_does_not_mix_previous_close_return(monkeypatch):
    stamp = datetime(2026, 10, 7, 10, 30, tzinfo=ET)
    monkeypatch.setattr(stock_quotes, "now", lambda: stamp)
    with session() as s, s.begin():
        seed(s, stamp)
        s.get(MarketQuote, "NDB").data = {"symbol": "NDB"}
        result = performance(s, at=stamp)
        tech = next(item for item in result["items"] if item["id"] == "information_technology")
        assert tech["member_count"] == 2 and tech["quoted_count"] == 1
        assert tech["today"]["value"] == "0.078431"


def test_hundred_members_share_one_due_job_without_faster_refresh(monkeypatch):
    stamp = datetime(2026, 10, 7, 10, 30, tzinfo=ET)
    monkeypatch.setattr(stock_quotes, "now", lambda: stamp)
    symbols = [f"ND{n:03d}" for n in range(101)]
    with session() as s, s.begin():
        first = request_stock_quotes(s, ["XLK", *symbols])
        assert len(first) == 1
        assert request_stock_quotes(s, symbols) == first
        assert len(s.get(Job, first[0]).target["symbols"]) == 102
        # A fresh snapshot is not fetched again at the browser's 30-second inquiry.
        s.get(Job, first[0]).status = "SUCCEEDED"
        for symbol in symbols:
            data = stock_quote(symbol, {"regularMarketPrice": 100,
                "regularMarketTime": stamp.timestamp()}, stamp)
            s.add(MarketQuote(symbol=symbol, data=data, fetched_at=stamp))
        s.flush()
        from datetime import timedelta
        monkeypatch.setattr(stock_quotes, "now", lambda: stamp + timedelta(seconds=30))
        assert request_stock_quotes(s, symbols) == []
        monkeypatch.setattr(stock_quotes, "now", lambda: stamp + timedelta(seconds=60))
        assert len(request_stock_quotes(s, symbols)) == 1


def test_only_three_largest_absolute_contributions_are_reported():
    result = weighted([row("A", ".04"), row("B", "-.08"), row("C", ".02"),
                       row("D", "-.04"), row("E", ".01")])
    assert [item["symbol"] for item in result["contributors"]] == ["B", "A", "D"]
    assert result["today"]["value"] == "-0.010000"


def test_member_history_reads_stay_in_fixed_batches_and_two_sessions():
    from iirp.db import engine
    from sqlalchemy import event

    stamp = datetime(2026, 10, 7, 10, 30, tzinfo=ET)
    statements = []

    def record(conn, cursor, statement, parameters, context, many):
        if "FROM price_cache_bar" in statement:
            statements.append((statement, parameters))

    with session() as s, s.begin():
        for n in range(57):
            symbol = f"BND{n:03d}"
            s.add(IndexMembership(index_name="nasdaq100", ticker=symbol,
                                  joined_on=date(2020, 1, 1)))
            save_cache(s, symbol, [{"date": "2026-10-06", "open": "100", "high": "100",
                                   "low": "100", "close": "100"}])
        s.flush()
        event.listen(engine(), "before_cursor_execute", record)
        try:
            assert performance(s, at=stamp)["member_count"] == 57
        finally:
            event.remove(engine(), "before_cursor_execute", record)
    assert len(statements) == 3
    for statement, parameters in statements:
        assert "session_date IN" in statement and "cache_id IN" in statement
        assert sum(key.startswith("cache_id_") for key in parameters) <= 25
        assert sum(key.startswith("session_date_") for key in parameters) == 2


def test_a_member_s_company_is_its_security_s_and_classes_share_one_count(monkeypatch):
    # The list gives NDB a former company and NDA2 (a second class of NDA) none; each is worth
    # half of the $10,200 company, NDB $10,200 of its own: +7.8431% * .5 - 3.9216% * .5.
    from iirp.models import Issuer, Security

    stamp = datetime(2026, 10, 7, 10, 30, tzinfo=ET)
    monkeypatch.setattr(stock_quotes, "now", lambda: stamp)
    with session() as s, s.begin():
        seed(s, stamp)
        s.add_all([Issuer(id="0000000001", name="First"), Issuer(id="0000000002", name="Second"),
                   CompanyShares(cik="0000000002", shares=100, as_of=date(2026, 9, 30),
                                 source="cover"),
                   IndexMembership(index_name="nasdaq100", ticker="NDA2",
                                   joined_on=date(2020, 1, 1))])
        save_cache(s, "NDA2", [{"date": day, "open": "102", "high": "102", "low": "102",
                                "close": "102"} for day in ("2026-10-05", "2026-10-06")])
        quote = s.get(MarketQuote, "NDA")
        s.add(MarketQuote(symbol="NDA2", data={**quote.data, "symbol": "NDA2"}, fetched_at=stamp))
        s.flush()
        for symbol, company in (("NDA", "0000000001"), ("NDA2", "0000000001"),
                                ("NDB", "0000000002")):
            security = s.scalar(select(Security).where(Security.symbol == symbol))
            security.issuer_id = company
            security.metadata_json = {"sector": "Technology"}
        s.scalar(select(IndexMembership).where(IndexMembership.ticker == "NDB")).cik = "0000009999"
        s.flush()
        tech = next(item for item in performance(s, at=stamp)["items"]
                    if item["id"] == "information_technology")
    assert (tech["fallback_count"], tech["missing_shares_count"]) == (0, 0)
    assert {c["symbol"]: Decimal(c["weight"]) for c in tech["contributors"]} == {
        "NDA": Decimal(".25"), "NDA2": Decimal(".25"), "NDB": Decimal(".5")}
    assert tech["today"]["value"] == "0.019608"
