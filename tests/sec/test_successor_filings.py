"""A company found under a stock's code with a new CIK is looked up once for its registration."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from freezegun import freeze_time
from iirp.db import session
from iirp.market import predecessors
from iirp.models import Filing, Issuer, IssuerPredecessor, LongPriceSeries, Security, SourcePoll
from iirp.sec import successor_filings
from iirp.sec.parse import validate_sec_url
from sqlalchemy import select, update

from tests.insider.test_issuer_predecessors import NEW, OLD, issuers, linked
from tests.sec.test_sec_facts import clean, isolated_database  # noqa: F401

AT = datetime(2026, 12, 23, 9, tzinfo=timezone.utc)


def filings(*rows, cik=NEW):
    return json.dumps({"cik": cik, "filings": {"recent": {
        "form": [form for form, _ in rows], "filingDate": [day for _, day in rows],
        "accessionNumber": [f"a-{number}" for number, _ in enumerate(rows)]}}}).encode()


@pytest.fixture
def moved():
    """The old company filed last in July, one of the same name began in August."""
    with session() as s, s.begin():
        issuers(s, new_filings=True)
        s.get(Issuer, NEW).name = "Synthetic Company 111 Holdings Corp"
        s.execute(update(Filing).where(Filing.issuer_id == OLD).values(
            accepted_at=datetime(2026, 7, 6, 18, tzinfo=timezone.utc)))
        security = linked(s)
        s.add(LongPriceSeries(symbol="XYZ", security_id=security.id, retain_from=AT.date()))


def read(monkeypatch, answer, at=AT):
    asked = []

    def fetch(url):
        asked.append(validate_sec_url(url))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(successor_filings, "fetch_sec", fetch)
    with freeze_time(at, ignore=["psycopg"]):
        successor_filings.run()
    with session() as s:
        return (asked, s.get(SourcePoll, predecessors.REGISTRATIONS),
                s.scalar(select(Security.issuer_id).where(Security.symbol == "XYZ")))


def test_a_registered_successor_is_joined_after_one_request(monkeypatch, moved):
    answer = filings(("4", "2026-08-28"), ("8-K12B/A", "2026-07-20"), ("8-K12B", "2026-07-01"))
    asked, row, issuer = read(monkeypatch, answer)
    assert asked == [f"https://data.sec.gov/submissions/CIK{NEW}.json"] and issuer == NEW
    assert row.last_result == {NEW: {"form": "8-K12B", "filing_date": "2026-07-01",
                                     "accession": "a-2"}}
    with session() as s:
        [pair] = s.scalars(select(IssuerPredecessor))
        assert (pair.source, str(pair.effective_date)) == ("succession_filing", "2026-07-01")
    assert read(monkeypatch, answer, AT + timedelta(days=1))[0] == []


def test_without_a_registration_nothing_is_joined_and_it_is_not_asked_again(monkeypatch, moved):
    asked, row, issuer = read(monkeypatch, filings(("4", "2026-08-28"), ("8-K", "2026-08-01")))
    assert len(asked) == 1 and row.last_result == {NEW: None} and issuer == OLD
    assert read(monkeypatch, b"", AT + timedelta(days=1))[0] == []


@pytest.mark.parametrize("answer", [httpx.ConnectError("down"), filings(cik=OLD), b"{}"])
def test_a_failed_read_is_tried_again_the_next_day(monkeypatch, moved, answer):
    asked, row, issuer = read(monkeypatch, answer)
    assert len(asked) == 1 and row.last_result == {} and row.failures == 1 and issuer == OLD
    assert row.next_poll_at == AT + timedelta(days=1)
    assert read(monkeypatch, filings(("8-K12B", "2026-07-01")), AT + timedelta(days=1))[2] == NEW


def test_a_company_of_another_name_is_not_asked(monkeypatch, moved):
    with session() as s, s.begin():
        s.get(Issuer, NEW).name = "Other Industries Inc"
    assert read(monkeypatch, b"")[0] == []
