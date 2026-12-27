"""A reorganized company's old issuer (CIK) is its new issuer's predecessor, from saved evidence.

The predecessor is found when SEC's ticker table moves a code to a new CIK and no longer
lists the old one, with a successor registration (8-K12B, 8-K12G3) or matching names as
evidence. The successor's page then holds both issuers' rows; the old page opens it.
"""
import re
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from iirp import overview_snapshots
from iirp.api.app import app
from iirp.db import session
from iirp.insider.entities import read_entity_history
from iirp.insider.summary import insider_summary
from iirp.jobs.handlers import execute_business
from iirp.jobs.queue import claim, create_job
from iirp.market import issuer_links, predecessors
from iirp.models import (
    EarningsSource,
    Filing,
    IndexConstituent,
    IndexMembership,
    Issuer,
    IssuerPredecessor,
    LongPriceSeries,
    Security,
    TransactionEvent,
)
from iirp.sec.fetch import run_sec_operation
from sqlalchemy import func, select, update

from tests.insider.test_entity_filters import save_company
from tests.market.test_issuer_links import lists, table
from tests.sec.test_sec_facts import clean, isolated_database  # noqa: F401

OLD, NEW, OTHER = "0000000111", "0000000222", "0000000333"
SUMMARY_AT = datetime(2026, 9, 2, 16, tzinfo=timezone.utc)


def issuers(s, old_name="SYNTHETIC Company 111", new_name="New Holdings", new_filings=False):
    """The old issuer files as XYZ before (May) and after (August) the July 1 succession."""
    save_company(s, 111, ticker="XYZ", day="2026-05-04", accepted="2026-05-05T18:00:00-04:00")
    save_company(s, 111, ticker="XYZ", suffix=2)
    s.get(Issuer, OLD).name = old_name
    if new_filings:
        save_company(s, 222, ticker="XYZ", day="2026-08-28", accepted="2026-08-28T18:00:00-04:00")
    else:
        s.add(Issuer(id=NEW, name=new_name))
    s.flush()


def succession(s, cik=NEW, form="8-K12B"):
    """The successor's submissions page as the events collection saves it."""
    s.add(EarningsSource(symbol="XYZ", provider="sec_page",
                         key=f"https://data.sec.gov/submissions/CIK{cik}.json",
                         data={"rows": [
                             {"form": "10-Q", "filingDate": "2026-08-03", "accessionNumber": "b"},
                             {"form": form, "filingDate": "2026-07-01", "accessionNumber": "a"}]}))
    s.flush()


def rows(*pairs, names=None):
    """SEC's ticker table as ``ticker_table`` reads it."""
    return [{"ticker": code, "cik": int(cik), "name": (names or {}).get(cik, f"{code} Corp")}
            for code, cik in pairs]


def recorded(s):
    return {row.predecessor_id: (row.successor_id, row.effective_date, row.source)
            for row in s.scalars(select(IssuerPredecessor))}


def test_a_succession_filing_and_a_moved_code_make_a_predecessor_once():
    with session() as s, s.begin():
        issuers(s)
        succession(s)
        table_rows = rows(("XYZ", NEW), ("ABC", OTHER))
        assert predecessors.record(s, table_rows) == {OLD: NEW}
        assert recorded(s) == {OLD: (NEW, date(2026, 7, 1), "succession_filing")}
        evidence = s.get(IssuerPredecessor, OLD).evidence
        assert evidence["form"] == "8-K12B" and evidence["code"] == "XYZ"
        # Running again records nothing new and changes nothing.
        assert predecessors.record(s, table_rows) == {}
        assert recorded(s) == {OLD: (NEW, date(2026, 7, 1), "succession_filing")}


def test_a_code_given_to_an_unrelated_company_is_not_a_predecessor():
    with session() as s, s.begin():
        issuers(s, new_name="Unrelated Ventures Inc")
        assert predecessors.find(s, rows(("XYZ", NEW))) == {}
        # A succession registration of a company the table does not move the code to.
        succession(s, cik=OTHER)
        assert predecessors.find(s, rows(("XYZ", NEW))) == {}
        # The old CIK still listed (with another code) is not replaced.
        succession(s)
        assert predecessors.find(s, rows(("XYZ", NEW), ("XYZW", OLD))) == {}
        assert predecessors.find(s, rows(("XYZ", NEW))).keys() == {OLD}


