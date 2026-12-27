"""Reports SEC's company facts leave out, read from the reports themselves (iirp.sec.xbrl_late,
iirp.sec.xbrl_report).

Uses a disposable iirp_v1_test_* database; the reports are Apple's trimmed company facts written
as an XBRL instance and synthetic ones, nothing is requested.
"""

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from iirp.checkup import fetch as checkup
from iirp.checkup.models import CheckupFinancials
from iirp.db import session
from iirp.jobs.operations import ProviderFailure
from iirp.messages import msg
from iirp.models import SecXbrlFiling, SecXbrlIssuer, SourcePoll, now
from iirp.sec import xbrl_facts, xbrl_fetch, xbrl_late, xbrl_parallel, xbrl_report
from iirp.sec.parse import validate_sec_url
from sqlalchemy import select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401
from tests.sec.test_xbrl_facts import APPLE, SAMPLES, cut
from tests.sec.test_xbrl_fetch import answer, issuers, ready, run  # noqa: F401

pytestmark = pytest.mark.usefixtures("clean_lifecycle")
HEAD = ('<?xml version="1.0"?><xbrl xmlns="http://www.xbrl.org/2003/instance"'
        ' xmlns:dei="http://xbrl.sec.gov/dei/2026" xmlns:us-gaap="http://fasb.org/us-gaap/2026"'
        ' xmlns:own="http://www.example.com/2026"'
        ' xmlns:xbrldi="http://xbrl.org/2006/xbrldi">')
UNITS = ('<unit id="usd"><measure>iso4217:USD</measure></unit>'
         '<unit id="shares"><measure>shares</measure></unit>'
         '<unit id="usd-per-share"><divide><unitNumerator><measure>iso4217:USD</measure>'
         '</unitNumerator><unitDenominator><measure>shares</measure></unitDenominator></divide>'
         '</unit>')
NAMES = {"USD": "usd", "shares": "shares", "USD/shares": "usd-per-share"}


def context(name, end, start=None, cik=APPLE, member=None):
    period = f"<startDate>{start}</startDate><endDate>{end}</endDate>" if start \
        else f"<instant>{end}</instant>"
    segment = ('<segment><xbrldi:explicitMember dimension="dei:LegalEntityAxis">'
               f'{member}</xbrldi:explicitMember></segment>') if member else ""
    return (f'<context id="{name}"><entity><identifier scheme="http://www.sec.gov/CIK">{cik}'
            f'</identifier>{segment}</entity><period>{period}</period></context>')


def fact(tag, place, value, unit="usd", decimals="-6"):
    return f'<{tag} contextRef="{place}" decimals="{decimals}" unitRef="{unit}">{value}</{tag}>'


def instance(*parts):
    return (HEAD + UNITS + "".join(parts) + "</xbrl>").encode()


def parsed(*parts):
    return {(item.concept[1], item.end.isoformat(), item.days): item.value
            for item in xbrl_report.parse(instance(*parts), APPLE, "a-1")}


def test_a_report_gives_the_companys_own_totals_alone():
    found = parsed(
        # Facts may stand before the contexts they name.
        fact("us-gaap:Assets", "end", "5000000000"),
        context("end", "2026-09-30"), context("year", "2026-09-30", "2026-01-01"),
        context("unit", "2026-09-30", member="own:SubsidiaryMember"),
        context("other", "2026-09-30", cik="0000000009"),
        fact("us-gaap:Assets", "unit", "7"), fact("us-gaap:Assets", "other", "8"),
        fact("us-gaap:NetIncomeLoss", "year", "-120000000"),
        fact("us-gaap:EarningsPerShareBasic", "year", "-1.25", "usd-per-share", "2"),
        fact("dei:EntityCommonStockSharesOutstanding", "end", "14700000", "shares", "INF"),
        # Another unit, a concept not kept, one of the company's own and an empty value.
        fact("us-gaap:StockholdersEquity", "end", "5", "shares"),
        fact("us-gaap:Goodwill", "end", "5"), fact("own:Assets", "end", "6"),
        '<us-gaap:ProfitLoss contextRef="year" unitRef="usd"/>')
    assert found == {("Assets", "2026-09-30", 0): 5000000000,
                     ("NetIncomeLoss", "2026-09-30", 273): -120000000,
                     ("EarningsPerShareBasic", "2026-09-30", 273): Decimal("-1.25"),
                     ("EntityCommonStockSharesOutstanding", "2026-09-30", 0): 14700000}


