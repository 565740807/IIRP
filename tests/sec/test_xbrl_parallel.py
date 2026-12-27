"""Readers comparing their own company facts with the kept ones (iirp.sec.xbrl_parallel).

Uses a disposable iirp_v1_test_* database; the files are the checkup's trimmed samples.
"""

import json
from datetime import date, timedelta

import pytest
from iirp.checkup import facts as checkup
from iirp.db import session
from iirp.models import SecXbrlIssuer
from iirp.sec import xbrl_facts, xbrl_parallel
from sqlalchemy.exc import OperationalError

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401
from tests.sec.test_xbrl_facts import APPLE, AT, SAMPLES, cut, keep

pytestmark = pytest.mark.usefixtures("clean_lifecycle")


def read(body):
    return checkup.read(json.loads(body))


def compare(doc, read_at):
    body = json.dumps(doc).encode()
    return xbrl_parallel.side_by_side(APPLE, body, read(body), read, read_at)[0]


def test_a_difference_is_explained_by_a_filing_the_later_side_has():
    assert compare(SAMPLES[APPLE], AT) == "unread"
    keep(APPLE, SAMPLES[APPLE])  # kept at AT
    assert compare(SAMPLES[APPLE], AT + timedelta(hours=1)) == "same"
    older = cut(SAMPLES[APPLE], date(2026, 7, 1))
    # The reader's own file is older than the kept facts, read later with newer filings.
    assert compare(older, AT - timedelta(days=1)) == "explained"
    # Read after the kept facts, the reader's older file has no filing they lack.
    assert compare(older, AT + timedelta(days=1)) == "unexplained"


def test_a_new_filing_does_not_cover_a_changed_value():
    older = cut(SAMPLES[APPLE], date(2026, 7, 1))
    changed = json.loads(json.dumps(older))
    for item in changed["facts"]["us-gaap"]["Assets"]["units"]["USD"]:
        item["val"] += 1
    keep(APPLE, changed)  # kept at AT, its total assets different from SEC's
    assert compare(SAMPLES[APPLE], AT + timedelta(hours=1)) == "unexplained"


def test_a_filing_half_written_into_the_kept_facts_is_explained():
    older = cut(SAMPLES[APPLE], date(2026, 7, 1))
    parsed, _ = keep(APPLE, older)
    with session() as s, s.begin():
        s.get(SecXbrlIssuer, APPLE).latest_filed = parsed.latest_filed
    # A later read wrote half of the next filing's facts, then stopped.
    full = xbrl_facts.parse(SAMPLES[APPLE], APPLE)
    newer = min(filing.filed for filing in full.filings.values()
                if filing.filed > parsed.latest_filed)
    part = [fact for fact in full.facts if full.filings[fact.accession].filed == newer]
    with session() as s, s.begin():
        xbrl_facts.write(s, APPLE, full, part[:len(part) // 2])
    assert compare(SAMPLES[APPLE], AT + timedelta(hours=1)) == "explained"


def test_a_failure_reading_the_kept_facts_is_an_error(monkeypatch):
    keep(APPLE, SAMPLES[APPLE])

    def fail(_cik):
        raise OperationalError("SELECT", {}, Exception("statement timeout"))

    monkeypatch.setattr(xbrl_parallel, "state", fail)
    assert compare(SAMPLES[APPLE], AT) == "error"


def test_tally_and_source():
    tally = xbrl_parallel.Tally({"same": 2, "seconds": 0.5})
    tally.add("explained", 0.25)
    tally.add("error", 0.25)
    assert tally == {"same": 2, "explained": 1, "unexplained": 0, "unread": 0, "error": 1,
                     "seconds": 1.0}
    assert xbrl_parallel.source("table") == "table"
    with pytest.raises(ValueError):
        xbrl_parallel.source("both")
