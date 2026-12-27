"""Reading the covered companies' SEC company facts while idle (iirp.sec.xbrl_fetch).

Uses a disposable iirp_v1_test_* database; every SEC answer is synthetic or a trimmed sample,
nothing is requested.
"""

import json
from datetime import date, datetime, timedelta

import httpx
import pytest
from freezegun import freeze_time
from iirp.db import session
from iirp.jobs import idle
from iirp.jobs.operations import ProviderFailure
from iirp.messages import msg
from iirp.models import (
    CollectionStrategy,
    IndexConstituent,
    IndexMembership,
    Issuer,
    Job,
    LongPriceSeries,
    Security,
    SecXbrlFact,
    SecXbrlIssuer,
    SecXbrlState,
    SourcePoll,
    WatchlistItem,
    now,
)
from iirp.sec import xbrl_facts, xbrl_fetch
from iirp.sec.parse import validate_sec_url
from sqlalchemy import func, select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401
from tests.sec.test_xbrl_facts import SAMPLES, cut

pytestmark = pytest.mark.usefixtures("clean_lifecycle")
APPLE, ALPHABET, JPMORGAN = "0000320193", "0001652044", "0000019617"
FORMER, REUSED, OLD, WATCHED = "0000000041", "0000000042", "0000000043", "0000000044"


@pytest.fixture
def ready(monkeypatch):
    """SEC collection on with a contact, inside the window, nothing else to give way to."""
    monkeypatch.setattr(xbrl_fetch, "sec_configured", lambda: True)
    monkeypatch.setattr(idle, "in_window", lambda at: True)
    monkeypatch.setattr(idle, "disk_low", lambda s: False)
    monkeypatch.setattr("iirp.jobs.idle.io_pressure", lambda s: 1.0)
    today = now().date()
    with session() as s, s.begin():
        s.merge(CollectionStrategy(key="sec", enabled=True, options={}))
        for cik in (JPMORGAN, REUSED, WATCHED):
            s.add(Issuer(id=cik, name=f"Company {cik}"))
        s.flush()
        s.add(IndexConstituent(index_name="sp500", ticker="AAPL", cik=APPLE, name="Apple",
                               updated_at=now()))
        s.add(IndexMembership(index_name="nasdaq100", ticker="GOOGL", cik=ALPHABET,
                              joined_on=date(2010, 1, 4)))
        # A former member with its CIK, one without (its ticker's security has prices over
        # its membership), a ticker reused later and a member gone before the kept years.
        s.add(IndexMembership(index_name="sp500", ticker="GONE", cik=FORMER,
                              joined_on=date(2012, 3, 1), removed_on=today - timedelta(days=90)))
        s.add(IndexMembership(index_name="sp500", ticker="KEPT", joined_on=date(2014, 1, 2),
                              removed_on=today - timedelta(days=400)))
        s.add(IndexMembership(index_name="sp500", ticker="NEWCO", joined_on=date(2001, 1, 2),
                              removed_on=today - timedelta(days=500)))
        s.add(IndexMembership(index_name="sp500", ticker="OLDCO", cik=OLD,
                              joined_on=date(1990, 1, 2), removed_on=date(2000, 1, 3)))
        for symbol, cik, start in (("KEPT", JPMORGAN, date(2010, 1, 4)),
                                   ("NEWCO", REUSED, today - timedelta(days=100)),
                                   ("WTCH", WATCHED, date(2020, 1, 2))):
            security = Security(symbol=symbol, issuer_id=cik, instrument="EQUITY")
            s.add(security)
            s.flush()
            s.add(LongPriceSeries(symbol=symbol, security_id=security.id, retain_from=start,
                                  start_date=start))
        s.add(WatchlistItem(ticker="wtch"))


DIRECTORY = "https://www.sec.gov/Archives/edgar/daily-index/2026/QTR4/"


def listing(*days):
    items = [{"name": f"master.{day}.idx"} for day in days]
    return json.dumps({"directory": {"item": items}}).encode()