def test_names_of_one_company_are_evidence():
    with session() as s, s.begin():
        issuers(s, old_name="EXXON MOBIL CORP")
        names = {NEW: "ExxonMobil Holdings Corp"}
        assert predecessors.record(s, rows(("XYZ", NEW), names=names)) == {OLD: NEW}
        successor, effective, source = recorded(s)[OLD]
        assert source == "name" and successor == NEW
    assert predecessors.same_name("Google Inc.", "Google LLC")
    # A depositary registrant is not the company.
    assert not predecessors.same_name("LuxExperience B.V./ADR", "LuxExperience B.V.")
    assert not predecessors.same_name("GOOGLE INC.", "Alphabet Inc.")
    # Short names are no evidence: "AB" is in many names.
    assert not predecessors.same_name("AB Corp", "ABC Holdings Inc")


def test_the_effective_date_uses_the_first_visible_acceptance_in_eastern_time():
    with session() as s, s.begin():
        old = Issuer(id=OLD, name="Synthetic Corp")
        new = Issuer(id=NEW, name="Synthetic Holdings")
        s.add_all([old, new])
        s.flush()
        # Eastern midnight in September is 04:00 UTC.
        midnight = datetime(2026, 9, 2, 4, tzinfo=timezone.utc)
        s.add_all([
            Filing(issuer_id=NEW, accession="before", form="4",
                   accepted_at=midnight - timedelta(seconds=1)),
            Filing(issuer_id=NEW, accession="after", form="4",
                   accepted_at=midnight + timedelta(seconds=1)),
            Filing(issuer_id=NEW, accession="hidden", form="4", visible=False,
                   accepted_at=midnight - timedelta(days=2)),
            Filing(issuer_id=NEW, accession="undated", form="4"),
        ])
        s.flush()
        relation = predecessors.pair(s, "XYZ", old, new, new.name)
        assert relation["effective_date"] == date(2026, 9, 1)
        assert predecessors._filing_day(s, NEW, latest=True) == date(2026, 9, 2)
        assert predecessors._filing_day(s, OLD, latest=False) is None
        assert predecessors._filing_day(s, OLD, latest=True) is None


def test_both_filing_dates_use_the_issuer_index_on_a_generic_plan():
    from tests.plans import generic_plans

    with session() as s, s.begin():
        issuers(s, old_name="Synthetic Corp", new_name="Synthetic Holdings")
        old, new = s.get(Issuer, OLD), s.get(Issuer, NEW)
        plans = generic_plans(lambda: predecessors.pair(s, "XYZ", old, new, new.name), "filing")
    assert len(plans) == 2
    assert all("ix_filing_issuer_newest" in plan and "ix_filing_accepted_at" not in plan
               for plan in plans), plans


def test_the_successor_page_holds_the_predecessor_rows_before_the_succession():
    with session() as s, s.begin():
        issuers(s)
        succession(s)
        predecessors.record(s, rows(("XYZ", NEW)))
        result = read_entity_history(s, "company", NEW, "2026-01-01", "2026-12-31")
    entity, items = result["data"]["entity"], result["items"]
    # One code in the header: the successor has no filings, the predecessor's is historical.
    assert entity["ticker"] == "XYZ" and entity["other_classes"] == []
    # The May row is the predecessor's and says so; its August row is after the succession.
    assert {(row["transaction_date"], row["issuer_id"], row["predecessor"]) for row in items} \
        == {("2026-05-04", OLD, True)}
    assert {row["issuer_name"] for row in items} == {"SYNTHETIC Company 111"}

    with session() as s:
        summary = insider_summary(s, NEW, months=6, at=SUMMARY_AT)
    assert summary["trades"] == 1
    (filing,) = summary["filings"]
    assert (filing["predecessor"], filing["issuer_id"]) == (True, OLD)

    with TestClient(app) as client:
        # The old CIK's page names its successor (the browser opens that page instead).
        old = client.get(f"/api/v1/companies/{OLD}").json()["data"]
        assert old["status"] == "REPLACED" and old["entity"]["successor"]["id"] == NEW
        found = client.get("/api/v1/insider/lookup", params={"q": "XYZ"}).json()
        by_cik = {row["cik"]: row for row in found["companies"]}
        assert by_cik[OLD]["successor"] == {"cik": NEW, "name": "New Holdings"}
        page = client.get(f"/api/v1/companies/{NEW}/insider-summary").json()
        assert page["issuer_id"] == NEW


