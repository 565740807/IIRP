"""Guests' own watchlists and display settings, in their sandboxes (``iirp.watchlist``,
``iirp.display``, ``iirp.guest.preferences``), through the application on the real guest role.

Disposable iirp_v1_test_* database; the guest role is created on the temporary test server and
dropped afterwards. Logins and codes are synthetic.
"""

import threading
import time
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from iirp import db, dbroles, display, guest, watchlist
from iirp.api.app import app
from iirp.config import settings
from iirp.db import begin_guest_transaction, engine, session
from iirp.guest import cleanup
from iirp.guest import preferences as guest_preferences
from iirp.models import (
    GuestPreferences,
    GuestSandbox,
    GuestWatchlistItem,
    Preferences,
    WatchlistItem,
)
from psycopg import errors
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.exc import DBAPIError

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401
from tests.test_guest_role import PASSWORD, guest_role, guest_url  # noqa: F401
from tests.test_guest_sandbox import KEY, A, B, as_guest, shift

# The guest database role is server-wide: files that use it run one after another.
pytestmark = pytest.mark.xdist_group("guest_role")

WRITE = {"X-IIRP-Client": "web"}
LOGINS = {A: "guest-a@example.test", B: "b@example.test"}


@pytest.fixture
def guest_process(monkeypatch):
    """Switch this process to a guest on the guest role, after a test saved the owner's data."""
    owner_engine = db.engine
    dbroles.ensure(PASSWORD)
    created = create_engine(guest_url(), connect_args={"options": "-c timezone=UTC"})
    event.listen(created, "begin", begin_guest_transaction)

    def switch(on=True):
        monkeypatch.setattr(settings(), "guest", on)
        monkeypatch.setattr(settings(), "guest_principal_key", KEY if on else "")
        monkeypatch.setattr(db, "engine", (lambda: created) if on else owner_engine)
    yield switch
    switch(False)
    created.dispose()


def client(principal=None):
    login = {"Tailscale-User-Login": LOGINS[principal]} if principal else {}
    return TestClient(app, headers={**WRITE, **login})


def tickers(response):
    assert response.status_code == 200, response.text
    return [item["ticker"] for item in response.json()["items"]]


def code(response):
    return response.json()["detail"]["code"]


def owner_rows(model):
    with engine().connect() as connection:
        return connection.scalar(select(func.count()).select_from(model))