def answer(urls, missing=(), failing=(), files=None, index=b"", directory=b""):
    files = {**SAMPLES, **(files or {})}

    def fetch_sec(url):
        validate_sec_url(url)
        urls.append(url)
        if url.endswith("/index.json"):
            return directory
        if "/daily-index/" in url:
            return (b"CIK|Company Name|Form Type|Date Filed|Filename\n" + index)
        cik = url.rsplit("CIK", 1)[1][:10]
        if cik in missing or cik in failing or cik not in files:
            status = 500 if cik in failing else 404
            response = httpx.Response(status, request=httpx.Request("GET", url))
            raise httpx.HTTPStatusError("x", request=response.request, response=response)
        return json.dumps(files[cik]).encode()
    return fetch_sec


def run(stopping=lambda: False):
    with session() as s, s.begin():
        row = s.get(SourcePoll, xbrl_fetch.KIND)
        if row is not None:
            row.next_poll_at = now()
    assert xbrl_fetch.due()
    xbrl_fetch.run(stopping)


def issuers():
    with session() as s:
        return {row.cik: row for row in s.scalars(select(SecXbrlIssuer))}


def kept(cik=None):
    with session() as s:
        query = select(func.count()).select_from(SecXbrlFact)
        return s.scalar(query.where(SecXbrlFact.cik == cik) if cik else query)


def holder():
    with session() as s:
        row = s.get(SourcePoll, idle.KEY)
        return (row.catchup or {}).get("holder") if row else None


def test_covered_companies(ready):
    with session() as s:
        assert xbrl_fetch.covered(s, now()) == {APPLE, ALPHABET, FORMER, JPMORGAN, WATCHED}


def test_covered_companies_are_read_once_then_on_their_own_schedule(ready, monkeypatch):
    urls = []
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer(urls, missing={FORMER},
                                                         failing={WATCHED}))
    monkeypatch.setitem(xbrl_fetch.config(), "rows_per_write", 100)
    run()
    # The first round starts the daily index from yesterday: no index is read.
    assert sorted(urls) == sorted(xbrl_fetch.URL.format(cik=cik)
                                  for cik in (APPLE, ALPHABET, FORMER, JPMORGAN, WATCHED))
    saved, at = issuers(), now()
    apple = saved[APPLE]
    assert apple.status == "ok" and apple.reason is None and apple.facts == kept(APPLE) > 100
    assert apple.taxonomies == ["dei", "us-gaap"]
    assert str(apple.latest_filed) == "2026-11-03"
    assert timedelta(days=119) < apple.due_at - at <= timedelta(days=120)
    with session() as s:
        assert xbrl_facts.document(s, APPLE)["facts"]["dei"] == SAMPLES[APPLE]["facts"]["dei"]
        assert s.get(SecXbrlState, 1).index_through == xbrl_fetch._today() - timedelta(days=1)
        poll = s.get(SourcePoll, xbrl_fetch.KIND)
        assert poll.last_result["covered"] == 5
        assert poll.last_result["counts"] == {"ok": 3, "new": 0, "failed": 1, "partial": 0,
                                              "none": 1, "overdue": 0}
        assert poll.last_result["skipped"] >= 0 and poll.last_result["repeated"] >= 0
    assert (saved[FORMER].status, saved[FORMER].reason) == ("none", "no_xbrl_facts")
    assert timedelta(days=29) < saved[FORMER].due_at - at <= timedelta(days=30)
    failed = saved[WATCHED]
    assert (failed.status, failed.failures, failed.reason) == ("failed", 1, "http_500")
    assert failed.failing_since is not None and apple.failing_since is None
    assert timedelta(minutes=59) < failed.due_at - at <= timedelta(hours=1)
    # Nothing due: the round ends and the idle-window lease is free.
    assert holder() is None
    urls.clear()
    run()
    assert urls == []


