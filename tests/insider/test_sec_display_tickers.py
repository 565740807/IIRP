"""SEC's codes for a CIK are shown in place of a filed ticker that is not well formed."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from iirp.db import session
from iirp.insider.activity import activity, new_trades
from iirp.insider.entities import read_entity_history
from iirp.insider.feed import feed as read_feed
from iirp.insider.lookup import local_lookup
from iirp.insider.overview import overview
from iirp.insider.prices import issuer_code
from iirp.insider.records import transaction_record
from iirp.insider.tickers import corrected, save_sec_tickers, well_formed
from iirp.models import IndexConstituent, Issuer, Owner, WatchlistItem
from iirp.sec.parse import parse_company_tickers

from tests.insider.test_entity_filters import save_company
from tests.sec.test_sec_facts import clean, isolated_database  # noqa: F401

CIK = "0000000555"
AT = datetime(2026, 9, 2, 18, tzinfo=timezone.utc)


def table(*rows):
    """SEC's ticker table as an SEC identity job reads it."""
    return parse_company_tickers(json.dumps({
        "fields": ["cik", "name", "ticker", "exchange"],
        "data": [[int(cik), "SYNTHETIC Corp", ticker, "NYSE"] for cik, ticker in rows]}).encode())


@pytest.mark.parametrize(("text", "sec", "shown"), [
    ("N O G", "NOG", "NOG"),
    ("BALCHEM CO", "BCPC", "BCPC"),
    ("NYSE: KRC", "KRC", "KRC"),
    ("(CALX)", "CALX", "CALX"),
    ("MOGA/MOGB", "MOG-A, MOG-B", "MOG-A"),
    (None, "DEMO", "DEMO"),
    ("NONE", "DEMO", "DEMO"),
    # Well-formed codes and share classes stay as filed.
    ("AAPL", "APPL", "AAPL"),
    ("BRK.B", "BRK-B, BRK-A", "BRK.B"),
    ("LEN, LEN.B", "LEN-B, LEN", "LEN"),
    # SEC does not list the CIK: the filed text is read as before.
    ("(CALX)", None, "(CALX)"),
    ("N O G", None, "N"),
])
def test_a_malformed_or_empty_filed_ticker_reads_secs_code(text, sec, shown):
    assert issuer_code(text, sec=sec) == shown
    assert (corrected(text, sec) == text) == (well_formed(text) or sec is None)


def test_secs_codes_are_kept_per_cik_in_table_order_and_dropped_when_unlisted():
    with session() as s, s.begin():
        s.add_all([Issuer(id=CIK, name="SYNTHETIC Moog", ticker="MOGA/MOGB"),
                   Issuer(id="0000000556", name="SYNTHETIC Gone", ticker="GONE",
                          sec_tickers="GONE")])
        s.flush()
        rows = table((555, "MOG-A"), (555, "MOG.B"), (555, "MOG-A"), (777, "NOISSUER"))
        assert save_sec_tickers(s, rows) == 2
        assert s.get(Issuer, CIK).sec_tickers == "MOG-A, MOG-B"
        assert s.get(Issuer, CIK).ticker == "MOGA/MOGB"
        assert s.get(Issuer, "0000000556").sec_tickers is None
        assert save_sec_tickers(s, rows) == 0
        # A table that was not read changes nothing.
        assert save_sec_tickers(s, []) == 0 and s.get(Issuer, CIK).sec_tickers == "MOG-A, MOG-B"


def test_insider_pages_show_secs_code_and_keep_the_filed_text():
    with session() as s, s.begin():
        save_company(s, 555, ticker="N O G")
        save_sec_tickers(s, table((555, "NOG")))
        company = read_entity_history(s, "company", CIK)
        entity = company["data"]["entity"]
        assert (entity["ticker"], entity["issuer_ticker_raw"]) == ("NOG", "N O G")
        assert entity["other_classes"] == []
        item = company["items"][0]
        assert (item["ticker"], item["issuer_ticker_raw"]) == ("NOG", "N O G")
        assert transaction_record(s, item["id"])["ticker"] == "NOG"
        person = read_entity_history(s, "person", "456")
        assert [(row["ticker"], row["issuer_ticker_raw"])
                for row in person["data"]["companies"]] == [("NOG", "N O G")]

        group = read_feed(s)["groups"][0]
        assert (group["ticker"], group["issuer_ticker_raw"], group["quote_symbol"]) \
            == ("NOG", "N O G", "NOG")

        shown = overview(s, at=AT)
        assert [(row["ticker"], row["issuer_ticker_raw"]) for row in shown["large_buys"]["items"]] \
            == [("NOG", "N O G")]
        assert [(row["ticker"], row["issuer_ticker_raw"]) for row in shown["companies"]["items"]] \
            == [("NOG", "N O G")]

        # Search finds the company by SEC's code and by the filed text.
        for query in ("NOG", "n o g"):
            found = local_lookup(s, query)["companies"]
            assert [(row["ticker"], row["issuer_ticker_raw"]) for row in found] \
                == [("NOG", "N O G")], query