def test_a_value_given_twice_keeps_the_most_precise():
    rounded, exact = (fact("us-gaap:Assets", "end", value, decimals=decimals)
                      for value, decimals in (("5000000000", "-9"), ("5012000000", "-6")))
    for parts in ((rounded, exact), (exact, rounded)):
        assert parsed(context("end", "2026-09-30"), *parts) == {
            ("Assets", "2026-09-30", 0): 5012000000}


@pytest.mark.parametrize(("body", "reason"), [
    (b"<html><body>Not found</body></html>", "sec_report_not_xbrl"),
    (b"<xbrl", "sec_report_unreadable"),
    (instance(context("end", "2026-09-30", cik="0000000009")), "sec_report_cik_conflict"),
])
def test_another_file_is_refused(body, reason):
    with pytest.raises(ValueError, match=reason):
        xbrl_report.parse(body, APPLE, "a-1")


# Apple's file without its newest annual report, and that report.
LATE = date(2026, 11, 1)
SHORT = cut(SAMPLES[APPLE], LATE)


def report():
    """(accession, day filed, form, XBRL instance) of the report ``SHORT`` leaves out."""
    parts, places, last = [], {}, None
    for taxonomy, tags in SAMPLES[APPLE]["facts"].items():
        for tag, body in tags.items():
            for unit, items in body["units"].items():
                for item in items:
                    if item["filed"] < LATE.isoformat() or unit not in NAMES:
                        continue
                    last = item
                    place = places.setdefault((item["end"], item.get("start")),
                                              f"c{len(places)}")
                    parts.append(fact(f"{taxonomy}:{tag}", place, item["val"], NAMES[unit]))
    parts += [context(name, *period) for period, name in places.items()]
    return last["accn"], last["filed"], last["form"], instance(*parts)


ACCESSION, FILED, FORM, INSTANCE = report()


def filings(*newer):
    rows = [*newer, (FORM, ACCESSION, FILED, "aapl-20260926.htm", 1),
            ("8-K", "x-1", "2026-10-30", "a.htm", 1),
            ("10-Q", "0000320193-26-000001", "2026-07-31", "q.htm", 1)]
    names = ("form", "accessionNumber", "filingDate", "primaryDocument", "isXBRL")
    return json.dumps({"filings": {"recent": dict(zip(names, map(list, zip(*rows))))}}).encode()


@pytest.fixture
def source(ready, monkeypatch):  # noqa: F811
    """SEC's answers: Apple's company facts (``files``) without the report, its list of filings
    and the report (``body``, None: not found); the addresses asked, in order."""
    given = {"files": {APPLE: SHORT}, "body": INSTANCE, "list": filings(), "urls": []}

    def fetch_sec(url):
        validate_sec_url(url)
        if "/submissions/" in url:
            given["urls"].append(url)
            return given["list"]
        if "/Archives/edgar/data/" in url:
            given["urls"].append(url)
            if given["body"] is None:
                response = httpx.Response(404, request=httpx.Request("GET", url))
                raise httpx.HTTPStatusError("x", request=response.request, response=response)
            return given["body"]
        return answer(given["urls"], files=given["files"])(url)

    monkeypatch.setattr(xbrl_fetch, "fetch_sec", fetch_sec)
    monkeypatch.setattr(xbrl_late, "fetch_sec", fetch_sec)
    monkeypatch.setattr("iirp.jobs.operations.fetch_sec", fetch_sec)
    # Only Apple: the others' samples would be behind too as time goes on.
    monkeypatch.setattr(xbrl_fetch, "covered", lambda s, at: {APPLE})
    return given


