"""A guest process reads what is saved: it registers no page snapshot, queues no job, reads
preferences only through the guest view, and saves reading sessions as its one write.

Each guest read runs as the guest database role (``iirp.dbroles``), whose transactions are
read-only by default: a write it attempted would fail (403 ``guest.read_only``). The owner's
reads are checked alongside. Uses a disposable iirp_v1_test_* database.
"""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from iirp import db, dbroles, display, stored_preferences, watchlist
from iirp import overview_snapshots as company_snapshots
from iirp import page_snapshots as snapshots
from iirp.analysis import provisional
from iirp.api.app import app
from iirp.config import settings
from iirp.db import begin_guest_transaction, session
from iirp.insider import entities
from iirp.insider.feed import open_feed_session, reading_sessions
from iirp.insider.views import _refresh_groups
from iirp.jobs.batch_views import batch_dismissed
from iirp.jobs.queue import claim
from iirp.market import today as market_today
from iirp.market.stock_quotes import request_stock_quotes
from iirp.models import (
    FeedSession,
    GuestSandbox,
    Job,
    OverviewSnapshot,
    PageSnapshot,
    Preferences,
    SourcePoll,
    Subscription,
    WatchlistItem,
    now,
)
from iirp.sec import contact as sec_contact
from iirp.supplement import kinds as supplement_kinds
from sqlalchemy import create_engine, event, func, select, update
from sqlalchemy.exc import DBAPIError

from tests.insider.test_overview import AT, DAY, seed
from tests.insider.test_overview_prices import quote
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401
from tests.test_guest_role import PASSWORD, guest_role, guest_url  # noqa: F401
from tests.test_guest_sandbox import KEY

# The guest database role is server-wide: files that use it run one after another.
pytestmark = pytest.mark.xdist_group("guest_role")

COMPANY = "0000000100"
WRITE = {"X-IIRP-Client": "web"}


@pytest.fixture(autouse=True)
def saved(monkeypatch):
    # The synthetic filings have no source rows to page; reads never wait for the disk.
    monkeypatch.setattr(entities, "_immutable_rows", lambda s, references: [])
    monkeypatch.setattr(company_snapshots, "_busy", lambda s: None)
    company_snapshots._last_check = snapshots._last_check = 0.0
    with session() as s, s.begin():
        seed(s, code="S", day=DAY, accepted=AT, data={"ticker": "TEST"})
        _refresh_groups(s, {(COMPANY, DAY)})
        quote(s, "TEST", "10")
        s.add(WatchlistItem(ticker="TEST", added_at=now()))


class Guest:
    """Guest mode on the guest database role, switched on after a test saved its data."""

    def __init__(self, monkeypatch):
        self.monkeypatch, self.owner_engine, self.engines = monkeypatch, db.engine, []
        dbroles.ensure(PASSWORD)

    def __call__(self):
        created = create_engine(guest_url(), connect_args={"options": "-c timezone=UTC"})
        event.listen(created, "begin", begin_guest_transaction)
        self.engines.append(created)
        self.monkeypatch.setattr(settings(), "guest", True)
        self.monkeypatch.setattr(settings(), "guest_principal_key", KEY)
        self.monkeypatch.setattr(db, "engine", lambda: created)

    def stop(self):
        self.monkeypatch.setattr(settings(), "guest", False)
        self.monkeypatch.setattr(db, "engine", self.owner_engine)


@pytest.fixture
def guest(monkeypatch):
    switch = Guest(monkeypatch)
    yield switch
    switch.stop()
    for created in switch.engines:
        created.dispose()


def counts():
    with session() as s:
        return {model.__name__: s.scalar(select(func.count()).select_from(model))
                for model in (Job, Subscription, PageSnapshot, OverviewSnapshot, SourcePoll,
                              FeedSession)}


def client():
    return TestClient(app, headers=WRITE)


def test_overview_filters_are_computed_without_registering_a_snapshot(guest, caplog):
    owner = client().get("/api/v1/insider/overview", params={"days": 7})
    assert owner.status_code == 200
    registered = counts()
    assert registered["PageSnapshot"] == 1 and registered["Job"] == 1

    guest()
    before = counts()
    response = client().get("/api/v1/insider/overview", params={"days": 90})
    assert response.status_code == 200, response.text
    assert snapshots.company.HEADER not in response.headers
    assert counts() == before
    # Not attempted: a registration on read-only transactions would fail and log it.
    assert "registration failed" not in caplog.text


