"""Issuer codes use saved price/index evidence, then CIK mappings, then filed order."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from iirp.api.app import app
from iirp.db import session
from iirp.insider.entities import read_entity_history
from iirp.insider.prices import issuer_code, share_classes
from iirp.insider.records import transaction_record
from iirp.models import IndexConstituent, Issuer, LongPriceSeries, Security, now

from tests.insider.test_entity_filters import save_company
from tests.sec.test_sec_facts import clean, isolated_database  # noqa: F401


@pytest.mark.parametrize(("text", "code", "classes"), [
    ("LEN, LEN.B", "LEN", ["LEN", "LEN-B"]),
    ("LEN.B, LEN", "LEN-B", ["LEN-B", "LEN"]),
    ("BFA, BFB", "BFA", ["BFA", "BFB"]),
    ("CIG,CIG.C", "CIG", ["CIG", "CIG-C"]),
    ("BIO BIO.B", "BIO", ["BIO", "BIO-B"]),
    ("WSO; WSOB", "WSO", ["WSO", "WSOB"]),
    ("GEF, GEF-B", "GEF", ["GEF", "GEF-B"]),
    # Words beside the code are not classes.
    ("NYSE: KRC", "KRC", ["KRC"]),
    ("Z AND ZG", "Z", ["Z", "ZG"]),
    # One code keeps the form the filing wrote.
    ("BRK.B", "BRK.B", ["BRK-B"]),
    ("brk.b ", "BRK.B", ["BRK-B"]),
    ("NONE", None, []),
    (None, None, []),
])
def test_the_first_listed_code_is_primary_in_yahoo_form(text, code, classes):
    assert issuer_code(text) == code
    assert share_classes(text) == classes


def test_company_page_reads_one_code_and_names_the_other_classes():
    with session() as s, s.begin():
        save_company(s, 555, ticker="LEN, LEN.B")
        result = read_entity_history(s, "company", "0000000555")
    entity, item = result["data"]["entity"], result["items"][0]
    assert entity["ticker"] == "LEN"
    assert entity["other_classes"] == ["LEN-B"]
    assert "issuer_ticker_raw" not in entity
    # The rows carry the same code, so the chart's trades and the windows match the header.
    assert {row["ticker"] for row in result["items"]} == {"LEN"}

    with TestClient(app) as client:
        page = client.get("/api/v1/companies/0000000555").json()["data"]["entity"]
        assert (page["ticker"], page["other_classes"]) == ("LEN", ["LEN-B"])
        day = item["transaction_date"][:10]
        reads = [
            "/api/v1/securities/LEN/classification",
            "/api/v1/securities/LEN/seasonality",
            "/api/v1/insider/quotes/LEN",
            f"/api/v1/insider/windows?items=LEN|{day}|0000000555&n=5",
            f"/api/v1/insider/bars?ticker=LEN&start_date={day}",
        ]
        for path in reads:
            assert client.get(path).status_code == 200, path


def test_a_single_class_company_lists_no_other_classes():
    with session() as s, s.begin():
        save_company(s, 556, ticker="DEMO")
        entity = read_entity_history(s, "company", "0000000556")["data"]["entity"]
    assert (entity["ticker"], entity["other_classes"]) == ("DEMO", [])


@pytest.mark.parametrize(("raw", "source", "saved", "mapped", "primary", "others"), [
    ("BFA, BFB", "series", "BF-B", "BF-A", "BF-B", ["BFA"]),
    ("BFA, BFB", "sp500", "BF.B", None, "BF-B", ["BFA"]),
    ("BFA, BFB", "nasdaq100", "BF.B", None, "BF-B", ["BFA"]),
    ("LEN, LEN.B", "series", "LEN", "LEN-B", "LEN", ["LEN-B"]),
    ("N O G", None, None, "NOG", "NOG", []),
    ("BALCHEM CO", None, None, "BCPC", "BCPC", []),
    ("BFA, BFB", None, None, "BF-B", "BF-B", ["BFA"]),
    ("BFA, BFB", None, None, None, "BFA", ["BFB"]),
    ("N O G", None, None, None, "N", []),
    ("BRK.B", "series", "BRK-B", "OTHER", "BRK.B", []),
])
def test_saved_evidence_selects_one_code_across_company_person_and_transaction(
    raw, source, saved, mapped, primary, others
):
    cik = "0000000555"
    with session() as s, s.begin():
        save_company(s, 555, ticker=raw)
        if mapped:
            s.add(Security(symbol=mapped, issuer_id=cik))
        if source == "series":
            security = Security(symbol=saved)
            s.add(security)
            s.flush()
            s.add(LongPriceSeries(symbol=saved, security_id=security.id,
                                  retain_from=date(2016, 1, 1)))
        elif source:
            s.add(IndexConstituent(index_name=source, ticker=saved, cik=cik,
                                   name="SYNTHETIC Issuer", updated_at=now()))
        s.flush()
        company = read_entity_history(s, "company", cik)
        entity = company["data"]["entity"]
        assert (entity["ticker"], entity["other_classes"]) == (primary, others)
        assert {row["ticker"] for row in company["items"]} == {primary}
        assert transaction_record(s, company["items"][0]["id"])["ticker"] == primary
        person = read_entity_history(s, "person", "456")
        assert {row["ticker"] for row in person["items"]} == {primary}
        assert [item["ticker"] for item in person["data"]["companies"]] == [primary]
        # Saved immutable snapshots use the same rule on subsequent reads.
        reread = read_entity_history(s, "company", cik,
                                     session_id=company["data"]["session_id"])
        assert reread["data"]["entity"] == entity
        assert reread["items"] == company["items"]


def test_a_security_linked_to_another_cik_cannot_correct_a_filed_code():
    with session() as s, s.begin():
        save_company(s, 555, ticker="N O G")
        s.add(Issuer(id="0000000999", name="SYNTHETIC Other Issuer"))
        s.flush()
        s.add(Security(symbol="NOG", issuer_id="0000000999"))
        s.flush()
        company = read_entity_history(s, "company", "555")
        assert company["data"]["entity"]["ticker"] == "N"
        assert {row["ticker"] for row in company["items"]} == {"N"}


def test_existing_snapshot_uses_new_local_evidence_without_rewriting_facts():
    with session() as s, s.begin():
        save_company(s, 555, ticker="BFA, BFB")
        first = read_entity_history(s, "company", "555")
        assert first["data"]["entity"]["ticker"] == "BFA"
        s.add(IndexConstituent(index_name="sp500", ticker="BF.B", cik="0000000555",
                               name="SYNTHETIC Issuer", updated_at=now()))
        s.flush()
        reread = read_entity_history(s, "company", "555",
                                     session_id=first["data"]["session_id"])
        assert reread["data"]["entity"]["ticker"] == "BF-B"
        assert reread["data"]["entity"]["other_classes"] == ["BFA"]
        assert {row["ticker"] for row in reread["items"]} == {"BF-B"}
        assert [row["id"] for row in reread["items"]] == [row["id"] for row in first["items"]]


@pytest.mark.parametrize(("kept", "code", "others"), [
    # Only BRK-B has saved prices: the page reads it and names the class the filing states.
    (["BRK-B"], "BRK-B", ["BRK-A"]),
    (["BRK-A", "BRK-B"], "BRK.A", []),
    ([], "BRK.A", []),
])
def test_a_company_page_reads_the_class_whose_prices_are_kept(kept, code, others):
    cik = "0000000555"
    with session() as s, s.begin():
        save_company(s, 555, ticker="BRK.A")
        s.get(Issuer, cik).sec_tickers = "BRK-B, BRK-A"
        for symbol in ["OTHER", *kept]:
            security = Security(symbol=symbol)
            s.add(security)
            s.flush()
            s.add(LongPriceSeries(symbol=symbol, security_id=security.id,
                                  retain_from=date(2016, 1, 1), end_date=date(2026, 9, 1)))
        s.flush()
        page = read_entity_history(s, "company", cik)
        entity = page["data"]["entity"]
        assert (entity["ticker"], entity["other_classes"]) == (code, others)
        # Its trades keep the class their filing states.
        assert {row["ticker"] for row in page["items"]} == {"BRK.A"}
        person = read_entity_history(s, "person", "456")
        assert [item["ticker"] for item in person["data"]["companies"]] == ["BRK.A"]
