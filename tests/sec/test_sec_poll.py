"""SEC latest polling keeps one state row and reaches its watermark.

Disposable iirp_v1_test_* database; the feed is an in-memory synthetic Atom
list served through the same parser as SEC, never the network.
"""
import logging
import os
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from iirp.db import session
from iirp.jobs.batches import defaults
from iirp.jobs.operations import ProviderFailure
from iirp.messages import decode
from iirp.models import (
    CollectionStrategy,
    Filing,
    Job,
    SourceObject,
    SourceObservation,
    SourcePoll,
    now,
)
from iirp.sec import poll as sec_poll
from sqlalchemy import func, select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

BASE = datetime(2026, 10, 5, 14, 0, tzinfo=timezone.utc)


def entry(number):
    accession = f"0001493152-26-{number:06d}"
    path = f"/Archives/edgar/data/1702924/{accession.replace('-', '')}/"
    accepted = (BASE + timedelta(seconds=number)).isoformat()
    return f"""<entry><id>urn:tag:sec.gov,2008:accession-number={accession}</id>
    <title>4 - SYNTHETIC ONLY (0001702924) (Reporting)</title>
    <category scheme="https://www.sec.gov/" term="4"/>
    <updated>{accepted}</updated><link rel="alternate" type="text/html"
    href="https://www.sec.gov{path}{accession}-index.htm"/>
    <summary type="html">&lt;b&gt;Filed:&lt;/b&gt; 2026-10-05</summary></entry>"""


class Feed:
    """Newest first, like SEC getcurrent; ``start``/``count`` paging."""

    def __init__(self, count):
        self.newest = count
        self.requests = 0

    def publish(self, count):
        self.newest += count

    def __call__(self, url):
        self.requests += 1
        query = parse_qs(urlsplit(url).query)
        start, count = int(query["start"][0]), int(query["count"][0])
        numbers = range(self.newest - start, max(0, self.newest - start - count), -1)
        body = "".join(entry(number) for number in numbers)
        return f'<feed xmlns="http://www.w3.org/2005/Atom">{body}</feed>'.encode()


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setattr("iirp.jobs.providers.sec_configured", lambda: True)
    with session() as s, s.begin():
        defaults(s)


def poll(feed):
    with session() as s, s.begin():
        row = s.get(SourcePoll, sec_poll.SOURCE)
        if row is not None:
            row.next_poll_at = now()  # Each call is due, whatever the cadence.
    return sec_poll.poll_once(fetch=feed)


def state():
    with session() as s:
        return s.get(SourcePoll, sec_poll.SOURCE)


def filings():
    with session() as s:
        return s.scalar(select(func.count()).select_from(Filing))


def test_first_poll_walks_the_feed_once_then_polls_only_new_pages():
    feed = Feed(2600)
    first = poll(feed)
    assert first["pages"] == sec_poll.POLL_PAGES and first["catchup_open"]
    row = state()
    assert row.watermark_at == BASE + timedelta(seconds=2600)
    assert row.next_poll_at <= now() + timedelta(seconds=sec_poll.CATCHUP_DELAY_SECONDS)
    assert row.last_complete_at is None
    while state().catchup:
        poll(feed)
    assert filings() == 2600
    assert state().last_complete_at is not None
    # Steady state: one page per poll and no job rows at all.
    feed.publish(30)
    requests = feed.requests
    result = poll(feed)
    assert result["head"] == "watermark_reached" and result["pages"] == 1
    assert feed.requests == requests + 1
    assert filings() == 2630
    assert state().watermark_at == BASE + timedelta(seconds=2630)
    with session() as s:
        assert s.scalar(select(func.count()).select_from(Job)) == 0