def test_a_guests_overview_is_computed_beside_the_owners_saved_one(guest):
    with session() as s, s.begin():
        snapshots.register(s, "overview", {}, now())
    assert snapshots.run(claim({snapshots.KIND}), lambda: False)
    owner = client().get("/api/v1/insider/overview")
    assert owner.headers[snapshots.company.HEADER] == "current"

    # The saved read is the owner's (sizes and splits from series kept for the watchlist).
    guest()
    before = counts()
    response = client().get("/api/v1/insider/overview")
    assert response.status_code == 200 and snapshots.company.HEADER not in response.headers
    assert counts() == before


def companies(response):
    assert response.status_code == 200, response.text
    return len(response.json()["companies"]["items"])


def test_the_watchlist_filter_reads_a_guests_own_list(guest):
    filtered = {"watchlist": True, "days": 90}
    assert companies(client().get("/api/v1/insider/overview", params=filtered)) == 1
    assert client().get("/api/v1/feed", params={"watchlist": True}).status_code == 200
    # The owner's filtered overview is read ahead; a guest's never comes from it.
    assert snapshots.run(claim({snapshots.KIND}), lambda: False)

    guest()
    before = counts()
    for path in ("/api/v1/insider/overview", "/api/v1/feed"):
        anonymous = client().get(path, params=filtered)
        assert anonymous.status_code == 403
        assert anonymous.json()["detail"]["code"] == "guest.identity_required"
    signed = TestClient(app, headers={**WRITE, "Tailscale-User-Login": "guest-a@example.test"})
    response = signed.get("/api/v1/insider/overview", params=filtered)
    assert companies(response) == 0 and snapshots.company.HEADER not in response.headers
    assert counts() == before
    signed.post("/api/v1/watchlist", json={"ticker": "TEST"})
    assert companies(signed.get("/api/v1/insider/overview", params=filtered)) == 1
    feed = signed.get("/api/v1/feed", params={"watchlist": True})
    assert feed.status_code == 200 and len(feed.json()["groups"]) == 1
    # The reading session keeps the guest's codes no longer than their sandbox.
    guest.stop()
    with session() as s:
        kept = s.get(FeedSession, feed.json()["session_id"])
        assert kept.filters["watchlist"] == ["TEST"]
        assert kept.expires_at == s.scalar(select(GuestSandbox.expires_at))
    # A sandbox with an hour left ends the guest's next session, watchlist or not.
    with session() as s, s.begin():
        s.execute(update(GuestSandbox).values(created_at=GuestSandbox.created_at - timedelta(hours=2),
                                              expires_at=GuestSandbox.expires_at - timedelta(hours=2)))
        left = s.scalar(select(GuestSandbox.expires_at))
    guest()
    later = signed.get("/api/v1/feed")
    guest.stop()
    with session() as s:
        assert s.get(FeedSession, later.json()["session_id"]).expires_at == left


def test_a_guest_reads_a_watched_company_without_its_snapshot(guest):
    with session() as s, s.begin():
        company_snapshots.request(COMPANY, "TEST", s)
    assert company_snapshots.run(claim({company_snapshots.KIND}), lambda: False) is True
    with session() as s, s.begin():
        s.execute(update(OverviewSnapshot).values(stale_at=now()))
    path = f"/api/v1/companies/{COMPANY}/insider-summary"

    # Only the owner's watched companies have snapshots: a guest's read computes, as for any
    # other company, and queues nothing.
    guest()
    before = counts()
    response = client().get(path, params={"months": 6})
    assert response.status_code == 200 and company_snapshots.HEADER not in response.headers
    assert company_snapshots.lookup("summary", COMPANY, {"months": 6}) is None
    assert company_snapshots.request(COMPANY, "TEST") is None
    assert counts() == before

    # The owner's read of the same stale snapshot queues the company's next read.
    guest.stop()
    response = client().get(path, params={"months": 6})
    assert response.status_code == 200 and response.headers[company_snapshots.HEADER] == "stale"
    assert counts()["Job"] == before["Job"] + 1


def due(monkeypatch):
    """Every quote is due: today's session has opened and no snapshot is recent."""
    monkeypatch.setattr(provisional, "opened", lambda stamp: True)
    monkeypatch.setattr(provisional, "wanted", lambda row, stamp: True)
    monkeypatch.setattr(market_today, "wanted", lambda row, stamp: True)