def test_guests_keep_their_own_watchlist(guest_process):
    owner = client()
    assert tickers(owner.post("/api/v1/watchlist", json={"ticker": "OWNR"})) == ["OWNR"]
    with session() as s:
        owner_saved = (row := s.get(Preferences, 1)) and (row.values, row.version)
    guest_process()
    a, b, anonymous = client(A), client(B), client()

    # Before a first save there is no sandbox and the list is empty, not the owner's.
    assert tickers(a.get("/api/v1/watchlist")) == []
    assert owner_rows(GuestSandbox) == 0
    listed = a.post("/api/v1/watchlist", json={"ticker": "aapl"})
    assert tickers(listed) == ["AAPL"] and listed.json()["limit"] == watchlist.GUEST_LIMIT
    imported = a.post("/api/v1/watchlist/import", json={"text": "MSFT, NVDA AAPL"})
    assert imported.json()["added"] == ["MSFT", "NVDA"]
    assert imported.json()["existing"] == ["AAPL"]
    assert tickers(a.put("/api/v1/watchlist/order", json={"tickers": ["NVDA", "AAPL", "MSFT"]})) \
        == ["NVDA", "AAPL", "MSFT"]
    assert a.put("/api/v1/watchlist/threshold", json={"move_threshold": 7}).json()[
        "move_threshold"] == 7
    seen = a.put("/api/v1/watchlist/AAPL/seen", json={"at": "2026-01-02T15:00:00Z"})
    assert [item["seen_at"] for item in seen.json()["items"]] == [
        None, "2026-01-02T15:00:00Z", None]
    acknowledged = a.put("/api/v1/watchlist/acknowledged", json={"at": "2026-01-03T15:00:00Z"})
    assert acknowledged.json()["acknowledged_at"] == "2026-01-03T15:00:00Z"
    assert tickers(a.delete("/api/v1/watchlist/MSFT")) == ["NVDA", "AAPL"]
    assert tickers(a.get("/api/v1/watchlist/board")) == ["NVDA", "AAPL"]
    assert a.get("/api/v1/watchlist/news").json()["acknowledged_at"] == "2026-01-03T15:00:00Z"

    # Another guest and an anonymous one see none of it, nor the owner's.
    for other in (b, anonymous):
        state = other.get("/api/v1/watchlist")
        assert tickers(state) == [] and state.json()["move_threshold"] == watchlist.MOVE_THRESHOLD
        assert state.json()["acknowledged_at"] is None
        assert tickers(other.get("/api/v1/watchlist/board")) == []
        assert other.get("/api/v1/watchlist/news").json()["insider"] == []
    # Changes that need no list open no sandbox for B.
    b.put("/api/v1/watchlist/AAPL/seen", json={"at": "2026-01-02T15:00:00Z"})
    b.put("/api/v1/watchlist/acknowledged", json={"at": "2026-01-03T15:00:00Z"})
    assert tickers(b.delete("/api/v1/watchlist/AAPL")) == []
    assert owner_rows(GuestSandbox) == 1
    for method, path, body in (("POST", "", {"ticker": "AAPL"}), ("DELETE", "/AAPL", None),
                               ("PUT", "/threshold", {"move_threshold": 7})):
        refused = anonymous.request(method, f"/api/v1/watchlist{path}", json=body)
        assert refused.status_code == 403 and code(refused) == "guest.identity_required"
    with as_guest(db.engine(), B) as s:
        assert s.scalar(select(func.count()).select_from(GuestWatchlistItem)) == 0
        assert s.scalar(select(func.count()).select_from(GuestPreferences)) == 0

    # The owner's list and settings are as they were; the guest's rows are in the sandbox.
    guest_process(False)
    state = owner.get("/api/v1/watchlist").json()
    assert [item["ticker"] for item in state["items"]] == ["OWNR"]
    assert state["move_threshold"] == watchlist.MOVE_THRESHOLD and state["acknowledged_at"] is None
    assert state["limit"] == watchlist.LIMIT
    with session() as s:
        assert ((row := s.get(Preferences, 1)) and (row.values, row.version)) == owner_saved
        assert s.scalars(select(GuestWatchlistItem.ticker)
                         .order_by(GuestWatchlistItem.position)).all() == ["NVDA", "AAPL"]


def test_guests_keep_their_own_display(guest_process):
    owner = client()
    assert owner.put("/api/v1/display", json={"colors": {"preset": "colorblind"}}).status_code == 200
    guest_process()
    a, b, anonymous = client(A), client(B), client()
    assert a.get("/api/v1/display").json()["colors"]["preset"] == "us"
    saved = a.put("/api/v1/display", json={"colors": {"preset": "asia"},
                                            "market_strip": {"symbols": ["^GSPC"]}})
    assert saved.status_code == 200, saved.text
    shown = a.get("/api/v1/display").json()
    assert shown["colors"]["preset"] == "asia" and shown["market_strip"]["symbols"] == ["^GSPC"]
    # A change of one section keeps the other.
    a.put("/api/v1/display", json={"colors": {"preset": "colorblind"}})
    assert a.get("/api/v1/display").json()["market_strip"]["symbols"] == ["^GSPC"]
    with as_guest(db.engine(), A) as s:
        assert display.strip_selection(s) == ["^GSPC"]
    for other in (b, anonymous):
        default = other.get("/api/v1/display").json()
        assert default["colors"]["preset"] == "us" and default["version"] == 1
    refused = anonymous.put("/api/v1/display", json={"colors": {"preset": "asia"}})
    assert refused.status_code == 403 and code(refused) == "guest.identity_required"
    guest_process(False)
    assert owner.get("/api/v1/display").json()["colors"]["preset"] == "colorblind"