def test_the_successor_own_filings_keep_their_ticker_and_are_not_marked():
    with session() as s, s.begin():
        issuers(s, new_filings=True)
        succession(s)
        own = overview_snapshots._events(s, NEW, SUMMARY_AT)[1]
        predecessors.record(s, rows(("XYZ", NEW)))
        result = read_entity_history(s, "company", NEW, "2026-01-01", "2026-12-31")
        # The watched overview's inputs count the predecessor's rows from before July too.
        before = s.scalar(select(func.count()).where(TransactionEvent.issuer_id == OLD,
                                                     TransactionEvent.transaction_date
                                                     < date(2026, 7, 1)))
        assert overview_snapshots._events(s, NEW, SUMMARY_AT)[1] == own + before > own
    assert result["data"]["entity"]["ticker"] == "XYZ"
    assert {(row["issuer_id"], row["predecessor"]) for row in result["items"]} \
        == {(OLD, True), (NEW, False)}
    # Both issuers are the page's companies.
    assert {item["issuer_id"] for item in result["data"]["companies"]} == {OLD, NEW}


def test_an_identity_job_records_predecessors_and_links_the_code_to_the_successor():
    with session() as s, s.begin():
        issuers(s, new_name="Short list name")
        succession(s)
        security = Security(symbol="XYZ", instrument="EQUITY")
        s.add(security)
        s.flush()
        s.add(LongPriceSeries(symbol="XYZ", security_id=security.id, retain_from=date(2016, 1, 1)))
    create_job("sec_identity", {"tickers": ["ABC"]})
    job = claim(allowed_kinds={"sec_identity"})
    payload = table(("XYZ", NEW), ("ABC", OTHER))
    runner = SimpleNamespace(run=lambda kind, target, checkpoint: {
        "ok": True, "data": run_sec_operation(kind, target, fetch=lambda url: payload)})
    execute_business(job, runner=runner)
    with session() as s:
        assert recorded(s) == {OLD: (NEW, date(2026, 7, 1), "succession_filing")}
        assert s.scalar(select(Security.issuer_id).where(Security.symbol == "XYZ")) == NEW
        # A linked issuer without filings is named as SEC's table names it.
        assert s.get(Issuer, NEW).name == "XYZ Corp"
        assert s.get(Issuer, NEW).sec_tickers == "XYZ"


@pytest.mark.parametrize("named", [[NEW, OLD], [OLD, NEW]])
def test_a_code_named_with_a_predecessor_and_its_successor_links_the_successor(named):
    with session() as s, s.begin():
        issuers(s)
        s.add(IssuerPredecessor(predecessor_id=OLD, successor_id=NEW,
                                effective_date=date(2026, 7, 1), source="name", evidence={}))
        security = Security(symbol="XYZ", instrument="EQUITY")
        s.add(security)
        s.flush()
        s.add(LongPriceSeries(symbol="XYZ", security_id=security.id, retain_from=date(2016, 1, 1)))
        s.flush()
        assert issuer_links.link(s, rows(*[("XYZ", cik) for cik in named])) \
            == {"linked": {"XYZ": NEW}, "conflicts": {}}


def test_an_issuer_filing_beside_the_successor_under_the_same_name_is_not_replaced():
    with session() as s, s.begin():
        # The old issuer files in May and August; the successor files from May on.
        issuers(s, old_name="SYNTHETIC Trust, L.P.")
        save_company(s, 222, ticker="XYZ", day="2026-05-04", accepted="2026-05-05T18:00:00-04:00")
        names = {NEW: "SYNTHETIC Trust, Inc."}
        assert predecessors.find(s, rows(("XYZ", NEW), names=names)) == {}
        # Filing only until the successor's first month, it was replaced.
        s.execute(update(Filing).where(Filing.issuer_id == OLD, Filing.accepted_at > SUMMARY_AT
                                       - timedelta(days=60)).values(accepted_at=datetime(
                                           2026, 5, 20, 16, tzinfo=timezone.utc)))
        assert predecessors.find(s, rows(("XYZ", NEW), names=names)).keys() == {OLD}


def linked(s, symbol="XYZ", cik=OLD):
    security = Security(symbol=symbol, instrument="EQUITY", issuer_id=cik)
    s.add(security)
    s.flush()
    return security


