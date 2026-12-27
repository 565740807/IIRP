"""Reading covered companies' SEC company facts while idle (iirp.checkup.fetch).

Uses a disposable iirp_v1_test_* database; every SEC answer is synthetic, nothing is requested.
"""

import json
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from iirp.checkup import fetch
from iirp.checkup.fetch import filers
from iirp.checkup.models import CheckupFinancials, CheckupState
from iirp.db import session
from iirp.jobs import idle
from iirp.jobs.operations import ProviderFailure
from iirp.jobs.queue import claim
from iirp.models import (
    CollectionStrategy,
    IndexConstituent,
    Issuer,
    IssuerPredecessor,
    Job,
    Security,
    SourcePoll,
    WatchlistItem,
    now,
)
from iirp.sec.parse import SecSourceError, validate_sec_url
from sqlalchemy import select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

SAMPLES = json.loads((Path(__file__).parent / "companyfacts_samples.json").read_text())
APPLE, ALPHABET, JPMORGAN = "0000320193", "0001652044", "0000019617"


@pytest.fixture
def ready(monkeypatch):
    """SEC collection on with a contact, inside the window, nothing else to give way to."""
    monkeypatch.setattr("iirp.jobs.providers.sec_configured", lambda: True)
    monkeypatch.setattr(idle, "in_window", lambda at: True)
    monkeypatch.setattr(idle, "disk_low", lambda s: False)
    monkeypatch.setattr("iirp.jobs.idle.io_pressure", lambda s: 1.0)
    with session() as s, s.begin():
        s.merge(CollectionStrategy(key="sec", enabled=True, options={}))
        s.add(Issuer(id=APPLE, name="Apple Inc."))
        s.add(Issuer(id=ALPHABET, name="Alphabet Inc."))
        s.add(Issuer(id=JPMORGAN, name="JPMorgan Chase & Co."))
        s.add(Issuer(id="0000000009", name="Not Covered Inc."))
        s.add(IndexConstituent(index_name="sp500", ticker="AAPL", cik=APPLE, name="Apple",
                               updated_at=now()))
        s.add(IndexConstituent(index_name="nasdaq100", ticker="GOOGL", cik=ALPHABET,
                               name="Alphabet", updated_at=now()))
        s.add(Security(symbol="JPM", issuer_id=JPMORGAN, instrument="EQUITY"))
        s.add(Security(symbol="NOPE", issuer_id="0000000009", instrument="EQUITY"))
        s.add(WatchlistItem(ticker="JPM"))


DIRECTORY = "https://www.sec.gov/Archives/edgar/daily-index/2026/QTR4/"


def answer(urls, missing=(), failing=(), listed=()):
    def fetch_sec(url):
        urls.append(url)
        if url.endswith("/index.json"):
            items = [{"name": f"master.{day}.idx"} for day in listed]
            return json.dumps({"directory": {"item": items}}).encode()
        if "/daily-index/" in url:
            return (b"CIK|Company Name|Form Type|Date Filed|Filename\n"
                    + b"320193|Apple Inc.|10-Q|20261201|edgar/data/320193/0000320193-26-1.txt\n")
        cik = url.rsplit("CIK", 1)[1][:10]
        if cik in missing or cik in failing:
            status = 404 if cik in missing else 500
            response = httpx.Response(status, request=httpx.Request("GET", url))
            raise httpx.HTTPStatusError("x", request=response.request, response=response)
        return json.dumps(SAMPLES[cik]).encode()
    return fetch_sec


def tick():
    with session() as s, s.begin():
        fetch.schedule(s)


def run():
    job = claim({fetch.KIND})
    assert job is not None
    fetch.run(job, lambda: False)
    with session() as s:
        return s.get(Job, job.id)


def holder(s):
    row = s.get(SourcePoll, idle.KEY)
    return (row.catchup or {}).get("holder") if row else None


def rows():
    with session() as s:
        return {row.issuer_id: row for row in s.scalars(select(CheckupFinancials))}