@pytest.mark.parametrize("through", [17, 23])
@freeze_time("2026-12-29 15:00:00", ignore=["psycopg"])
def test_a_filing_in_the_daily_index_makes_its_company_due(ready, monkeypatch, through):
    urls = []
    old = cut(SAMPLES[APPLE], date(2026, 1, 1))
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer(urls, files={APPLE: old}))
    run()
    before = kept(APPLE)
    later = now() + timedelta(days=60)
    with session() as s, s.begin():
        for row in s.scalars(select(SecXbrlIssuer)):
            row.due_at = later
        s.get(SecXbrlState, 1).index_through = date(2026, 12, through)
    urls.clear()
    index = b"320193|Apple Inc.|10-Q|20261228|edgar/data/320193/0000320193-26-1.txt\n" \
            b"19617|JPMORGAN|8-K|20261228|edgar/data/19617/0000019617-26-1.txt\n"
    days = [20261218, 20261221, 20261222, 20261223, 20261228]
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer(urls, index=index, directory=listing(*days)))
    run()
    pending = days if through == 17 else [20261228]
    indexes = [DIRECTORY + f"master.{day}.idx" for day in pending]
    assert urls == [DIRECTORY + "index.json", *indexes, xbrl_fetch.URL.format(cik=APPLE)]
    with session() as s:
        assert s.get(SecXbrlState, 1).index_through == date(2026, 12, 28)
    assert kept(APPLE) > before
    saved = issuers()
    assert saved[APPLE].report_filed == date(2026, 12, 28)
    # The file lacks the report just listed: read again soon (``iirp.sec.xbrl_late``).
    assert saved[APPLE].due_at == saved[APPLE].reports_due_at < now() + timedelta(days=4)
    assert saved[JPMORGAN].due_at == later


def test_a_partial_file_keeps_what_is_kept(ready, monkeypatch):
    urls = []
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer(urls))
    run()
    before = kept(APPLE)
    with session() as s, s.begin():
        s.get(SecXbrlIssuer, APPLE).due_at = now()
    # SEC leaves out two years of filings.
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer(
        urls, files={APPLE: cut(SAMPLES[APPLE], date(2025, 1, 1))}))
    run()
    apple = issuers()[APPLE]
    assert (apple.status, apple.reason, kept(APPLE)) == ("ok", "partial_payload", before)
    assert timedelta(hours=23) < apple.due_at - now() <= timedelta(hours=24)
    # More than three partial files in a row count as overdue; a full file ends it.
    for times in (2, 3, 4):
        with session() as s, s.begin():
            s.get(SecXbrlIssuer, APPLE).due_at = now()
        run()
        apple = issuers()[APPLE]
        assert apple.failures == times
        assert xbrl_fetch.standing(apple, now()) == ("partial", times > 3)
    with session() as s:
        assert s.get(SourcePoll, xbrl_fetch.KIND).last_result["counts"]["overdue"] == 1
    with session() as s, s.begin():
        s.get(SecXbrlIssuer, APPLE).due_at = now()
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer(urls))
    run()
    apple = issuers()[APPLE]
    assert (apple.reason, apple.failures, apple.failing_since) == (None, 0, None)
    assert xbrl_fetch.standing(apple, now()) == ("ok", False)


def test_overdue_companies(ready, monkeypatch):
    at = now()
    with session() as s, s.begin():
        xbrl_fetch.sync(s, at)
        rows = {row.cik: row for row in s.scalars(select(SecXbrlIssuer))}
        # Waiting its turn for over three days, failing for over three days, failing lately,
        # and one SEC has no facts for.
        rows[APPLE].due_at = at - timedelta(days=4)
        rows[ALPHABET].status, rows[ALPHABET].failures = "failed", 6
        rows[ALPHABET].failing_since = at - timedelta(days=4)
        rows[JPMORGAN].failures, rows[JPMORGAN].failing_since = 1, at - timedelta(days=2)
        rows[FORMER].status, rows[FORMER].due_at = "none", at - timedelta(days=40)
        s.flush()
        assert xbrl_fetch.counts(s, at) == {"ok": 0, "new": 2, "failed": 2, "partial": 0,
                                           "none": 1, "overdue": 2}