def test_a_list_naming_a_member_under_a_new_cik_moves_the_company_as_a_whole():
    with session() as s, s.begin():
        # The old CIK's last filing in July, the new holding company's first in August.
        issuers(s, new_filings=True)
        s.execute(update(Filing).where(Filing.issuer_id == OLD).values(
            accepted_at=datetime(2026, 7, 6, 18, tzinfo=timezone.utc)))
        s.get(Issuer, NEW).name = "Synthetic Company 111 Holdings Corp"
        succession(s)
        security = linked(s)
        lists(s, sp500={"XYZ": OLD}, nasdaq100={"XYZ": OLD})
        s.add(IndexMembership(index_name="sp500", ticker="ABC", cik=OLD, source="observed",
                              joined_on=date(2016, 1, 4), removed_on=date(2018, 1, 2)))
        s.flush()
        assert predecessors.replaced(s, [NEW]) == [] and security.issuer_id == OLD
        lists(s, sp500={"XYZ": NEW})
        assert predecessors.replaced(s, [NEW]) == [(OLD, NEW, date(2026, 7, 1))]
        # The stock, both lists and the open intervals follow; a closed one keeps its company.
        assert security.issuer_id == NEW
        assert set(s.scalars(select(IndexConstituent.cik))) == {NEW}
        assert dict(s.execute(select(IndexMembership.ticker, IndexMembership.cik)).all()) == {
            "XYZ": NEW, "ABC": OLD}
        # A list still naming the old company changes nothing.
        lists(s, sp500={"XYZ": OLD})
        assert predecessors.replaced(s, [OLD]) == [] and security.issuer_id == NEW


@pytest.mark.parametrize(("name", "registered", "last"), [
    ("Synthetic Company 111 Holdings Corp", False, "2026-05-05"),  # no successor registration
    ("Other Industries Inc", True, "2026-05-05"),  # a registration, but of another company
    ("Synthetic Company 111 Holdings Corp", True, "2026-09-15")])  # the old one files on
def test_a_list_naming_another_cik_without_proof_moves_nothing(name, registered, last):
    with session() as s, s.begin():
        issuers(s, new_filings=True)
        s.get(Issuer, NEW).name = name
        s.execute(update(Filing).where(Filing.issuer_id == OLD).values(
            accepted_at=datetime.fromisoformat(last + "T18:00:00+00:00")))
        if registered:
            succession(s)
        security = linked(s)
        lists(s, sp500={"XYZ": NEW})
        assert predecessors.replaced(s, [NEW]) == [] and security.issuer_id == OLD


def test_a_missing_hand_kept_table_is_an_empty_one(monkeypatch, tmp_path):
    monkeypatch.setattr(predecessors, "ROOT", tmp_path)
    predecessors.hand_kept.cache_clear()
    try:
        assert predecessors.hand_kept() == {}
    finally:
        predecessors.hand_kept.cache_clear()


def test_the_hand_kept_successors_are_read_for_share_counts_only(monkeypatch):
    pairs = predecessors.hand_kept()
    assert all(re.fullmatch(r"\d{10}", cik) for old, (new, _) in pairs.items() for cik in (old, new))
    assert not set(pairs) & {new for new, _ in pairs.values()}
    assert pairs["0001001039"] == ("0001744489", date(2019, 3, 20))  # Walt Disney
    monkeypatch.setattr(predecessors, "hand_kept", lambda: {
        OLD: (NEW, date(2019, 3, 20)), OTHER: ("0000000444", date(2018, 4, 4))})
    with session() as s, s.begin():
        issuers(s)
        security = linked(s)
        assert predecessors.replaced(s, [NEW]) == [(OLD, NEW, date(2019, 3, 20))]
        # No page, link or insider history follows from the table.
        assert predecessors.follow(s) == 0 and security.issuer_id == OLD
        assert predecessors.predecessors(s, NEW) == [] and predecessors.successor(s, OLD) is None
        # What the application recorded wins.
        s.add(IssuerPredecessor(predecessor_id=OLD, successor_id=NEW, source="name",
                                effective_date=date(2026, 7, 1), evidence={}))
        s.flush()
        assert predecessors.replaced(s, [NEW]) == [(OLD, NEW, date(2026, 7, 1))]