def test_covered_companies_are_read_once_then_on_their_own_schedule(ready, monkeypatch):
    urls = []
    monkeypatch.setattr("iirp.jobs.operations.fetch_sec", answer(urls, missing={ALPHABET},
                                                                  failing={JPMORGAN}))
    tick()
    assert set(rows()) == {APPLE, ALPHABET, JPMORGAN}
    job = run()
    assert job.status == "SUCCEEDED"
    # The first run starts the daily index from yesterday: no index is read.
    assert sorted(urls) == sorted(fetch.FACTS.format(cik=cik) for cik in (APPLE, ALPHABET,
                                                                          JPMORGAN))
    saved, at = rows(), now()
    apple = saved[APPLE]
    assert apple.status == "ok" and apple.values["ttm"]["net_income"]["end"] == "2026-09-26"
    assert str(apple.latest_filed) == "2026-11-03"
    assert timedelta(days=119) < apple.due_at - at <= timedelta(days=120)
    assert saved[ALPHABET].status == "none" and saved[ALPHABET].reason == "no_xbrl_facts"
    assert timedelta(days=29) < saved[ALPHABET].due_at - at <= timedelta(days=30)
    failed = saved[JPMORGAN]
    assert (failed.status, failed.failures, failed.reason) == ("failed", 1, "http_500")
    assert timedelta(minutes=59) < failed.due_at - at <= timedelta(hours=1)
    with session() as s:
        assert s.get(CheckupState, 1).index_through == fetch._today() - timedelta(days=1)
        # Nothing is due: no run is queued and the idle-window lease is free.
        fetch._planned = 0.0
        fetch.schedule(s)
        assert s.scalar(select(Job.id).where(Job.kind == fetch.KIND, Job.status == "QUEUED")) \
            is None
        assert holder(s) is None


def test_a_filing_in_the_daily_index_makes_its_company_due(ready, monkeypatch):
    urls = []
    monkeypatch.setattr(fetch, "_today", lambda: date(2026, 12, 8))
    listed = [20261201, 20261202, 20261203, 20261204, 20261207]
    monkeypatch.setattr("iirp.jobs.operations.fetch_sec", answer(urls, listed=listed))
    later = now() + timedelta(days=60)
    with session() as s, s.begin():
        fetch.sync(s, now())
        for row in s.scalars(select(CheckupFinancials)):
            row.status, row.due_at = "ok", later
            row.values = {"reading": fetch.facts.READING}
        s.add(CheckupState(id=1, index_through=fetch._today() - timedelta(days=8), computed={},
                           updated_at=now()))
    tick()
    run()
    indexes = [DIRECTORY + f"master.{day}.idx" for day in listed]
    assert urls == [DIRECTORY + "index.json", *indexes, fetch.FACTS.format(cik=APPLE)]
    saved = rows()
    assert saved[APPLE].due_at > now() + timedelta(days=100)
    assert saved[ALPHABET].due_at == later
    with session() as s:
        assert s.get(CheckupState, 1).index_through >= fetch._today() - timedelta(days=3)


@pytest.mark.parametrize(("day", "listed", "requests", "advance"), [
    (date(2026, 12, 22), [20261223], ["index.json"], True),
    (date(2026, 12, 24), [20261223], ["index.json"], False),
    (date(2026, 12, 25), [], [], True),
    (date(2027, 1, 1), [], [], True),
])
def test_days_without_an_index(ready, monkeypatch, day, listed, requests, advance):
    urls = []
    monkeypatch.setattr(fetch, "_today", lambda: day + timedelta(days=1))
    monkeypatch.setattr("iirp.jobs.operations.fetch_sec", answer(urls, listed=listed))
    through = day - timedelta(days=1)
    with session() as s, s.begin():
        s.add(CheckupState(id=1, index_through=through))
    tick()
    assert run().status == "SUCCEEDED"
    assert [url for url in urls if "/daily-index/" in url] == [DIRECTORY + name for name in requests]
    assert rows()[APPLE].status == "ok"
    # A day SEC has not published yet is asked for again after a wait, not every minute.
    queued = select(Job.id).where(Job.kind == fetch.KIND, Job.status == "QUEUED")
    fetch._planned = 0.0
    tick()
    with session() as s, s.begin():
        state = s.get(CheckupState, 1)
        assert state.index_through == (day if advance else through)
        assert s.scalar(queued) is None and holder(s) is None
        assert ("index_paused_until" in state.computed) is not advance
        if not advance:
            state.computed = {**state.computed, "index_paused_until": now().isoformat()}
    fetch._planned = 0.0
    tick()
    with session() as s:
        assert (s.scalar(queued) is not None) is not advance