def listed(day=FILED):
    """The daily index has listed Apple's report of ``day`` and Apple is due."""
    with session() as s, s.begin():
        s.add(SecXbrlIssuer(cik=APPLE, status="new", attempted_at=now(), due_at=now(),
                            report_filed=date.fromisoformat(day)))


def looks(urls):
    return [url.rsplit("/", 1)[1] for url in urls if "companyfacts" not in url
            and "daily-index" not in url]


def read_filings():
    with session() as s:
        return {row.accession: row for row in s.scalars(select(SecXbrlFiling).where(
            SecXbrlFiling.read_at.is_not(None)))}


def stored(**options):
    with session() as s:
        return xbrl_facts.document(s, APPLE, **options)


def test_a_missing_report_is_read_and_gives_way_to_company_facts(source):
    listed()
    run()
    assert looks(source["urls"]) == [f"CIK{APPLE}.json", "aapl-20260926_htm.xml"]
    kept = read_filings()
    assert list(kept) == [ACCESSION] and str(kept[ACCESSION].filed) == FILED
    # The facts read as SEC's whole file; those of company facts alone as the file it gave.
    assert checkup.facts.read(stored()) == checkup.facts.read(SAMPLES[APPLE])
    assert checkup.facts.read(stored(reports=False)) == checkup.facts.read(SHORT)
    assert xbrl_parallel.state(APPLE)[1] == stored(reports=False)
    row, at = issuers()[APPLE], now()
    assert row.reports_due_at is None and str(row.latest_filed) < FILED
    assert timedelta(days=29) < row.due_at - at <= timedelta(days=30)
    with session() as s:
        saved = s.get(SourcePoll, xbrl_fetch.KIND).last_result["reports"]
    assert saved["requests"] == 2
    # Read again without it: nothing is looked for a second time.
    with session() as s, s.begin():
        s.get(SecXbrlIssuer, APPLE).due_at = now()
    run()
    assert len(looks(source["urls"])) == 2 and list(read_filings()) == [ACCESSION]
    # Company facts list the report, with another value for one of its facts.
    whole = json.loads(json.dumps(SAMPLES[APPLE]))
    item = next(item for item in whole["facts"]["us-gaap"]["Assets"]["units"]["USD"]
                if item["accn"] == ACCESSION)
    item["val"] += 1
    source["files"][APPLE] = whole
    with session() as s, s.begin():
        s.get(SecXbrlIssuer, APPLE).due_at = now()
    run()
    assert read_filings() == {} and len(looks(source["urls"])) == 2
    assert checkup.facts.read(stored()) == checkup.facts.read(whole)
    row, at = issuers()[APPLE], now()
    assert timedelta(days=119) < row.due_at - at <= timedelta(days=120)


def test_a_report_just_listed_is_waited_for(source):
    today = xbrl_late._day(now())
    listed(today.isoformat())
    run()
    row, at = issuers()[APPLE], now()
    assert looks(source["urls"]) == []
    assert timedelta(days=2) < row.due_at - at <= timedelta(days=3)
    assert row.reports_due_at == row.due_at


@pytest.mark.parametrize("case", ["none", "not_found", "unreadable", "spent"])
def test_a_report_not_read_leaves_the_facts_as_they_are(source, monkeypatch, case):
    if case == "none":
        source["list"] = filings(("10-Q", "z", "2027-02-01", "scan.htm", 0))
        monkeypatch.setitem(source["files"], APPLE, SAMPLES[APPLE])
    elif case == "not_found":
        source["body"] = None
    elif case == "unreadable":
        source["body"] = b"<html></html>"
    listed("2027-02-01" if case == "none" else FILED)
    if case == "spent":
        with session() as s, s.begin():
            s.add(SourcePoll(source=xbrl_fetch.KIND, next_poll_at=now(), last_result={"reports": {
                "quarter": xbrl_late._quarter(now()),
                "requests": xbrl_late.config()["report_requests"] - 1}}))
    if case == "none":
        # Listed days ago, whatever the day of the test.
        monkeypatch.setattr(xbrl_late, "_day", lambda at: date(2027, 2, 10))
    run()
    assert len(looks(source["urls"])) == {"none": 1, "spent": 0}.get(case, 2)
    row = issuers()[APPLE]
    assert (row.reports_due_at is None) == (case != "spent")
    assert (row.report_filed is None) == (case == "none")
    assert checkup.facts.read(stored()) == checkup.facts.read(source["files"][APPLE])
    assert read_filings() == {}