def test_burst_beyond_head_budget_is_caught_up_down_to_the_old_watermark():
    feed = Feed(100)
    while poll(feed)["catchup_open"]:
        pass
    old = state().watermark_at
    feed.publish(2500)  # More than one poll's page budget.
    result = poll(feed)
    assert result["head"] == "page_budget" and result["catchup_open"]
    assert state().catchup["watermark"] == old.isoformat()
    while state().catchup:
        poll(feed)
    assert filings() == 2600
    assert state().watermark_at == old + timedelta(seconds=2500)
    assert state().last_result["gaps"] == []


def aged(paths):
    """The files were saved long ago, as those whose rows expire are."""
    from iirp.config import settings

    for path in paths:
        os.utime(settings().runtime_dir / path, (0, 0))


def test_list_pages_expire_after_seven_days_and_are_deleted_with_observations():
    from iirp.storage.objects import expire_sources

    feed = Feed(10)
    poll(feed)
    with session() as s:
        pages = s.scalars(select(SourceObject).where(SourceObject.media_type == "application/atom+xml")).all()
        assert pages and all(page.expires_at > now() + timedelta(days=6) for page in pages)
        assert s.scalar(select(func.count()).select_from(SourceObservation)) == len(pages)
    with session() as s, s.begin():
        for page in s.scalars(select(SourceObject)):
            page.expires_at = now() - timedelta(seconds=1)
        paths = [page.relative_path for page in s.scalars(select(SourceObject))]
    aged(paths)
    removed = expire_sources()
    assert removed["objects"] == len(paths)
    with session() as s:
        assert s.scalar(select(func.count()).select_from(SourceObject)) == 0
        assert s.scalar(select(func.count()).select_from(SourceObservation)) == 0
    from iirp.config import settings
    assert not any((settings().runtime_dir / path).exists() for path in paths)
    # Facts discovered from expired pages remain.
    assert filings() == 10


def test_expired_sources_are_deleted_a_small_batch_per_transaction(monkeypatch):
    from iirp.db import engine
    from iirp.storage import objects
    from sqlalchemy import event

    with session() as s, s.begin():
        for n in range(7):
            source = objects.save_object(f"expiring {n}".encode(), "text/plain")
            objects.register_object(s, {**source, "expires_at": now() - timedelta(seconds=1)})
            s.add(SourceObservation(source_hash=source["sha256"], provider="sec", params={}))
            aged([source["relative_path"]])
    # A batch's statements read the indexes of every object it names: cold, a few
    # hundred took over 5 s on the shared disk.
    assert objects.EXPIRY_BATCH <= 25 < objects.EXPIRY_MAX_PER_TICK
    monkeypatch.setattr(objects, "EXPIRY_BATCH", 3)
    deletes = []

    def seen(conn, cursor, statement, parameters, context, many):
        if statement.startswith("DELETE FROM source_observation"):
            deletes.append(len(parameters))

    event.listen(engine(), "before_cursor_execute", seen)
    try:
        assert objects.expire_sources()["objects"] == 7
    finally:
        event.remove(engine(), "before_cursor_execute", seen)
    # Each transaction names at most a batch of objects; the tick goes on to the next batch.
    assert deletes == [3, 3, 1]
    with session() as s:
        assert s.scalar(select(func.count()).select_from(SourceObservation)) == 0


def test_a_file_saved_again_while_it_expires_is_kept():
    """A quarter's index is read again every week, just as last week's copy expires. The writer
    finds the file there and writes nothing; expiry, between that and the writer's own
    transaction, deleted it: a row without its file, on which every backup failed."""
    from iirp.config import settings
    from iirp.storage.objects import expire_sources, register_object, save_object

    payload = b"a quarter's index, unchanged since last week"
    source = save_object(payload, "text/plain")
    path = settings().runtime_dir / source["relative_path"]
    with session() as s, s.begin():
        register_object(s, {**source, "expires_at": now() - timedelta(seconds=1)})
    aged([source["relative_path"]])
    again = save_object(payload, "text/plain")
    assert expire_sources()["objects"] == 0
    with session() as s, s.begin():
        assert s.get(SourceObject, source["sha256"]) is None
        register_object(s, {**again, "expires_at": now() + timedelta(days=7)})
    assert path.read_bytes() == payload
    # Expired again a week later, unread since, it goes.
    aged([source["relative_path"]])
    with session() as s, s.begin():
        s.get(SourceObject, source["sha256"]).expires_at = now() - timedelta(seconds=1)
    assert expire_sources()["objects"] == 1 and not path.exists()