def test_an_expired_sandbox_takes_the_list_with_it(guest_process):
    guest_process()
    a = client(A)
    a.post("/api/v1/watchlist", json={"ticker": "AAPL"})
    a.put("/api/v1/display", json={"colors": {"preset": "asia"}})
    with engine().connect() as connection:
        first = connection.scalar(select(GuestSandbox.id))
    shift(first, timedelta(hours=2, minutes=59))
    assert tickers(a.get("/api/v1/watchlist")) == ["AAPL"]
    shift(first, timedelta(minutes=2))
    # Gone for the guest before the cleanup ran: the list and the colors.
    assert tickers(a.get("/api/v1/watchlist")) == []
    assert a.get("/api/v1/display").json()["colors"]["preset"] == "us"
    # The next save opens a new sandbox.
    assert tickers(a.post("/api/v1/watchlist", json={"ticker": "MSFT"})) == ["MSFT"]
    assert owner_rows(GuestWatchlistItem) == 2 and owner_rows(GuestPreferences) == 1
    # The worker cleans up, on the owner's role.
    guest_process(False)
    assert cleanup.purge() == 1
    assert owner_rows(GuestWatchlistItem) == 1 and owner_rows(GuestPreferences) == 0
    guest_process()
    assert tickers(a.get("/api/v1/watchlist")) == ["MSFT"]


def test_a_guest_keeps_at_most_a_hundred_codes_and_small_settings(guest_process, monkeypatch):
    guest_process()
    a = client(A)
    codes = [f"T{index}" for index in range(watchlist.GUEST_LIMIT + 1)]
    imported = a.post("/api/v1/watchlist/import", json={"text": " ".join(codes)})
    assert imported.json()["added"] == codes[:-1] and imported.json()["over_limit"] == codes[-1:]
    full = a.post("/api/v1/watchlist", json={"ticker": "AAPL"})
    assert full.status_code == 422 and code(full) == "watchlist.full"
    assert full.json()["detail"]["params"] == {"limit": watchlist.GUEST_LIMIT}

    monkeypatch.setattr(guest_preferences, "MAX_BYTES", 40)
    large = a.put("/api/v1/display", json={"market_strip": {"symbols": ["^GSPC", "^IXIC"]}})
    assert large.status_code == 409 and code(large) == "guest.preferences_too_large"
    # The table itself keeps only the two sections, and no more than its limit.
    with engine().connect() as connection:
        sandbox_id = connection.scalar(select(GuestSandbox.id))
    for values in ('{"sec_contact": {}}', '{"display": "%s"}' % ("x" * 17_000), "[]"):
        with pytest.raises(DBAPIError) as caught, as_guest(db.engine(), A, writable=True) as s:
            s.execute(text("UPDATE guest_preferences SET values = CAST(:v AS jsonb)"
                           " WHERE sandbox_id = :id"), {"v": values, "id": sandbox_id})
            s.execute(text("INSERT INTO guest_preferences VALUES (:id, CAST(:v AS jsonb), 1)"
                           " ON CONFLICT DO NOTHING"), {"v": values, "id": sandbox_id})
        assert isinstance(caught.value.orig, errors.CheckViolation)


def removing_the_sandbox(monkeypatch):
    """Have the cleanup remove the guest's sandbox right after their save found it."""
    found = guest.open_sandbox

    def then_removed(s):
        sandbox = found(s)
        with engine().begin() as connection:
            connection.execute(text("DELETE FROM guest_sandbox WHERE id = :id"), {"id": sandbox.id})
        return sandbox
    monkeypatch.setattr(guest, "open_sandbox", then_removed)