def test_quotes_are_never_requested_by_a_guest(guest, monkeypatch):
    due(monkeypatch)
    guest()
    before = counts()
    with session() as s, s.begin():
        assert request_stock_quotes(s, ["AAPL"]) == []
        assert provisional.request(s, ["AAPL", "^GSPC"], now()) == []
    today = client().post("/api/v1/prices/today", json={"symbol": "AMZN"})
    assert today.status_code == 200, today.text
    rotation = client().post("/api/v1/sectors/rotation/today")
    assert rotation.status_code == 200, rotation.text
    assert counts() == before


def test_the_owner_still_requests_quotes(monkeypatch):
    due(monkeypatch)
    with session() as s, s.begin():
        assert len(request_stock_quotes(s, ["AAPL"])) == 1
        assert len(provisional.request(s, ["MSFT", "^GSPC"], now())) == 2
    assert client().post("/api/v1/prices/today", json={"symbol": "AMZN"}).status_code == 200
    assert counts()["Job"] == 4 and counts()["Subscription"] == 4


def test_reading_sessions_are_the_guests_one_write(guest):
    guest()
    before = counts()
    first = client().get("/api/v1/feed")
    assert first.status_code == 200, first.text
    assert first.json()["groups"]
    history = client().get(f"/api/v1/companies/{COMPANY}", params={"recent_count": 5})
    assert history.status_code == 200, history.text
    assert counts() == {**before, "FeedSession": before["FeedSession"] + 2}

    # A new filing: the update's first delta page opens the target session.
    guest.stop()
    later = DAY + timedelta(days=1)
    with session() as s, s.begin():
        seed(s, code="S", day=later, accepted=AT + timedelta(days=1), data={"ticker": "TEST"})
        _refresh_groups(s, {(COMPANY, later)})
    guest()
    updates = client().get("/api/v1/feed/updates", params={
        "session_id": first.json()["session_id"], "include_groups": True})
    assert updates.status_code == 200, updates.text
    assert updates.json()["target_session_id"] != first.json()["session_id"]
    assert counts()["FeedSession"] == before["FeedSession"] + 3
    assert counts()["Job"] == before["Job"]
    # A guest's reading sessions (the feed, a history, an update's target) last three hours,
    # not the owner's twelve.
    with session() as s:
        ends = s.scalars(select(FeedSession.expires_at)).all()
    assert len(ends) == 3 and all(end <= now() + timedelta(hours=3) for end in ends)
    assert all(end > now() + timedelta(hours=2, minutes=59) for end in ends)

    # Without the read-write transaction the reading session could not be saved.
    with pytest.raises(DBAPIError) as failure, session() as s, s.begin():
        open_feed_session(s, "all", "transaction")
    assert failure.value.orig.sqlstate == "25006"
    with session() as s, s.begin():
        reading_sessions(s)
        open_feed_session(s, "all", "transaction")


def test_guests_read_preferences_through_their_view(guest):
    display.save_display({"colors": {"preset": "colorblind"},
                          "market_strip": {"symbols": ["^GSPC"]}})
    kind = next(iter(supplement_kinds.kinds()))
    with session() as s, s.begin():
        watchlist.set_move_threshold(s, 7)
        supplement_kinds.set_used(s, kind, False)
        row = s.get(Preferences, 1, with_for_update=True)
        contact = {"name": "Example Reader", "email": "reader@example.com"}
        row.values = {**row.values, sec_contact.KEY: contact}
        row.version += 1
    sec_contact.forget_cached()
    with session() as s:
        owner = stored_preferences.saved(s)
        assert isinstance(owner, Preferences) and owner.values[sec_contact.KEY] == contact
        assert supplement_kinds.used(s, kind) is False
    owner_display = display.get_display()
    assert owner_display["colors"]["preset"] == "colorblind"

    guest()
    sec_contact.forget_cached()
    try:
        with session() as s:
            seen = stored_preferences.saved(s)
            # Only the whitelisted sections: which supplement data counts is shared.
            assert set(seen.values) == {"supplement"}
            assert seen.version == owner.version
            # A section the view keeps is read; any other one is absent and reads its default.
            assert supplement_kinds.used(s, kind) is False
            assert watchlist.move_threshold(s) == watchlist.MOVE_THRESHOLD
            assert stored_preferences.table().schema == "guest"
            s.execute(select(batch_dismissed()))
        assert sec_contact.saved_contact() is None
        # Guests see the product's display defaults, not the saved choice.
        shown = display.get_display()
        assert shown["colors"]["preset"] == "us" and shown["version"] == 1
        assert shown["market_strip"]["symbols"] != ["^GSPC"]
        response = client().get("/api/v1/display")
        assert response.status_code == 200 and response.json() == shown
    finally:
        sec_contact.forget_cached()
