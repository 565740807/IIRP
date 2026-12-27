"""The checkup's facts read beside, or from, the SEC company facts kept for every covered company
(``[fetch] source``; iirp.checkup.fetch, iirp.sec.xbrl_parallel).

Uses a disposable iirp_v1_test_* database; every SEC answer is a trimmed sample, nothing is
requested.
"""

import json
from datetime import date, timedelta

import httpx
import pytest
from iirp.checkup import fetch
from iirp.checkup.models import CheckupFinancials, CheckupState
from iirp.db import session
from iirp.models import SecXbrlIssuer, now
from iirp.sec import xbrl_parallel
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from tests.checkup.test_fetch import ALPHABET, APPLE, JPMORGAN, ready, rows, run, tick  # noqa: F401
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401
from tests.sec.test_xbrl_facts import SAMPLES, cut, keep

pytestmark = pytest.mark.usefixtures("clean_lifecycle", "ready")


def answer(urls, files):
    def fetch_sec(url):
        urls.append(url)
        cik = url.rsplit("CIK", 1)[1][:10]
        if cik not in files:
            response = httpx.Response(404, request=httpx.Request("GET", url))
            raise httpx.HTTPStatusError("x", request=response.request, response=response)
        return json.dumps(files[cik]).encode()
    return fetch_sec


def kept(cik, doc, at):
    """The company's facts kept as a read at ``at`` would keep them."""
    parsed, _ = keep(cik, doc)
    with session() as s, s.begin():
        row = s.get(SecXbrlIssuer, cik)
        row.fetched_at = row.attempted_at = at
        row.latest_filed = parsed.latest_filed
        row.due_at = at + timedelta(days=120)


def changed(doc):
    """The same filings with one value different: no filing explains it."""
    copy = json.loads(json.dumps(doc))
    copy["facts"]["us-gaap"]["Assets"]["units"]["USD"][-1]["val"] += 1
    return copy


def test_own_source_reads_the_kept_facts_beside_and_counts_how_they_compare(monkeypatch):
    urls, earlier = [], now() - timedelta(days=2)
    monkeypatch.setattr("iirp.jobs.operations.fetch_sec", answer(urls, SAMPLES))
    # Apple kept as SEC's file; Alphabet kept before its newest filings; JPMorgan kept with a
    # value its file does not have.
    kept(APPLE, SAMPLES[APPLE], earlier)
    kept(ALPHABET, cut(SAMPLES[ALPHABET], date(2026, 7, 1)), earlier)
    kept(JPMORGAN, changed(SAMPLES[JPMORGAN]), earlier)
    tick()
    job = run()
    assert job.status == "SUCCEEDED" and job.result["message"]
    tally = job.result["parallel"]
    assert {key: tally[key] for key in xbrl_parallel.LABELS} == {
        "same": 1, "explained": 1, "unexplained": 1, "unread": 0, "error": 0}
    assert tally["seconds"] >= 0
    # The own download is what the checkup keeps.
    assert sorted(urls) == sorted(fetch.FACTS.format(cik=cik)
                                  for cik in (APPLE, ALPHABET, JPMORGAN))
    assert rows()[JPMORGAN].values == fetch.facts.read(SAMPLES[JPMORGAN])


def test_a_company_never_kept_is_unread(monkeypatch):
    monkeypatch.setattr("iirp.jobs.operations.fetch_sec", answer([], SAMPLES))
    tick()
    tally = run().result["parallel"]
    assert (tally["unread"], tally["same"]) == (3, 0)