def test_index_pause_survives_checkup_computation(ready, monkeypatch):
    urls = []
    respond = answer(urls)

    def fetch_sec(url):
        if "/daily-index/" in url:
            urls.append(url)
            raise ProviderFailure("cooldown", 900, 403, source_wait=True)
        return respond(url)

    monkeypatch.setattr(fetch, "_today", lambda: date(2026, 12, 25))
    monkeypatch.setattr("iirp.jobs.operations.fetch_sec", fetch_sec)
    with session() as s, s.begin():
        s.add(CheckupState(id=1, index_through=date(2026, 12, 23)))
    tick()
    assert run().status == "SUCCEEDED"
    assert urls[0] == DIRECTORY + "index.json"
    with session() as s, s.begin():
        state = s.get(CheckupState, 1)
        assert state.index_through == date(2026, 12, 23)
        assert "inputs" in state.computed and "index_paused_until" in state.computed
        s.get(CheckupFinancials, APPLE).due_at = now()
    urls.clear()
    fetch._planned = 0.0
    tick()
    assert run().status == "SUCCEEDED"
    assert urls == [fetch.FACTS.format(cik=APPLE)]


def test_a_company_no_longer_covered_is_not_read(ready, monkeypatch):
    urls = []
    monkeypatch.setattr("iirp.jobs.operations.fetch_sec", answer(urls))
    with session() as s, s.begin():
        fetch.sync(s, now())
        s.add(CheckupFinancials(issuer_id="0000000009", status="ok", values={},
                                attempted_at=now(), failures=0, due_at=now()))
        s.add(CheckupState(id=1, index_through=fetch._today(), computed={}, updated_at=now()))
    tick()
    run()
    assert fetch.FACTS.format(cik="0000000009") not in urls
    assert rows()["0000000009"].due_at is None
    # Covered again, it is due at once.
    with session() as s, s.begin():
        s.add(WatchlistItem(ticker="NOPE"))
        fetch.sync(s, now())
    assert rows()["0000000009"].due_at is not None


def test_runs_only_in_the_idle_window_and_wait_out_a_source_cooldown(ready, monkeypatch):
    monkeypatch.setattr(idle, "in_window", lambda at: False)
    tick()
    with session() as s:
        assert s.scalar(select(Job.id).where(Job.kind == fetch.KIND)) is None
    monkeypatch.setattr(idle, "in_window", lambda at: True)
    fetch._planned = 0.0
    tick()

    def cooling(url):
        raise ProviderFailure("cooldown", 600, source_wait=True)

    monkeypatch.setattr("iirp.jobs.operations.fetch_sec", cooling)
    job = run()
    assert job.status == "RETRY_WAIT"
    assert rows()[APPLE].status == "new"
    with session() as s:
        assert holder(s) is None


def test_daily_index_lists_the_annual_and_quarterly_filers():
    payload = (b"Description: Daily Index of EDGAR Dissemination Feed by Company Name\n\n"
               b"CIK|Company Name|Form Type|Date Filed|Filename\n"
               b"--------------------------------------------------------------------------------\n"
               b"320193|Apple Inc.|10-K|20261031|edgar/data/320193/0000320193-26-000105.txt\n"
               b"19617|JPMORGAN CHASE & CO|10-Q/A|20261031|edgar/data/19617/0000019617-26-1.txt\n"
               b"1652044|Alphabet Inc.|4|20261031|edgar/data/1652044/0001652044-26-1.txt\n")
    assert filers(payload) == {APPLE, JPMORGAN}
    with pytest.raises(ValueError):
        filers(b"not an index")


