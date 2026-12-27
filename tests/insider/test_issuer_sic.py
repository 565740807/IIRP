"""Issuers' SIC codes from submission headers, and the overview's sector approximated from them."""

import hashlib
import itertools
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from iirp.analysis.sectors import sector_ids
from iirp.db import session
from iirp.insider import sic
from iirp.insider.facts import persist_document
from iirp.jobs import idle
from iirp.market.sic import check_sic_sectors, ranges, sic_sector
from iirp.models import Filing, FilingVersion, Issuer, SourceObject, SourcePoll
from iirp.sec.parse import header_sic, issuer_header
from iirp.storage.objects import save_object
from sqlalchemy import select

from tests.insider.test_overview import AT, read, seed
from tests.insider.test_sector_activity import companies
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401
from tests.sec.test_sec_facts import FIXTURE

NUMBERS = itertools.count(1)
HEADER = """<SEC-HEADER>0000000123-26-000001.hdr.sgml : 20261202
ACCESSION NUMBER:\t\t0000000123-26-000001
CONFORMED SUBMISSION TYPE:\t4

REPORTING-OWNER:\t

\tOWNER DATA:\t
\t\tCOMPANY CONFORMED NAME:\t\t\tHolding Fund LP
\t\tCENTRAL INDEX KEY:\t\t\t0000000201
\t\tSTANDARD INDUSTRIAL CLASSIFICATION:\tINVESTORS, NEC [6799]

ISSUER:\t\t

\tCOMPANY DATA:\t
\t\tCOMPANY CONFORMED NAME:\t\t\tExample Therapeutics, Inc.
\t\tCENTRAL INDEX KEY:\t\t\t0000000123
\t\tSTANDARD INDUSTRIAL CLASSIFICATION:\t{sic}
\t\tSTATE OF INCORPORATION:\t\t\tDE

\tBUSINESS ADDRESS:\t
\t\tCITY:\t\t\tBOSTON
</SEC-HEADER>
<DOCUMENT>
"""


def header(sic="BIOLOGICAL PRODUCTS (NO DIAGNOSTIC SUBSTANCES) [2836]"):
    return HEADER.format(sic=sic)


def test_the_issuer_part_names_the_code_not_a_reporting_company():
    assert issuer_header(header()) == {"cik": "0000000123", "sic": 2836}
    assert issuer_header(header("[0000]")) == {"cik": "0000000123", "sic": None}
    without = header().replace("\t\tSTANDARD INDUSTRIAL CLASSIFICATION:\tBIOLOGICAL PRODUCTS "
                               "(NO DIAGNOSTIC SUBSTANCES) [2836]\n", "")
    # The owner's 6799 is in its own part.
    assert issuer_header(without) == {"cik": "0000000123", "sic": None}
    assert issuer_header("ACCESSION NUMBER: 1\n") is None
    assert header_sic(header().encode(), "0000000123") == (True, 2836)
    # Another issuer's submission, or a file that is not one, gives nothing.
    assert header_sic(header().encode(), "0000000999") == (False, None)
    assert header_sic(FIXTURE.read_bytes(), "0000000123") == (False, None)


@pytest.mark.parametrize("code,sector", [
    (2836, "health_care"), (2834, "health_care"), (2821, "materials"), (3674, "information_technology"),
    (3714, "consumer_discretionary"), (3721, "industrials"), (1311, "energy"), (4911, "utilities"),
    (4922, "energy"), (6022, "financials"), (6324, "health_care"), (6798, "real_estate"),
    (7372, "information_technology"), (8731, "health_care"), (5331, "consumer_staples"),
    (4813, "communication_services"), (700, "industrials"), (6792, "energy"),
    (7538, "consumer_discretionary"), (7514, "industrials"), (8880, None), (9995, None), (None, None),
])
def test_the_narrowest_range_gives_the_sector(code, sector):
    assert sic_sector(code) == sector