def test_overdue_share_warns_on_the_data_page_from_when_it_was_passed(ready, monkeypatch):
    from fastapi.testclient import TestClient
    from iirp.api import health
    from iirp.api.app import app

    at = now()
    monkeypatch.setattr(health, "now", lambda: at)
    monkeypatch.setattr("iirp.jobs.providers.sec_configured", lambda: True)
    monkeypatch.setattr("iirp.storage.maintenance.storage_state", lambda: {})
    monkeypatch.setitem(xbrl_fetch.config(), "overdue_warn_share", 0.25)
    with session() as s, s.begin():
        s.add(SourcePoll(source="sec_latest", last_success_at=at))
        xbrl_fetch.sync(s, at)
        rows = {row.cik: row for row in s.scalars(select(SecXbrlIssuer))}
        for cik in (APPLE, ALPHABET, JPMORGAN):
            rows[cik].status, rows[cik].fetched_at = "ok", at - timedelta(days=10)
            rows[cik].due_at = at + timedelta(days=100)
        rows[APPLE].due_at = at - timedelta(days=5)
    with session() as s:
        # One of five overdue is within a quarter: shown, not a warning.
        assert xbrl_fetch.overdue_warning(s, at) is None
        shown = xbrl_fetch.summary(s, at)
    assert shown == {"covered": 5, "ok": 3, "new": 2, "failed": 0, "partial": 0, "none": 0,
                     "overdue": 1, "latest_read": at - timedelta(days=10), "overdue_days": 3,
                     "overdue_warn_share": 0.25, "overdue_warning": False}
    with session() as s:
        # The two never read become overdue three days after they were covered (now); the
        # second of the three passes the share.
        assert xbrl_fetch.overdue_at(issuers()[FORMER], at) is None
        assert xbrl_fetch.overdue_warning(s, at + timedelta(days=4)) == (
            3, 5, at + timedelta(days=3))
    with session() as s, s.begin():
        s.get(SecXbrlIssuer, ALPHABET).failures = 2
        s.get(SecXbrlIssuer, ALPHABET).failing_since = at - timedelta(days=3, hours=12)
    with session() as s:
        overdue, covered, since = xbrl_fetch.overdue_warning(s, at)
    # Apple overdue from two days ago, Alphabet from half a day ago: the second passed the share.
    assert (overdue, covered, since) == (2, 5, at - timedelta(hours=12))
    found = {group["key"]: group for group in health.health()["groups"]}
    group = found["sec_facts_overdue"]
    assert (group["severity"], group["since"]) == ("warning", since)
    assert group["message"] == msg("health.sec_facts_overdue", count=2, covered=5, days=3)
    with TestClient(app, headers={"X-IIRP-Client": "web"}) as client:
        system = client.get("/api/v1/system").json()["sec_facts"]
    assert (system["covered"], system["failed"], system["overdue"]) == (5, 1, 2)
    assert system["overdue_warning"] is True
    # Collection off: no warning.
    with session() as s, s.begin():
        s.get(CollectionStrategy, "sec").enabled = False
    assert "sec_facts_overdue" not in {group["key"] for group in health.health()["groups"]}


def test_overdue_time_counts_from_when_collection_was_turned_back_on(ready, monkeypatch):
    from iirp.api import health

    monkeypatch.setattr("iirp.jobs.providers.sec_configured", lambda: True)
    monkeypatch.setattr("iirp.storage.maintenance.storage_state", lambda: {})
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer([]))
    # Collection off: a round records it; the companies were due ten days before.
    with session() as s, s.begin():
        s.get(CollectionStrategy, "sec").enabled = False
        s.add(SourcePoll(source="sec_latest", last_success_at=now() + timedelta(days=5)))
        xbrl_fetch.sync(s, now() - timedelta(days=10))
    run()
    with session() as s:
        assert s.get(SourcePoll, xbrl_fetch.KIND).last_result["enabled_since"] is None
        at = now()
        assert xbrl_fetch.enabled_since(s, at) == at
    # Turned back on: the next round records when, and reads nothing (stopped at once).
    with session() as s, s.begin():
        s.get(CollectionStrategy, "sec").enabled = True
    run(stopping=lambda: True)
    with session() as s:
        on = datetime.fromisoformat(
            s.get(SourcePoll, xbrl_fetch.KIND).last_result["enabled_since"])
    assert on > now() - timedelta(minutes=5)

    def warning(at):
        monkeypatch.setattr(health, "now", lambda: at)
        found = {group["key"]: group for group in health.health()["groups"]}
        return found.get("sec_facts_overdue")

    assert warning(on + timedelta(hours=1)) is None
    late = warning(on + timedelta(days=3, hours=1))
    assert late["severity"] == "warning" and late["since"] == on + timedelta(days=3)
    assert warning(on + timedelta(days=4, hours=1))["severity"] == "critical"