@pytest.mark.parametrize("method, path, body", [
    ("POST", "/api/v1/watchlist", {"ticker": "MSFT"}),
    ("PUT", "/api/v1/display", {"colors": {"preset": "asia"}}),
])
def test_a_save_into_a_sandbox_just_removed_says_it_expired(guest_process, monkeypatch, caplog,
                                                            method, path, body):
    guest_process()
    a = client(A)
    a.post("/api/v1/watchlist", json={"ticker": "AAPL"})
    removing_the_sandbox(monkeypatch)
    # The removal was over before the write: row-level security refuses it (42501).
    answer = a.request(method, path, json=body)
    assert answer.status_code == 409 and code(answer) == "guest.sandbox_expired"
    assert "guest save found its sandbox gone (42501)" in caplog.text
    monkeypatch.undo()
    guest_process()
    assert tickers(client(A).post("/api/v1/watchlist", json={"ticker": "MSFT"})) == ["MSFT"]


def test_a_removal_during_the_save_fails_its_key_and_says_it_expired(guest_process):
    guest_process()
    a = client(A)
    a.post("/api/v1/watchlist", json={"ticker": "AAPL"})
    answers = []
    with engine().connect() as cleaning:
        # The cleanup removes the sandbox and has not committed: the save still sees it, writes,
        # and its key check waits for the removal.
        cleaning.execute(text("DELETE FROM guest_sandbox"))
        saving = threading.Thread(target=lambda: answers.append(
            a.post("/api/v1/watchlist", json={"ticker": "MSFT"})))
        saving.start()
        deadline = time.monotonic() + 10
        while not cleaning.scalar(text(
                "SELECT count(*) FROM pg_stat_activity WHERE usename = :role"
                " AND wait_event_type = 'Lock'"), {"role": dbroles.ROLE}):
            assert time.monotonic() < deadline, "the save never waited for the removal"
            time.sleep(0.05)
        cleaning.commit()
    saving.join(10)
    assert answers[0].status_code == 409 and code(answers[0]) == "guest.sandbox_expired"


def test_other_failures_are_not_called_an_expiry(guest_process):
    guest_process()

    class Failed:
        class orig:
            sqlstate = "23503"

            class diag:
                constraint_name, table_name = "fk_job_batch", "job"
    assert not guest.sandbox_gone(Failed)
    Failed.orig.diag.constraint_name = "fk_guest_watchlist_item_sandbox"
    assert not guest.sandbox_gone(Failed)
    Failed.orig.diag.table_name = "guest_watchlist_item"
    assert guest.sandbox_gone(Failed)

    with as_guest(db.engine(), A, writable=True) as s:
        there = guest.open_sandbox(s).id
    with as_guest(db.engine(), B, writable=True) as s:
        removed = guest.open_sandbox(s).id
    with engine().begin() as connection:
        connection.execute(text("DELETE FROM guest_sandbox WHERE id = :id"), {"id": removed})
    Failed.orig.sqlstate = "42501"
    for principal, found, gone in (
            (A, {"id": there}, False),  # a refused write while the sandbox is there
            (A, {"opened": there}, False),  # a refused first save, which opened the sandbox
            (B, {}, False),  # a save that found no sandbox at all
            (B, {"id": removed}, True)):  # the sandbox it found was removed meanwhile
        tokens = db.PRINCIPAL.set(principal), db.WRITABLE.set(True), guest.FOUND.set(found)
        try:
            assert guest.sandbox_gone(Failed) is gone, (principal, found)
        finally:
            db.PRINCIPAL.reset(tokens[0])
            db.WRITABLE.reset(tokens[1])
            guest.FOUND.reset(tokens[2])
    # Only a save's failure can be one.
    assert not guest.sandbox_gone(Failed)