def test_the_table_names_known_sectors_with_nested_or_disjoint_ranges():
    known = set(sector_ids())
    assert {sector for *_, sector in ranges()} == known
    for bad in ({"0100-0999": "food"}, {"999-1000": "energy"}, {"2000-1000": "energy"},
                {"1000-2000": "energy", "1500-2500": "materials"},
                {"1000-2000": "energy", "1000-2000 ": "materials"}):
        with pytest.raises(ValueError):
            check_sic_sectors({"ranges": bad}, known)


def _persist(s, accession, accepted, code, cik="0000000123"):
    xml = FIXTURE.read_bytes().replace(b"SYNTHETIC Example", accession.encode())
    digest = hashlib.sha256(xml).hexdigest()
    s.add(SourceObject(sha256=digest, relative_path="synthetic/" + digest, byte_size=len(xml),
                       media_type="application/xml"))
    s.flush()
    url = f"https://www.sec.gov/Archives/edgar/data/123/{accession.replace('-', '')}/ownership.xml"
    raw = {"accession": accession, "form": "4", "accepted_at": accepted, "filing_date": accepted[:10],
           "document_url": url, "xml_payload": xml.decode(), "xml_encoding": "utf8",
           "xml_sha256": digest}
    if code != "no header":
        raw["issuer_header"] = {"cik": cik, "sic": code}
    persist_document(s, SimpleNamespace(id=None, target={}), {"filing": raw}, {url: digest})


def test_saving_a_filing_keeps_the_newest_headers_code():
    with session() as s, s.begin():
        _persist(s, "0000000123-26-000002", "2026-09-02T18:00:00-04:00", 2836)
        assert (s.get(Issuer, "0000000123").sic, s.get(Issuer, "0000000123").sic_accession) == (
            2836, "0000000123-26-000002")
        # An older filing saved later does not revert it, nor does one without a header.
        _persist(s, "0000000123-26-000001", "2026-09-01T18:00:00-04:00", 2834)
        _persist(s, "0000000123-26-000003", "2026-09-03T18:00:00-04:00", "no header")
        # A header naming another issuer is not this issuer's.
        _persist(s, "0000000123-26-000004", "2026-09-04T18:00:00-04:00", 2000, cik="0000000999")
        s.expire_all()
        assert s.get(Issuer, "0000000123").sic == 2836
        _persist(s, "0000000123-26-000005", "2026-09-05T18:00:00-04:00", 3674)
        s.expire_all()
        assert (s.get(Issuer, "0000000123").sic, s.get(Issuer, "0000000123").sic_accession) == (
            3674, "0000000123-26-000005")


def _saved_filing(s, cik, payload, accepted=AT):
    stored = save_object(payload, "text/plain")
    if s.get(SourceObject, stored["sha256"]) is None:
        s.add(SourceObject(**stored))
    accession = f"{cik}-26-{next(NUMBERS):06d}"
    if s.get(Issuer, cik) is None:
        s.add(Issuer(id=cik, name=cik))
        s.flush()
    s.add(Filing(accession=accession, form="4", issuer_id=cik, accepted_at=accepted, visible=True))
    s.flush()
    version = FilingVersion(accession=accession, source_hash=stored["sha256"],
                            parser_version="synthetic", data={})
    s.add(version)
    s.flush()
    s.get(Filing, accession).current_version = version.id
    return accession


def test_a_round_reads_each_unread_issuers_newest_saved_file(monkeypatch):
    evening = datetime(2026, 11, 3, 1, tzinfo=timezone.utc)  # Monday evening in New York.
    monkeypatch.setattr(sic, "now", lambda: evening)
    monkeypatch.setattr(idle, "now", lambda: evening)
    monkeypatch.setattr(idle, "rules", lambda *_: None)
    with session() as s, s.begin():
        _saved_filing(s, "0000000123", header("[1311]").encode(), AT - timedelta(days=3))
        newest = _saved_filing(s, "0000000123", header().encode())
        # Its newest saved file is the XML alone: read, no code.
        xml = _saved_filing(s, "0000000124", FIXTURE.read_bytes())
        s.add(Issuer(id="0000000125", name="no filing"))
        s.add(Issuer(id="0000000126", name="read", sic=4911, sic_accession="x"))
    assert sic.due()
    sic.run(lambda: False)
    with session() as s:
        read_codes = {row.id: (row.sic, row.sic_accession) for row in s.scalars(select(Issuer))}
        assert read_codes == {"0000000123": (2836, newest), "0000000124": (None, xml),
                              "0000000125": (None, ""), "0000000126": (4911, "x")}
        assert (s.get(SourcePoll, idle.KEY).catchup or {}).get("holder") is None
        assert s.get(SourcePoll, sic.KIND).next_poll_at > evening
    monkeypatch.setattr(sic, "now", lambda: evening + timedelta(minutes=5))
    assert not sic.due()
    # Outside the window nothing is due.
    monkeypatch.setattr(sic, "now", lambda: datetime(2026, 11, 3, 15, tzinfo=timezone.utc))
    with session() as s, s.begin():
        s.add(Issuer(id="0000000127", name="new"))
    assert not sic.due()