def test_a_wait_sec_asks_for_ends_the_round_and_keeps_the_look(source, monkeypatch):
    listed()
    ask = xbrl_late.fetch_sec

    def cooling(url):
        if "/Archives/" in url:
            raise ProviderFailure(msg("source.sec.http_cooldown", status=429), 600, 429)
        return ask(url)

    monkeypatch.setattr(xbrl_late, "fetch_sec", cooling)
    run()
    with session() as s:
        poll = s.get(SourcePoll, xbrl_fetch.KIND)
        assert poll.last_result["reports"]["requests"] == 1
        assert poll.next_poll_at > now() + timedelta(minutes=9)
    assert issuers()[APPLE].reports_due_at is not None and read_filings() == {}


def test_a_request_without_an_answer_does_not_count(source, monkeypatch):
    listed()
    ask, down = xbrl_late.fetch_sec, [True]

    def offline(url):
        if down[0]:
            raise httpx.ConnectError("no network")
        return ask(url)

    monkeypatch.setattr(xbrl_late, "fetch_sec", offline)

    def requests():
        with session() as s:
            return s.get(SourcePoll, xbrl_fetch.KIND).last_result["reports"]["requests"]
    for _ in range(3):
        run()
        assert requests() == 0 and issuers()[APPLE].reports_due_at is not None
    down[0] = False
    run()
    assert requests() == 2 and list(read_filings()) == [ACCESSION]


@pytest.mark.parametrize(("day", "own", "sought"), [
    ("2026-08-30", None, False), ("2026-12-20", None, True), ("2026-12-20", "2026-11-03", False),
    ("2027-03-20", "2026-11-03", True), ("2028-01-05", None, False)])
def test_an_old_newest_report_means_a_later_one(ready, day, own, sought):  # noqa: F811
    # The newest report in company facts is of 2026-07-31; ``own``: one read from the report.
    at = datetime.combine(date.fromisoformat(day), datetime.min.time(), timezone.utc)
    facts = xbrl_facts.parse(SHORT, APPLE)
    with session() as s, s.begin():
        row = SecXbrlIssuer(cik=APPLE, status="ok", attempted_at=at)
        s.add(row)
        if own:
            s.add(SecXbrlFiling(cik=APPLE, accession="r-1", form="10-Q", read_at=at,
                                filed=date.fromisoformat(own)))
        s.flush()
        again = xbrl_late.after_read(s, row, facts, xbrl_fetch.FORMS, at)
        assert (row.reports_due_at is not None) == sought
        assert (again is not None) == (sought or own is not None)


def test_the_checkup_reads_a_company_again_with_its_missing_report(source, monkeypatch):
    from tests.checkup.test_fetch import run as run_checkup
    from tests.checkup.test_fetch import tick

    monkeypatch.setattr("iirp.jobs.providers.sec_configured", lambda: True)
    monkeypatch.setattr(checkup, "covered", lambda s: {APPLE: "AAPL"})
    listed()
    tick()
    run_checkup()

    def values():
        with session() as s:
            return s.get(CheckupFinancials, APPLE).values
    assert values() == checkup.facts.read(SHORT)
    run()
    checkup._planned = 0.0
    tick()
    job = run_checkup()
    assert values() == checkup.facts.read(SAMPLES[APPLE])
    # The comparison with the kept facts leaves the report out on both sides.
    assert job.result["parallel"]["same"] == 1
    with session() as s:
        assert checkup._late(s) is None