def test_a_company_read_before_keeps_its_facts_when_sec_has_none(ready, monkeypatch):
    urls = []
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer(urls))
    run()
    before = kept(APPLE)
    with session() as s, s.begin():
        s.get(SecXbrlIssuer, APPLE).due_at = now()
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer(urls, missing={APPLE}))
    run()
    apple = issuers()[APPLE]
    assert (apple.status, apple.reason, kept(APPLE)) == ("ok", "no_xbrl_facts", before)
    assert timedelta(days=29) < apple.due_at - now() <= timedelta(days=30)
    assert xbrl_fetch.standing(apple, now()) == ("none", False)
    with session() as s:
        assert xbrl_facts.document(s, APPLE)["facts"]["dei"] == SAMPLES[APPLE]["facts"]["dei"]


@pytest.mark.parametrize(("day", "waits"), [
    (date(2026, 12, 9), True),     # a Wednesday SEC was open: asked for again
    (date(2026, 12, 2), False),    # over three days old
])
def test_a_missing_daily_index(ready, monkeypatch, day, waits):
    urls = []
    monkeypatch.setattr(xbrl_fetch, "_today", lambda: date(2026, 12, 10))
    monkeypatch.setattr(xbrl_fetch, "pending_days", lambda through, today: [
        d for d in (day,) if through is None or d > through])

    def missing_index(url):
        if url.endswith("/index.json"):
            return listing(day.strftime("%Y%m%d"))
        if "/daily-index/" in url:
            urls.append(url)
            response = httpx.Response(404, request=httpx.Request("GET", url))
            raise httpx.HTTPStatusError("x", request=response.request, response=response)
        return answer([])(url)

    monkeypatch.setattr(xbrl_fetch, "fetch_sec", missing_index)
    with session() as s, s.begin():
        s.add(SecXbrlState(id=1, index_through=day - timedelta(days=1), updated_at=now()))
    run()
    with session() as s:
        through = s.get(SecXbrlState, 1).index_through
    assert len(urls) == 1 and (through < day) is waits
    # The companies are read either way.
    assert issuers()[APPLE].status == "ok"


def start_index(monkeypatch, through, today):
    monkeypatch.setattr(xbrl_fetch, "_today", lambda: today)
    with session() as s, s.begin():
        s.add(SecXbrlState(id=1, index_through=through, updated_at=now()))


@pytest.mark.parametrize(("today", "listed", "through", "indexes"), [
    (24, 20261223, 23, ["master.20261223.idx"]),  # later index proves the 22nd was closed
    (25, 20261221, 21, []),  # exactly three days, still waiting
    (26, 20261221, 22, []),  # only the 22nd is over three days old
])
def test_days_missing_from_the_listing(ready, monkeypatch, today, listed, through, indexes):
    start_index(monkeypatch, date(2026, 12, 21), date(2026, 12, today))
    urls = []
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer(urls, directory=listing(listed)))
    run()
    assert [url for url in urls if "/daily-index/" in url] == [
        DIRECTORY + name for name in ["index.json", *indexes]]
    assert issuers()[APPLE].status == "ok"
    with session() as s:
        assert s.get(SecXbrlState, 1).index_through == date(2026, 12, through)