def test_a_round_writes_nothing_once_its_lease_moved_on(monkeypatch):
    evening = datetime(2026, 11, 3, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(sic, "now", lambda: evening)
    monkeypatch.setattr(idle, "now", lambda: evening)
    monkeypatch.setattr(idle, "rules", lambda *_: None)

    def lost(*_):
        raise idle.LeaseLost

    monkeypatch.setattr(idle, "fence", lost)
    with session() as s, s.begin():
        _saved_filing(s, "0000000123", header().encode())
    sic.run(lambda: False)
    with session() as s:
        assert s.get(Issuer, "0000000123").sic_accession is None


def test_the_overview_places_a_company_without_another_sector_by_its_code():
    companies()
    with session() as s, s.begin():
        # ZZZ (no GICS, no Yahoo) sells 200; ARM has a Yahoo sector, which its code does not change.
        s.get(Issuer, "0000000105").sic = 2836
        s.get(Issuer, "0000000103").sic = 6022
        seed(s, issuer="0000000106", ticker="QQQX", code="S", price="10", shares="5",
             owners=("0000000206",))
    stats = read()["stats"]
    sectors = {item["id"]: item for item in stats["sectors"]}
    assert (sectors["health_care"]["sell_amount"], sectors["health_care"]["sic_companies"]) == ("200.00", 1)
    assert sectors["information_technology"]["sic_companies"] == 0
    assert sectors["information_technology"]["buy_amount"] == "1300.00"
    assert sectors["unclassified"]["companies"] == 1 and sectors["unclassified"]["sell_amount"] == "50.00"
    # Unclassified comes last, after the sectors without trades.
    assert stats["sectors"][-1]["id"] == "unclassified"
    groups = {(item["sector"], item["id"]): item for item in stats["groups"]}
    assert groups[("health_care", "sic")]["sell_amount"] == "200.00"
    assert [item["id"] for item in read(sector="health_care")["stats"]["groups"]] == ["sic"]
    chosen = read(sector="health_care")["companies"]["items"]
    assert [item["ticker"] for item in chosen] == ["ZZZ"]
    assert [item["ticker"] for item in read(sector="unclassified")["companies"]["items"]] == ["QQQX"]


def test_the_sector_page_totals_are_those_of_the_overview():
    from iirp.insider.activity import sector_activity

    companies()
    with session() as s, s.begin():
        s.get(Issuer, "0000000105").sic = 2836
    with session() as s:
        result = sector_activity(s, at=AT)
    assert result["unclassified"]["companies"] == 0
    sectors = {item["id"]: item for item in result["sectors"]}
    # Placed by its SIC code: in the sector, in no industry group, and said so.
    care = sectors["health_care"]
    assert (care["companies"], care["ungrouped"], care["sic_companies"]) == (1, 1, 1)
    assert not any(item["companies"] for item in result["groups"] if item["sector"] == "health_care")
    assert sectors["information_technology"]["sic_companies"] == 0
    shown = {item["id"]: item for item in read()["stats"]["sectors"]}
    for name, item in sectors.items():
        assert [item[key] for key in ("companies", "buy_amount", "sell_amount", "sic_companies")] == [
            shown[name][key] for key in ("companies", "buy_amount", "sell_amount", "sic_companies")], name