def test_a_refused_first_save_stays_a_refusal(guest_process, caplog):
    """A save that opened its sandbox and then wrote where the role may not is refused (403,
    logged), not called an expiry: saving again would fail the same way."""
    guest_process()
    with engine().begin() as connection:
        connection.execute(text("REVOKE INSERT ON guest_watchlist_item FROM iirp_guest"))
    try:
        refused = client(A).post("/api/v1/watchlist", json={"ticker": "AAPL"})
        assert refused.status_code == 403 and code(refused) == "guest.read_only"
        assert "guest request refused by the database (42501)" in caplog.text
        assert owner_rows(GuestSandbox) == 0
        # The startup probe misses the privilege too.
        with db.engine().connect() as connection:
            assert "missing insert on guest_watchlist_item" in dbroles.sandbox_problems(connection)
    finally:
        dbroles.ensure(PASSWORD)
    with db.engine().connect() as connection:
        assert dbroles.sandbox_problems(connection) == []
    assert tickers(client(A).post("/api/v1/watchlist", json={"ticker": "AAPL"})) == ["AAPL"]


def test_settings_whose_sandbox_goes_before_their_lock_say_it_expired(guest_process, caplog):
    guest_process()
    a = client(A)
    assert a.put("/api/v1/display", json={"colors": {"preset": "asia"}}).status_code == 200

    def remove(_connection, _cursor, statement, *_):
        # The cleanup commits between the settings row's insert and its locking read.
        if statement.startswith("INSERT INTO guest_preferences"):
            with engine().begin() as connection:
                connection.execute(text("DELETE FROM guest_sandbox"))
    event.listen(db.engine(), "after_cursor_execute", remove)
    try:
        answer = a.put("/api/v1/display", json={"colors": {"preset": "us"}})
    finally:
        event.remove(db.engine(), "after_cursor_execute", remove)
    assert answer.status_code == 409 and code(answer) == "guest.sandbox_expired"
    assert owner_rows(GuestSandbox) == 0


def test_the_probe_watches_a_code_as_one_guest_and_reads_it_as_another(guest_process):
    guest_process()
    with db.engine().connect() as connection:
        assert dbroles.sandbox_problems(connection) == []
    open_to_all = "ALTER POLICY guest_watchlist_item_own ON guest_watchlist_item USING (true)"
    with engine().begin() as connection:
        policy = connection.scalar(text(
            "SELECT pg_get_expr(polqual, polrelid) FROM pg_policy"
            " WHERE polname = 'guest_watchlist_item_own'"))
        connection.execute(text(open_to_all))
    try:
        with db.engine().connect() as connection:
            problems = dbroles.sandbox_problems(connection)
        assert {"reads another guest's watchlist",
                "watches a code in another guest's sandbox"} <= set(problems)
    finally:
        with engine().begin() as connection:
            connection.execute(text(f"ALTER POLICY guest_watchlist_item_own ON"
                                    f" guest_watchlist_item USING ({policy})"))
    assert owner_rows(GuestSandbox) == 0 and owner_rows(GuestWatchlistItem) == 0


def test_the_owners_list_reads_as_before():
    """The owner's process reads and writes ``watchlist_item`` and ``user_preferences`` only,
    with the statements it used before guests had lists."""
    assert str(watchlist.OWNER.rows()) == (
        "SELECT watchlist_item.ticker, watchlist_item.added_at, watchlist_item.seen_at"
        " \nFROM watchlist_item")
    owner = client()
    owner.post("/api/v1/watchlist/import", json={"text": "AAPL MSFT"})
    owner.put("/api/v1/watchlist/threshold", json={"move_threshold": 3})
    with session() as s:
        assert watchlist.scope(s) is watchlist.OWNER
        assert watchlist.keys(s) == ["AAPL", "MSFT"] and watchlist.move_threshold(s) == 3
        assert s.scalar(select(func.count()).select_from(WatchlistItem)) == 2
    assert owner_rows(GuestSandbox) == 0 and owner_rows(GuestWatchlistItem) == 0