@pytest.mark.parametrize("day", [date(2026, 11, 11), date(2026, 12, 25), date(2027, 1, 1)])
def test_holidays_need_no_directory_or_index(ready, monkeypatch, day):
    start_index(monkeypatch, day - timedelta(days=1), day + timedelta(days=1))
    urls = []
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer(urls))
    run()
    assert not any("/daily-index/" in url for url in urls)
    with session() as s:
        assert s.get(SecXbrlState, 1).index_through == day


@pytest.mark.parametrize("directory", [b"{", b'{"directory":{}}', listing(20261301),
                                       b'{"directory":{"item":[{"name":"company.idx"}]}}'])
def test_unreadable_listing_never_proves_a_closure(ready, monkeypatch, caplog, directory):
    start_index(monkeypatch, date(2026, 12, 1), date(2026, 12, 10))
    urls = []
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer(urls, directory=directory))
    run()
    assert [url for url in urls if "/daily-index/" in url] == [DIRECTORY + "index.json"]
    assert caplog.text.count("daily index listing unreadable") == 1
    assert issuers()[APPLE].status == "ok"
    with session() as s:
        assert s.get(SecXbrlState, 1).index_through == date(2026, 12, 1)


@pytest.mark.parametrize(("failed", "status"), [("index.json", 403), ("master.20261224.idx", 429)])
def test_index_failure_pauses_only_indexes_across_rounds(ready, monkeypatch, failed, status):
    start_index(monkeypatch, date(2026, 12, 23), date(2026, 12, 25))
    urls = []
    respond = answer(urls, directory=listing(20261224))

    def fetch_sec(url):
        if url == DIRECTORY + failed:
            urls.append(url)
            raise ProviderFailure(msg("source.sec.http_cooldown", status=status), 900, status,
                                  source_wait=True)
        return respond(url)

    monkeypatch.setattr(xbrl_fetch, "fetch_sec", fetch_sec)
    with freeze_time("2026-12-25 12:00:00", ignore=["psycopg"]) as clock:
        run()
        assert issuers()[APPLE].status == "ok"
        with session() as s, s.begin():
            result = s.get(SourcePoll, xbrl_fetch.KIND).last_result
            assert datetime.fromisoformat(result["index_paused_until"]) == now() + timedelta(hours=6)
            assert s.get(SecXbrlState, 1).index_through == date(2026, 12, 23)
            s.get(SecXbrlIssuer, APPLE).due_at = now()
        urls.clear()
        clock.tick(timedelta(hours=5, minutes=59))
        run()
        assert urls == [xbrl_fetch.URL.format(cik=APPLE)]
        clock.tick(timedelta(minutes=1))
        monkeypatch.setattr(xbrl_fetch, "fetch_sec", respond)
        run()
        assert urls[1:] == [DIRECTORY + "index.json", DIRECTORY + "master.20261224.idx"]
        with session() as s:
            assert s.get(SecXbrlState, 1).index_through == date(2026, 12, 24)


def test_an_interrupted_write_goes_on_next_round(ready, monkeypatch):
    urls = []
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer(urls))
    monkeypatch.setitem(xbrl_fetch.config(), "rows_per_write", 50)
    calls = []

    def stopping():
        calls.append(1)
        # Stop during Apple's writes (the first company read, being oldest due).
        return 3 < len(calls) < 6

    with session() as s, s.begin():
        xbrl_fetch.sync(s, now())
        for row in s.scalars(select(SecXbrlIssuer)):
            row.due_at = now() + timedelta(seconds=1 if row.cik == APPLE else 30)
        s.get(SecXbrlIssuer, APPLE).due_at = now() - timedelta(minutes=1)
    run(stopping)
    partly = kept(APPLE)
    assert 0 < partly and issuers()[APPLE].status == "new"
    run()
    apple = issuers()[APPLE]
    assert apple.status == "ok" and kept(APPLE) == apple.facts > partly


