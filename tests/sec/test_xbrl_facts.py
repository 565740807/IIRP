"""SEC company facts kept as filed and read back as SEC's file (iirp.sec.xbrl_facts).

Uses a disposable iirp_v1_test_* database; the company facts are the checkup's trimmed samples
of real SEC files and synthetic ones, nothing is requested.
"""

import json
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from iirp.checkup import facts as checkup
from iirp.db import session
from iirp.dbroles import guest_tables
from iirp.models import SecXbrlConcept, SecXbrlFact, SecXbrlFiling, SecXbrlIssuer
from iirp.sec import xbrl_facts
from sqlalchemy import func, select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

pytestmark = pytest.mark.usefixtures("clean_lifecycle")


def accessioned(doc):
    """The trimmed samples leave out the filings' accession and fiscal labels: each form and
    filing date stands for one filing here."""
    numbers = {}

    def item(cik, fact):
        number = numbers.setdefault((fact["form"], fact["filed"]), len(numbers) + 1)
        return {**fact, "accn": f"{cik[:10]}-{fact['filed'][2:4]}-{number:06d}",
                "fy": int(fact["filed"][:4]), "fp": "FY" if "K" in fact["form"] else "Q"}

    cik = str(doc["cik"]).zfill(10)
    return {**doc, "facts": {taxonomy: {tag: {**body, "units": {
        unit: [item(cik, fact) for fact in facts] for unit, facts in body["units"].items()}}
        for tag, body in tags.items()} for taxonomy, tags in doc["facts"].items()}}


SAMPLES = {cik: accessioned(doc) for cik, doc in json.loads(
    (Path(__file__).parents[1] / "checkup/companyfacts_samples.json").read_text()).items()}
APPLE, ALPHABET, JPMORGAN = "0000320193", "0001652044", "0000019617"
AT = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


def keep(cik, doc):
    """Parse and write a company's file in groups of 50 rows, as a reading would."""
    parsed = xbrl_facts.parse(doc, cik)
    with session() as s, s.begin():
        s.merge(SecXbrlIssuer(cik=cik, status="ok", taxonomies=list(parsed.taxonomies),
                              facts=len(parsed.facts), fetched_at=AT, attempted_at=AT,
                              failures=0))
    added = 0
    with session() as s:
        new = xbrl_facts.unsaved(s, cik, parsed)
    for start in range(0, len(new), 50):
        with session() as s, s.begin():
            added += xbrl_facts.write(s, cik, parsed, new[start:start + 50])
    return parsed, added


def stored(cik, filed_before=None):
    with session() as s:
        return json.loads(json.dumps(xbrl_facts.document(s, cik, filed_before)))


def cut(doc, day):
    return {**doc, "facts": {taxonomy: {tag: {**body, "units": {
        unit: [item for item in items if item["filed"] < day.isoformat()]
        for unit, items in body["units"].items()}} for tag, body in tags.items()}
        for taxonomy, tags in doc["facts"].items()}}


@pytest.mark.parametrize("cik", [APPLE, ALPHABET, JPMORGAN])
def test_the_kept_document_reads_as_sec_file(cik):
    doc = SAMPLES[cik]
    parsed, added = keep(cik, doc)
    assert added == len(parsed.facts) > 100
    assert checkup.read(stored(cik)) == checkup.read(doc)
    for day in (date(2020, 1, 2), date(2024, 7, 1)):
        assert checkup.read(stored(cik, day)) == checkup.read(cut(doc, day))


def test_reading_again_adds_only_new_filings_and_keeps_the_old():
    doc = SAMPLES[APPLE]
    old = cut(doc, date(2025, 1, 1))
    parsed, added = keep(APPLE, old)
    assert added == len(parsed.facts)
    _, added = keep(APPLE, old)
    assert added == 0
    parsed, added = keep(APPLE, doc)
    newer = [f for f in parsed.facts if parsed.filings[f.accession].filed >= date(2025, 1, 1)]
    assert added == len(newer) > 0
    # A file listing less (SEC left a filing out) removes nothing.
    keep(APPLE, cut(doc, date(2023, 1, 1)))
    with session() as s:
        assert s.scalar(select(func.count()).select_from(SecXbrlFact)) == len(parsed.facts)
        assert s.scalar(select(func.count()).select_from(SecXbrlConcept)) == len(
            xbrl_facts.kept())
    assert checkup.read(stored(APPLE)) == checkup.read(doc)