def test_company_facts_address_is_allowed_alone():
    assert validate_sec_url(
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json"
    ) == "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json"
    for url in ("https://data.sec.gov/api/xbrl/companyfacts/CIK320193.json",
                "https://data.sec.gov/api/xbrl/companyconcept/CIK0000320193/us-gaap/Assets.json"):
        with pytest.raises(SecSourceError):
            validate_sec_url(url)


def test_values_an_earlier_reading_gave_are_read_again_once(ready, monkeypatch):
    urls, later = [], now() + timedelta(days=60)
    monkeypatch.setattr("iirp.jobs.operations.fetch_sec", answer(urls))
    with session() as s, s.begin():
        fetch.sync(s, now())
        for row in s.scalars(select(CheckupFinancials)):
            row.status, row.due_at = "ok", later
            # Apple's values were read before the reading was numbered.
            row.values = {} if row.issuer_id == APPLE else {"reading": fetch.facts.READING}
        s.add(CheckupState(id=1, index_through=fetch._today() - timedelta(days=1), computed={},
                           updated_at=now()))
    with session() as s, s.begin():
        fetch.sync(s, now())
    tick()
    run()
    assert urls == [fetch.FACTS.format(cik=APPLE)]
    with session() as s, s.begin():
        fetch.sync(s, now())
    saved = rows()
    assert saved[APPLE].values["reading"] == fetch.facts.READING
    assert saved[APPLE].due_at > now() + timedelta(days=100) and saved[JPMORGAN].due_at == later


FORMER = "0000000034"


def _split_at(day):
    """Apple's facts as two registrants': filed before ``day``, and from it."""
    parts = []
    for early in (True, False):
        facts = {taxonomy: {tag: {"units": {unit: [item for item in items
                                                  if (item["filed"] < day) == early]
                                           for unit, items in body["units"].items()}}
                            for tag, body in tags.items()}
                 for taxonomy, tags in SAMPLES[APPLE]["facts"].items()}
        parts.append({"cik": SAMPLES[APPLE]["cik"], "facts": facts})
    return parts


def _replaced(effective):
    with session() as s, s.begin():
        s.add(Issuer(id=FORMER, name="Apple Computer Inc."))
        s.flush()
        s.add(IssuerPredecessor(predecessor_id=FORMER, successor_id=APPLE, source="name",
                                effective_date=date.fromisoformat(effective), evidence={}))


def test_a_reorganized_company_is_read_with_the_registrant_it_replaced(ready, monkeypatch):
    before, after = _split_at("2026-07-01")
    monkeypatch.setitem(SAMPLES, APPLE, after)
    alone = fetch.facts.read(after)
    monkeypatch.setitem(SAMPLES, FORMER, before)
    _replaced("2026-07-01")
    urls = []
    monkeypatch.setattr("iirp.jobs.operations.fetch_sec", answer(urls))
    tick()
    run()
    assert fetch.FACTS.format(cik=FORMER) in urls
    values = rows()[APPLE].values
    assert values["shares_prior"]["end"] == "2025-10-17"
    assert values["shares_prior"] != alone["shares_prior"]
    assert len(values["quarters"]) > len(alone["quarters"])


@pytest.mark.parametrize("failing", [{FORMER}, set()])
def test_a_company_with_reports_of_its_own_from_before_is_read_alone(ready, monkeypatch, failing):
    # A company that took over another and its code (Healthpeak, 2023) has its own history. A
    # read without the other's file fails and is tried again.
    monkeypatch.setitem(SAMPLES, FORMER, SAMPLES[JPMORGAN])
    _replaced("2026-07-01")
    monkeypatch.setattr("iirp.jobs.operations.fetch_sec", answer([], failing=failing))
    tick()
    run()
    apple = rows()[APPLE]
    if failing:
        assert (apple.status, apple.reason) == ("failed", "http_500")
    else:
        assert apple.values == fetch.facts.read(SAMPLES[APPLE])