def test_table_source_follows_the_kept_facts(monkeypatch):
    urls, at = [], now() - timedelta(hours=1)
    monkeypatch.setattr("iirp.jobs.operations.fetch_sec", answer(urls, SAMPLES))
    monkeypatch.setitem(fetch.config()["fetch"], "source", "table")
    kept(APPLE, cut(SAMPLES[APPLE], date(2026, 7, 1)), at)
    with session() as s, s.begin():
        # SEC has no facts for Alphabet; JPMorgan's facts were not read yet.
        s.add(SecXbrlIssuer(cik=ALPHABET, status="none", taxonomies=[], facts=0,
                            attempted_at=at, failures=0, reason="no_xbrl_facts",
                            due_at=at + timedelta(days=30)))
        s.add(SecXbrlIssuer(cik=JPMORGAN, status="new", taxonomies=[], facts=0,
                            attempted_at=at, failures=0, due_at=at))
        s.add(CheckupState(id=1, index_through=date(2026, 1, 1), computed={}, updated_at=now()))
    tick()
    assert run().status == "SUCCEEDED"
    # No daily index; only JPMorgan, whose facts the table has not read, is downloaded.
    assert urls == [fetch.FACTS.format(cik=JPMORGAN)]
    urls.clear()
    saved = rows()
    apple = saved[APPLE]
    assert apple.values == fetch.facts.read(cut(SAMPLES[APPLE], date(2026, 7, 1)))
    assert (apple.status, apple.fetched_at) == ("ok", at)
    assert (saved[ALPHABET].status, saved[ALPHABET].reason) == ("none", "no_xbrl_facts")
    assert saved[JPMORGAN].values == fetch.facts.read(SAMPLES[JPMORGAN])
    with session() as s:
        assert s.get(CheckupState, 1).index_through == date(2026, 1, 1)
        assert fetch._followed(s) is None
    # Read again without a newer filing: not due. With one: due, and read as kept.
    with session() as s, s.begin():
        s.get(SecXbrlIssuer, APPLE).fetched_at = now()
    with session() as s:
        assert fetch._followed(s) is None
    later = now()
    kept(APPLE, SAMPLES[APPLE], later)
    with session() as s:
        assert fetch._followed(s) == APPLE
    fetch._planned = 0.0
    tick()
    run()
    apple = rows()[APPLE]
    assert apple.values == fetch.facts.read(SAMPLES[APPLE]) and apple.fetched_at == later
    assert urls == []


def test_a_company_without_kept_facts_is_downloaded_in_table_source(monkeypatch):
    urls = []
    monkeypatch.setattr("iirp.jobs.operations.fetch_sec", answer(urls, SAMPLES))
    monkeypatch.setitem(fetch.config()["fetch"], "source", "table")
    # Only Apple is covered by the kept facts; Alphabet's read there keeps failing.
    kept(APPLE, SAMPLES[APPLE], now() - timedelta(hours=1))
    with session() as s, s.begin():
        s.add(SecXbrlIssuer(cik=ALPHABET, status="failed", taxonomies=[], facts=0,
                            attempted_at=now(), failures=9, due_at=now() + timedelta(days=1),
                            failing_since=now() - timedelta(days=5)))
    tick()
    assert run().status == "SUCCEEDED"
    assert sorted(urls) == sorted(fetch.FACTS.format(cik=cik) for cik in (ALPHABET, JPMORGAN))
    saved = rows()
    for cik in (APPLE, ALPHABET, JPMORGAN):
        assert saved[cik].values == fetch.facts.read(SAMPLES[cik])


def test_a_failure_reading_the_kept_facts_leaves_the_run_as_without(monkeypatch):
    monkeypatch.setattr("iirp.jobs.operations.fetch_sec", answer([], SAMPLES))
    for cik in (APPLE, ALPHABET, JPMORGAN):
        kept(cik, SAMPLES[cik], now() - timedelta(days=1))
    state = xbrl_parallel.state

    def failing(cik):
        if cik == APPLE:
            raise OperationalError("SELECT", {}, Exception("statement timeout"))
        return state(cik)

    monkeypatch.setattr(xbrl_parallel, "state", failing)
    tick()
    job = run()
    assert job.status == "SUCCEEDED"
    assert {key: job.result["parallel"][key] for key in ("same", "error")} == {
        "same": 2, "error": 1}
    saved = rows()
    for cik in (APPLE, ALPHABET, JPMORGAN):
        assert saved[cik].status == "ok"
        assert saved[cik].values == fetch.facts.read(SAMPLES[cik])


def test_the_source_is_own_or_table(monkeypatch):
    assert fetch.source() == "own"
    monkeypatch.setitem(fetch.config()["fetch"], "source", "file")
    with pytest.raises(ValueError):
        fetch.source()
    with session() as s:
        assert s.scalar(select(CheckupFinancials.issuer_id)) is None