def test_a_later_filing_of_a_period_is_a_row_of_its_own():
    item = {"end": "2025-12-31", "val": 100, "fy": 2025, "fp": "FY", "form": "10-K"}
    doc = {"cik": 7, "facts": {"dei": {"EntityCommonStockSharesOutstanding": {"units": {
        "shares": [{**item, "accn": "0000000007-26-000001", "filed": "2026-02-01"},
                   {**item, "val": 120, "accn": "0000000007-26-000009",
                    "form": "10-K/A", "filed": "2026-05-01"},
                   # The same period and filing again: the first value is kept.
                   {**item, "val": 999, "accn": "0000000007-26-000001", "filed": "2026-02-01"},
                   {"end": "not a date", "val": 1, "accn": "x", "form": "10-K",
                    "filed": "2026-01-01"}]}}}}}
    parsed, added = keep("0000000007", doc)
    assert (added, parsed.repeated, parsed.skipped) == (2, 1, 1)
    values = [i["val"] for i in stored("0000000007")["facts"]["dei"][
        "EntityCommonStockSharesOutstanding"]["units"]["shares"]]
    assert values == [100, 120]
    early = stored("0000000007", date(2026, 3, 1))["facts"]["dei"]
    assert [i["val"] for i in early["EntityCommonStockSharesOutstanding"]["units"]["shares"]] \
        == [100]


def test_values_periods_and_shared_reports():
    """Exact decimals, one-day and long periods, and one combined report of two companies."""
    def doc(cik, value):
        return {"cik": int(cik), "facts": {"us-gaap": {
            "EarningsPerShareBasic": {"units": {"USD/shares": [
                {"start": "2025-01-01", "end": "2025-12-31", "val": value,
                 "accn": "0000001234-26-000001", "fy": 2025, "fp": "FY", "form": "10-K",
                 "filed": "2026-02-20", "frame": "CY2025"},
                {"start": "2025-12-31", "end": "2025-12-31", "val": 0.01,
                 "accn": "0000001234-26-000001", "fy": 2025, "fp": "FY", "form": "10-K",
                 "filed": "2026-02-20"}]}},
            "NetIncomeLoss": {"units": {"USD": [
                {"start": "1990-01-01", "end": "2025-12-31", "val": -12345678901234,
                 "accn": "0000001234-26-000001", "fy": 2025, "fp": "FY", "form": "10-K",
                 "filed": "2026-02-20"}]}}}}}

    keep("0000000011", doc("0000000011", 1.23))
    keep("0000000012", doc("0000000012", 4.56))
    first, second = stored("0000000011"), stored("0000000012")
    def ordered(facts):
        return {tag: sorted(body["units"]["USD/shares" if "Share" in tag else "USD"],
                            key=lambda item: item["start"]) for tag, body in facts.items()}

    assert ordered(first["facts"]["us-gaap"]) == ordered(doc("0000000011", 1.23)["facts"][
        "us-gaap"])
    assert ordered(second["facts"]["us-gaap"])["EarningsPerShareBasic"][0]["val"] == 4.56
    with session() as s:
        assert s.scalar(select(func.count()).select_from(SecXbrlFiling)) == 2
        assert s.scalar(select(SecXbrlFact.value).where(
            SecXbrlFact.cik == "0000000011", SecXbrlFact.days == 1)) == Decimal("0.01")


def test_an_ifrs_filer_still_reads_as_one():
    doc = {"cik": 21, "facts": {
        "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"end": "2025-12-31", "val": 5, "accn": "0000000021-26-000001", "fy": 2025,
             "fp": "FY", "form": "20-F", "filed": "2026-03-01"}]}}},
        "ifrs-full": {"Revenue": {"units": {"EUR": [
            {"start": "2025-01-01", "end": "2025-12-31", "val": 9, "accn": "0000000021-26-000001",
             "fy": 2025, "fp": "FY", "form": "20-F", "filed": "2026-03-01"}]}}}}}
    keep("0000000021", doc)
    assert checkup.read(stored("0000000021"))["ifrs"] is checkup.read(doc)["ifrs"] is True


def test_other_companies_files_and_unread_companies():
    with pytest.raises(ValueError, match="sec_facts_cik_conflict"):
        xbrl_facts.parse(SAMPLES[APPLE], ALPHABET)
    with pytest.raises(ValueError, match="invalid_sec_facts"):
        xbrl_facts.parse({"cik": 7, "facts": []}, "0000000007")
    with session() as s, s.begin():
        s.add(SecXbrlIssuer(cik="0000000031", status="none", taxonomies=[], facts=0,
                            attempted_at=AT, failures=0))
        s.add(SecXbrlIssuer(cik="0000000032", status="new", taxonomies=[], facts=0,
                            attempted_at=AT, failures=0))
    for cik in ("0000000031", "0000000032", "0000000033"):
        assert stored(cik) is None
    # A company read once keeps its facts readable when SEC later has none for it.
    keep(APPLE, SAMPLES[APPLE])
    before = stored(APPLE)
    with session() as s, s.begin():
        s.get(SecXbrlIssuer, APPLE).status = "none"
    assert stored(APPLE) == before


def test_guests_read_none_of_the_facts():
    readable, private = guest_tables()
    names = {"sec_xbrl_concept", "sec_xbrl_filing", "sec_xbrl_fact", "sec_xbrl_issuer",
             "sec_xbrl_state"}
    assert names <= private and not names & readable