def test_gives_way_to_sec_work_and_waits_out_a_source_cooldown(ready, monkeypatch):
    urls = []
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer(urls))
    with session() as s, s.begin():
        s.add(Job(kind="sec_discover", title="t", idempotency_key="k", status="QUEUED",
                  available_at=now() - timedelta(seconds=1)))
    run()
    assert urls == []
    with session() as s:
        row = s.get(SourcePoll, idle.KEY)
        assert (row.last_result or {}).get("reasons", {}).get(xbrl_fetch.KIND, {}).get(
            "reason") == "sec_busy"
    with session() as s, s.begin():
        s.query(Job).delete()

    def cooling(url):
        raise ProviderFailure(msg("source.sec.http_cooldown", status=429), 600, 429,
                              source_wait=True)

    monkeypatch.setattr(xbrl_fetch, "fetch_sec", cooling)
    run()
    assert {row.status for row in issuers().values()} == {"new"}
    assert holder() is None
    with session() as s:
        assert s.get(SourcePoll, xbrl_fetch.KIND).next_poll_at > now() + timedelta(minutes=9)


def test_a_company_no_longer_covered_is_not_read(ready, monkeypatch):
    urls = []
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer(urls))
    with session() as s, s.begin():
        xbrl_fetch.sync(s, now())
        s.query(WatchlistItem).delete()
        xbrl_fetch.sync(s, now())
    run()
    assert xbrl_fetch.URL.format(cik=WATCHED) not in urls
    assert issuers()[WATCHED].due_at is None
    with session() as s, s.begin():
        s.add(WatchlistItem(ticker="WTCH"))
        xbrl_fetch.sync(s, now())
    assert issuers()[WATCHED].due_at is not None


def test_a_member_whose_prices_are_not_saved_yet(ready):
    # A membership without a CIK whose ticker's series has no prices yet is not covered.
    with session() as s, s.begin():
        s.add(Issuer(id="0000000046", name="Unread"))
        s.flush()
        security = Security(symbol="UNRD", issuer_id="0000000046", instrument="EQUITY")
        s.add(security)
        s.flush()
        s.add(LongPriceSeries(symbol="UNRD", security_id=security.id, retain_from=date(2020, 1, 2)))
        s.add(IndexMembership(index_name="sp500", ticker="UNRD", joined_on=date(2021, 1, 4)))
    with session() as s:
        assert xbrl_fetch.covered(s, now()) == {APPLE, ALPHABET, FORMER, JPMORGAN, WATCHED}


def test_a_watched_stock_matches_its_saved_symbol(ready):
    with session() as s, s.begin():
        s.add(Issuer(id="0000000045", name="Dotted"))
        s.flush()
        s.add(Security(symbol="DOT.A", issuer_id="0000000045", instrument="EQUITY"))
        s.add(Security(symbol="DOTA", issuer_id=JPMORGAN, instrument="EQUITY"))
        s.add(WatchlistItem(ticker="dot-a"))
    with session() as s:
        assert "0000000045" in xbrl_fetch.covered(s, now())


def test_off_outside_the_window_or_without_sec(ready, monkeypatch):
    urls = []
    monkeypatch.setattr(xbrl_fetch, "fetch_sec", answer(urls))
    monkeypatch.setattr(idle, "in_window", lambda at: False)
    assert not xbrl_fetch.due()
    monkeypatch.setattr(idle, "in_window", lambda at: True)
    monkeypatch.setattr(xbrl_fetch, "sec_configured", lambda: False)
    run()
    assert urls == [] and issuers() == {}


def test_daily_index_lists_the_annual_and_quarterly_filers():
    payload = (b"Description: Daily Index of EDGAR Dissemination Feed by Company Name\n\n"
               b"CIK|Company Name|Form Type|Date Filed|Filename\n"
               b"--------------------------------------------------------------------------------\n"
               b"320193|Apple Inc.|10-K|20261031|edgar/data/320193/0000320193-26-000105.txt\n"
               b"19617|JPMORGAN CHASE & CO|10-Q/A|20261031|edgar/data/19617/0000019617-26-1.txt\n"
               b"1652044|Alphabet Inc.|4|20261031|edgar/data/1652044/0001652044-26-1.txt\n")
    assert xbrl_fetch.filers(payload) == {APPLE, JPMORGAN}
    with pytest.raises(ValueError):
        xbrl_fetch.filers(b"not an index")