def test_permanent_registration_wins_over_expiry():
    from iirp.storage.objects import register_object, save_object

    source = save_object(b"synthetic shared content", "text/plain")
    with session() as s, s.begin():
        register_object(s, {**source, "expires_at": now() + timedelta(days=7)})
        register_object(s, source)
        register_object(s, {**source, "expires_at": now() + timedelta(days=7)})
    with session() as s:
        assert s.get(SourceObject, source["sha256"]).expires_at is None


def test_no_poll_without_contact_or_when_paused(monkeypatch):
    feed = Feed(10)
    with session() as s, s.begin():
        s.get(CollectionStrategy, "sec").enabled = False
    assert poll(feed) is None and feed.requests == 0
    with session() as s, s.begin():
        s.get(CollectionStrategy, "sec").enabled = True
    monkeypatch.setattr("iirp.jobs.providers.sec_configured", lambda: False)
    assert poll(feed) is None and feed.requests == 0


def test_source_failure_is_recorded_and_backs_off_without_moving_the_watermark():
    feed = Feed(10)
    poll(feed)
    before = state().watermark_at

    def unavailable(_url):
        raise ProviderFailure("SEC HTTP 429，共享冷却", 300, 429, source_wait=True)

    poll(unavailable)
    row = state()
    assert row.last_error and row.failures == 1
    assert row.next_poll_at >= now() + timedelta(seconds=250)
    assert row.watermark_at == before and row.lease_token is None


def test_network_error_logs_one_line_with_its_location_and_clears_on_success(caplog):
    feed = Feed(3)
    poll(feed)

    def down(_url):
        raise httpx.ConnectError("synthetic")

    with caplog.at_level(logging.WARNING):
        poll(down)
    row = state()
    error = decode(row.last_error)
    assert row.failures == 1 and error["code"] == "sec.poll_failed"
    assert error["params"]["error"] == "ConnectError" and error["params"]["where"]
    lines = [r for r in caplog.records if "sec latest poll failed" in r.getMessage()]
    assert len(lines) == 1 and lines[0].exc_info is None
    assert "where=" in lines[0].getMessage()
    feed.publish(1)
    poll(feed)
    row = state()
    assert row.failures == 0 and row.last_error is None


def test_outage_dates_survive_later_successes_and_failures(monkeypatch):
    from iirp.analysis.calendar import ET

    feed = Feed(10)
    poll(feed)
    previous = datetime(2026, 10, 15, 18, 25, tzinfo=ET)
    resumed = datetime(2026, 10, 17, 4, 12, tzinfo=ET)
    with session() as s, s.begin():
        row = s.get(SourcePoll, sec_poll.SOURCE)
        row.last_success_at = previous
    def resumed_poll(fetch):
        with session() as s, s.begin():
            s.get(SourcePoll, sec_poll.SOURCE).next_poll_at = sec_poll.now()
        return sec_poll.poll_once(fetch=fetch)

    monkeypatch.setattr(sec_poll, "now", lambda: resumed)
    resumed_poll(feed)
    expected = [["2026-10-15", "2026-10-17"]]
    assert state().last_result.get("missed_index_windows") == expected
    monkeypatch.setattr(sec_poll, "now", lambda: resumed + timedelta(minutes=5))
    resumed_poll(feed)
    assert state().last_result.get("missed_index_windows") == expected

    def unavailable(_url):
        raise ProviderFailure("synthetic unavailable", 60, 503)

    resumed_poll(unavailable)
    assert state().last_result.get("missed_index_windows") == expected
    assert state().last_success_at == resumed + timedelta(minutes=5)