def test_a_well_formed_filed_ticker_is_shown_as_filed():
    with session() as s, s.begin():
        save_company(s, 555, ticker="DEMO")
        save_sec_tickers(s, table((555, "OTHER")))
        entity = read_entity_history(s, "company", CIK)["data"]["entity"]
        assert entity["ticker"] == "DEMO" and "issuer_ticker_raw" not in entity
        group = read_feed(s)["groups"][0]
        assert group["ticker"] == "DEMO" and group.get("issuer_ticker_raw") in (None, "DEMO")
        assert [row["ticker"] for row in local_lookup(s, "DEMO")["companies"]] == ["DEMO"]


@pytest.mark.parametrize(("filed", "sec", "code"), [
    ("(NOG)", "NOG", "NOG"), ("NASDAQ:NOG", "NOG", "NOG"), ("N O G", "NOG", "NOG"),
    ("NONE", "NOG", "NOG"), ("BFA, BFB", "BF-B, BF-A", "BF-B")])
def test_a_code_filter_finds_a_company_by_secs_codes(filed, sec, code):
    # The filed text states no such code; the pages show or list it for the company.
    with session() as s, s.begin():
        save_company(s, 555, ticker=filed)
        save_company(s, 556, ticker="NOGX")
        save_sec_tickers(s, table(*((555, each) for each in sec.split(", ")), (556, "NOGX")))
        s.add(WatchlistItem(ticker=code, added_at=AT - timedelta(days=30)))
        s.flush()
        shown = overview(s, at=AT, watchlist=True)
        assert {row["issuer_id"] for row in shown["companies"]["items"]} == {CIK}
        assert {group["issuer_id"] for group in read_feed(s, watchlist=True)["groups"]} == {CIK}
        assert list(activity(s, [code], at=AT)["items"]) == [code]
        [mark] = new_trades(s, {code: AT - timedelta(days=30)}, at=AT)
        assert (mark["ticker"], mark["issuer_id"]) == (code, CIK)


def test_a_plain_filed_code_is_what_a_filter_matches():
    # SEC lists another code for the CIK: the filed one stays shown, and matched.
    with session() as s, s.begin():
        save_company(s, 555, ticker="APPL")
        save_sec_tickers(s, table((555, "AAPL")))
        assert activity(s, ["AAPL"], at=AT)["items"] == {}
        assert list(activity(s, ["APPL"], at=AT)["items"]) == ["APPL"]


def test_lookup_puts_the_company_of_the_code_before_names_holding_its_letters():
    # Former companies state no code SEC still lists; they sort after the code's company.
    with session() as s, s.begin():
        s.add_all([Issuer(id=f"{number:010}", name=f"{number} Capital Corp",
                          ticker="VCVC" if number % 2 else None) for number in range(10, 25)])
        s.add_all([Issuer(id="0000831001", name="CITIGROUP INC", ticker="C", sec_tickers="C, C-PN"),
                   Issuer(id="0000014693", name="BROWN FORMAN CORP", ticker="BFA, BFB",
                          sec_tickers="BF-B, BF-A"),
                   Issuer(id="0000920760", name="LENNAR CORP", ticker="LEN, LEN.B"),
                   Issuer(id="0000000901", name="5C Lending Partners Corp."),
                   Issuer(id="0000000902", name="Applebee Foods", sec_tickers="APB"),
                   Issuer(id="0000000903", name="Apple Hospitality REIT", sec_tickers="APLE"),
                   Issuer(id="0000320193", name="Apple Inc.", ticker="AAPL", sec_tickers="AAPL"),
                   IndexConstituent(index_name="sp500", ticker="AAPL", cik="0000320193",
                                    name="Apple Inc.", classification="GICS", updated_at=AT)])
        s.add_all([Owner(id="0000000911", name="ALLCOOK FAMILY TRUST"),
                   Owner(id="0000000912", name="COOK TIMOTHY D")])
        s.flush()
        for query, name in (("C", "CITIGROUP INC"), ("c", "CITIGROUP INC"),
                            ("BF.B", "BROWN FORMAN CORP"), ("BF-B", "BROWN FORMAN CORP"),
                            ("LEN", "LENNAR CORP"), ("LEN.B", "LENNAR CORP"),
                            ("Apple", "Apple Inc.")):
            assert local_lookup(s, query)["companies"][0]["name"] == name, query
        assert [row["name"] for row in local_lookup(s, "apple")["companies"]] == [
            "Apple Inc.", "Apple Hospitality REIT", "Applebee Foods"]
        assert [row["name"] for row in local_lookup(s, "cook")["people"]] == [
            "COOK TIMOTHY D", "ALLCOOK FAMILY TRUST"]
