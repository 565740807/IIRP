"""Size filters on the Insider overview: off by default, values from saved facts, no-data rows."""
from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from iirp.api.app import app
from iirp.db import session
from iirp.models import CompanyShares, StockSize

from tests.insider.test_overview import AT, DAY, read, seed
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401


def sized(s, symbol, cik, *, close, cap, dollar_volume):
    s.add(StockSize(symbol=symbol, cik=cik, close=close, close_on=DAY, dollar_volume=dollar_volume,
                    shares=None if cap is None else Decimal(cap) / Decimal(close),
                    shares_source="cover", shares_as_of=DAY, market_cap=cap, computed_at=AT))


def companies():
    """Large (saved series), small (saved series, cheap, illiquid), one valued at its trade
    price only, and one without any size data."""
    with session() as s, s.begin():
        seed(s, issuer="0000000001", ticker="LRG", price="200")
        seed(s, issuer="0000000001", ticker="LRG", price="210", owners=("0000000201",))
        seed(s, issuer="0000000002", ticker="SML", price="3")
        seed(s, issuer="0000000003", ticker="OTC", price="40")
        seed(s, issuer="0000000004", ticker="UNK", price="8")
        sized(s, "LRG", "0000000001", close=Decimal(205), cap=Decimal("50e9"),
              dollar_volume=Decimal("80e6"))
        sized(s, "SML", "0000000002", close=Decimal(3), cap=Decimal("120e6"),
              dollar_volume=Decimal("400e3"))
        s.add(CompanyShares(cik="0000000003", shares=1_000_000, as_of=date(2026, 9, 30),
                            source="diluted", accession="A", updated_at=AT))


def tickers(result):
    return sorted(item["ticker"] for item in result["companies"]["items"])


def test_size_filters_are_off_by_default_and_every_company_shows():
    companies()
    result = read()
    assert tickers(result) == ["LRG", "OTC", "SML", "UNK"]
    assert (result["size_hidden"], result["size_missing"]) == (0, 0)
    caps = {item["ticker"]: (item["market_cap"], item["market_cap_basis"])
            for item in result["companies"]["items"]}
    assert caps == {"LRG": ("50000000000.00", "close"), "SML": ("120000000.00", "close"),
                    "OTC": ("40000000.00", "trade_price"), "UNK": (None, None)}
    assert result["size_presets"]["market_cap"] == 10_000_000_000
    assert (result["size_presets"]["price"], result["size_presets"]["dollar_volume"]) == (5, 20_000_000)
    assert 5_000_000 in result["size_presets"]["dollar_volume_steps"]


def test_market_cap_hides_small_and_counts_rows_without_data_apart():
    companies()
    result = read(min_market_cap=Decimal("10e9"))
    assert tickers(result) == ["LRG"]
    # SML and OTC are below; UNK has no value (one trade each).
    assert (result["size_hidden"], result["size_missing"]) == (3, 1)


def test_price_uses_the_close_else_the_trade_price():
    companies()
    result = read(min_price=Decimal(5))
    assert tickers(result) == ["LRG", "OTC", "UNK"]
    assert (result["size_hidden"], result["size_missing"]) == (1, 0)


def test_dollar_volume_needs_a_saved_series():
    companies()
    result = read(min_dollar_volume=Decimal("5e6"))
    assert tickers(result) == ["LRG"]
    assert (result["size_hidden"], result["size_missing"]) == (3, 2)


def test_the_browser_query_takes_the_size_minimums():
    with TestClient(app) as client:
        response = client.get("/api/v1/insider/overview", params={
            "min_market_cap": "300000000", "min_price": "5", "min_dollar_volume": "0"})
        assert client.get("/api/v1/insider/overview",
                          params={"min_price": "-1"}).status_code == 422
    assert response.status_code == 200
    assert response.json()["size_presets"]["market_cap_steps"][0] == 50_000_000


def test_a_trade_worth_more_than_the_company_is_a_suspect_price():
    """The newest trade sets a trade-priced cap of $10M (1M shares × $10); a purchase of 200,000
    shares reported at $1,000 ($200M, 20× the cap) is left out of the amounts like a price
    mismatch, with the multiple; one at $40 (80% of the cap) is counted as before."""
    with session() as s, s.begin():
        seed(s, issuer="0000000003", ticker="OTC", price="1000", shares="200000",
             day=date(2026, 10, 6), roles={"is_officer": "1", "officer_title": "CEO"})
        seed(s, issuer="0000000003", ticker="OTC", price="40", shares="200000",
             day=date(2026, 10, 7), owners=("0000000201",))
        seed(s, issuer="0000000003", ticker="OTC", price="10", shares="100",
             owners=("0000000202",))
        s.add(CompanyShares(cik="0000000003", shares=1_000_000, as_of=date(2026, 9, 30),
                            source="diluted", accession="A", updated_at=AT))
    result = read()
    buys = [(item["amount"], item["price"]["price_check"]) for item in result["large_buys"]["items"]]
    assert ("8000000.00", "unchecked") in buys
    assert all(amount != "200000000.00" for amount, _ in buys)
    assert result["large_buys"]["price_mismatch_rows"] == 1
    assert result["stats"]["buy"]["amount"] == "8001000.00"
    company = result["companies"]["items"][0]
    assert (company["market_cap"], company["price_mismatch_rows"]) == ("10000000.00", 1)
    # Shown where lists go by date, marked with the amount's multiple of the cap.
    [executive] = result["executive_buys"]["items"]
    assert executive["amount"] is None
    assert (executive["price"]["price_check"], executive["price"]["mismatch_ratio"]) == ("outsized", "20")


def test_a_count_below_the_trade_or_a_missing_cap_marks_nothing():
    """A trade of more shares than the saved count (a subsidiary's cover page of 100 shares)
    says the count is off; a company without a cap is not checked."""
    with session() as s, s.begin():
        seed(s, issuer="0000000003", ticker="SUB", price="50", shares="20000")
        s.add(CompanyShares(cik="0000000003", shares=100, as_of=date(2026, 9, 30),
                            source="cover", accession="A", updated_at=AT))
        seed(s, issuer="0000000004", ticker="UNK", price="5000", shares="1000000")
    result = read()
    checks = {item["ticker"]: item["price"]["price_check"] for item in result["large_buys"]["items"]}
    assert checks == {"SUB": "unchecked", "UNK": "unchecked"}
    assert result["large_buys"]["price_mismatch_rows"] == 0
