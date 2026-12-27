"""Guests' sandboxes (``iirp.guest``): identities, row-level security on the real guest role,
expiry, cleanup and the guest process's startup probe.

Disposable iirp_v1_test_* database; the guest role is created on the temporary test server and
dropped afterwards. Logins and rows are synthetic.
"""

import re
from contextlib import contextmanager
from datetime import timedelta

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from iirp import access, db, dbroles, guest
from iirp.access import guest_gate, guest_read, guest_request, guest_sandbox
from iirp.api.app import app
from iirp.config import ROOT, settings
from iirp.db import PRINCIPAL, WRITABLE, begin_guest_transaction, engine
from iirp.guest import cleanup
from iirp.guest import requests as guest_requests
from iirp.messages import UserError, decode
from iirp.models import GuestSandbox, GuestUsage, uid
from psycopg import errors
from sqlalchemy import create_engine, event, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from tests.jobs.test_lifecycle import lifecycle_database  # noqa: F401
from tests.test_guest_role import PASSWORD, guest_role, guest_url  # noqa: F401

# The guest database role is server-wide: files that use it run one after another.
pytestmark = pytest.mark.xdist_group("guest_role")

KEY = "synthetic-principal-key"
A, B = guest.principal_of("guest-a@example.test", KEY), guest.principal_of("b@example.test", KEY)


@pytest.fixture(scope="module")
def guest_engine(lifecycle_database):  # noqa: F811
    dbroles.ensure(PASSWORD)
    created = create_engine(guest_url(), connect_args={"options": "-c timezone=UTC"})
    event.listen(created, "begin", begin_guest_transaction)
    yield created
    created.dispose()


@pytest.fixture(autouse=True)
def empty(lifecycle_database):  # noqa: F811
    yield
    with engine().begin() as connection:
        connection.execute(text("DELETE FROM guest_sandbox"))
        connection.execute(text("DELETE FROM guest_usage"))


@contextmanager
def as_guest(guest_engine, principal, writable=False):
    """A guest request's session: its principal and whether its route saves."""
    tokens = PRINCIPAL.set(principal), WRITABLE.set(writable)
    try:
        with Session(guest_engine) as s, s.begin():
            yield s
    finally:
        PRINCIPAL.reset(tokens[0])
        WRITABLE.reset(tokens[1])


def opened(guest_engine, principal):
    with as_guest(guest_engine, principal, writable=True) as s:
        return guest.open_sandbox(s)


def visible(guest_engine, principal):
    with as_guest(guest_engine, principal) as s:
        return s.execute(text("SELECT id FROM guest_sandbox")).scalars().all()


def refused(guest_engine, principal, statement, params=None, error=errors.InsufficientPrivilege):
    with pytest.raises(DBAPIError) as caught:
        with as_guest(guest_engine, principal, writable=True) as s:
            s.execute(text(statement), params or {})
    assert isinstance(caught.value.orig, error)


def shift(sandbox_id, by):
    """Move a sandbox back in time, as if ``by`` had passed since it opened."""
    with engine().begin() as connection:
        connection.execute(update(GuestSandbox).where(GuestSandbox.id == sandbox_id).values(
            created_at=GuestSandbox.created_at - by, expires_at=GuestSandbox.expires_at - by))


def test_a_principal_is_a_keyed_hash_of_the_login():
    assert re.fullmatch(r"[0-9a-f]{32}", A) and A != B
    assert guest.principal_of("  Guest-A@Example.TEST ", KEY) == A
    assert guest.principal_of("guest-a@example.test", "another-key") != A


def test_identities_come_from_the_vpn_header(monkeypatch):
    header = guest.HEADER
    monkeypatch.setattr(settings(), "guest_principal_key", KEY)
    assert guest.identify([]) is None
    assert guest.identify([(header, b"guest-a@example.test")]) == A
    for headers in ([(header, b" ")], [(header, b"guest-a@example.test"), (header, b"x@y.z")]):
        with pytest.raises(HTTPException) as caught:
            guest.identify(headers)
        assert caught.value.status_code == 403 and "guest.identity_required" in caught.value.detail
    # Without the key every guest is anonymous.
    monkeypatch.setattr(settings(), "guest_principal_key", "")
    assert guest.identify([(header, b"guest-a@example.test")]) is None


@pytest.fixture
def marked():
    """An application with a read, a save and a request route, behind the guest gate."""
    probe = FastAPI(dependencies=[Depends(guest_gate)])

    def state():
        return {"principal": guest.current(), "writable": db.WRITABLE.get()}

    # A mark is an attribute of the handler: each route has its own.
    probe.get("/read")(guest_read(lambda: state()))
    probe.put("/save")(guest_sandbox(lambda: state()))
    probe.post("/ask")(guest_request("quotes")(lambda: state()))
    return TestClient(probe, headers={"X-IIRP-Client": "web"})


def test_saving_routes_need_an_identity_and_may_write(marked, guest_engine, monkeypatch):
    signed = {"Tailscale-User-Login": "guest-a@example.test"}
    monkeypatch.setattr(settings(), "guest_principal_key", KEY)
    # The owner's process: the gate changes nothing.
    assert marked.put("/save").json() == {"principal": None, "writable": False}
    monkeypatch.setattr(settings(), "guest", True)
    # In a guest process a request route saves the request instead (``iirp.guest.requests``).
    monkeypatch.setattr(guest_requests, "submit", lambda kind, payload: {
        "principal": guest.current(), "writable": db.WRITABLE.get()})
    for method, path in (("PUT", "/save"), ("POST", "/ask")):
        response = marked.request(method, path)
        assert response.status_code == 403
        # The application's own handler decodes the message (iirp.api.app.message_error).
        assert decode(response.json()["detail"])["code"] == "guest.identity_required"
        assert marked.request(method, path, headers=signed).json() == {
            "principal": A, "writable": True}
    assert marked.get("/read").json() == {"principal": None, "writable": False}
    assert marked.get("/read", headers=signed).json() == {"principal": A, "writable": False}
    # A save mark does not open a read.
    assert marked.get("/save").status_code == 405


def test_access_names_the_guest_and_their_sandbox(guest_engine, monkeypatch):
    client = TestClient(app)
    signed = {"Tailscale-User-Login": "guest-a@example.test"}
    assert client.get("/api/v1/access").json() == {
        "guest": False, "identity": False, "paused": False, "sandbox": None, "limits": None}
    monkeypatch.setattr(settings(), "guest", True)
    monkeypatch.setattr(settings(), "guest_principal_key", KEY)
    assert client.get("/api/v1/access").json() == {
        "guest": True, "identity": False, "paused": False, "sandbox": None, "limits": None}
    # A guest who may save also learns what they may ask for (iirp.guest).
    assert client.get("/api/v1/access", headers=signed).json() == {
        "guest": True, "identity": True, "paused": False, "sandbox": None,
        "limits": {"at_once": 3, "daily": 100, "new_tickers": 30, "sec": 5}}
    with engine().begin() as connection:
        expires = connection.scalar(text(
            "INSERT INTO guest_sandbox VALUES (:id, :principal, now(), now() + interval '3 hours')"
            " RETURNING expires_at"), {"id": uid(), "principal": A})
    sandbox = client.get("/api/v1/access", headers=signed).json()["sandbox"]
    assert sandbox == {"expires_at": expires.isoformat().replace("+00:00", "Z")}


def test_guests_see_only_their_own_sandbox(guest_engine):
    first = opened(guest_engine, A)
    assert opened(guest_engine, A).id == first.id
    second = opened(guest_engine, B)
    assert second.id != first.id
    assert visible(guest_engine, A) == [first.id] and visible(guest_engine, B) == [second.id]
    # Without a principal nothing is visible.
    assert visible(guest_engine, None) == []
    with engine().connect() as connection:
        assert connection.scalar(select(func.count()).select_from(GuestSandbox)) == 2


def test_guests_cannot_reach_others_or_outlive_three_hours(guest_engine):
    sandbox = opened(guest_engine, A)
    insert = ("INSERT INTO guest_sandbox VALUES (:id, :principal, now() - CAST(:age AS interval),"
              " now() - CAST(:age AS interval) + CAST(:life AS interval))")
    young = {"id": uid(), "principal": A, "age": "0 minutes", "life": "3 hours"}
    refused(guest_engine, B, insert, young)
    refused(guest_engine, A, insert, {**young, "age": "4 hours"})
    refused(guest_engine, A, insert, {**young, "life": "4 hours"})
    for statement in ("UPDATE guest_sandbox SET expires_at = expires_at + interval '1 hour'",
                      "DELETE FROM guest_sandbox",
                      "SELECT count(*) FROM guest_usage",
                      "INSERT INTO guest_usage VALUES (:principal, current_date, 'quotes', 0)",
                      "INSERT INTO watchlist_item (ticker, added_at) VALUES ('GUEST', now())",
                      "UPDATE job SET title = title"):
        refused(guest_engine, A, statement, {"principal": A})
    assert visible(guest_engine, A) == [sandbox.id]


def test_an_anonymous_read_write_transaction_reaches_no_sandbox(guest_engine):
    """A reading session's transaction may write (iirp.insider.feed); on a pooled connection
    that once named a principal the setting reads '' afterwards, which names nobody."""
    opened(guest_engine, A)
    insert = ("INSERT INTO guest_sandbox VALUES (:id, :principal, now(),"
              " now() + interval '3 hours')")
    for setting in ("", "not-a-principal"):
        for principal in (A, setting):
            with pytest.raises(DBAPIError) as caught:
                with as_guest(guest_engine, None) as s:
                    s.execute(text("SET TRANSACTION READ WRITE"))
                    s.execute(text("SELECT set_config('iirp.principal', :p, true)"),
                              {"p": setting})
                    assert s.execute(text("SELECT id FROM guest_sandbox")).all() == []
                    s.execute(text(insert), {"id": uid(), "principal": principal})
            assert isinstance(caught.value.orig, errors.InsufficientPrivilege)
    # The owner, whom row-level security does not limit, cannot store a malformed one either.
    with pytest.raises(DBAPIError) as caught, engine().begin() as connection:
        connection.execute(text(insert), {"id": uid(), "principal": "x"})
    assert isinstance(caught.value.orig, errors.CheckViolation)


def test_two_new_guests_save_at_the_same_time(guest_engine):
    """The first save of one guest holds the lock until it commits; another guest's first save
    waits for it within the lock timeout, and a guest who has a sandbox does not wait."""
    import threading

    holding, results = threading.Event(), {}

    def first():
        with as_guest(guest_engine, A, writable=True) as s:
            results[A] = guest.open_sandbox(s).id
            holding.set()
            s.execute(text("SELECT pg_sleep(0.2)"))

    worker = threading.Thread(target=first)
    worker.start()
    assert holding.wait(5)
    results[B] = opened(guest_engine, B).id
    worker.join()
    assert set(visible(guest_engine, A)) == {results[A]} and visible(guest_engine, B) == [
        results[B]]
    # With the lock held, a guest who has a sandbox saves at once.
    with engine().begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": guest.OPEN_LOCK})
        assert opened(guest_engine, A).id == results[A]


def test_a_guest_process_needs_its_identity_key(monkeypatch):
    for key in ("", "k" * (guest.KEY_LENGTH - 1)):
        monkeypatch.setattr(settings(), "guest_principal_key", key)
        with pytest.raises(UserError) as caught:
            guest.refuse_missing_key()
        assert caught.value.code == "guest.principal_key_missing"
        assert not key or key not in str(caught.value)
    monkeypatch.setattr(settings(), "guest_principal_key", "k" * guest.KEY_LENGTH)
    guest.refuse_missing_key()


def test_a_dropped_connection_fails_like_any_statement(guest_engine):
    """The begin hook's statements go through SQLAlchemy: a lost connection is wrapped and
    invalidated (answered 503 by the application), and the next session reconnects."""
    single = create_engine(guest_url(), pool_size=1, max_overflow=0)
    event.listen(single, "begin", begin_guest_transaction)
    try:
        with single.connect() as connection:
            pid = connection.scalar(text("SELECT pg_backend_pid()"))
        with engine().begin() as connection:
            connection.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
        with pytest.raises(DBAPIError) as caught:
            with as_guest(single, A) as s:
                s.execute(text("SELECT 1"))
        assert caught.value.connection_invalidated
        assert visible(single, A) == []
    finally:
        single.dispose()


def test_reads_cannot_open_a_sandbox(guest_engine):
    with pytest.raises(DBAPIError) as caught:
        with as_guest(guest_engine, A) as s:
            guest.open_sandbox(s)
    assert isinstance(caught.value.orig, errors.ReadOnlySqlTransaction)
    with as_guest(guest_engine, None, writable=True) as s, pytest.raises(HTTPException):
        guest.open_sandbox(s)
    # Reading sessions still turn their transaction read-write first (iirp.insider.feed).
    with as_guest(guest_engine, A) as s:
        s.execute(text("SET TRANSACTION READ WRITE"))
        assert s.scalar(text("SELECT current_setting('iirp.principal')")) == A
        s.execute(text("INSERT INTO feed_session (id, revision_ids, filters, expires_at)"
                       " VALUES ('guest-sandbox-session', '[]', '{}', now())"))


def test_an_expired_sandbox_is_gone_before_the_cleanup(guest_engine):
    first = opened(guest_engine, A)
    shift(first.id, timedelta(hours=2, minutes=59))
    assert visible(guest_engine, A) == [first.id]
    shift(first.id, timedelta(minutes=2))
    assert visible(guest_engine, A) == []
    with as_guest(guest_engine, A) as s:
        assert guest.sandbox(s) is None
    second = opened(guest_engine, A)
    assert second.id != first.id
    assert cleanup.purge() == 1
    with engine().connect() as connection:
        assert connection.scalars(select(GuestSandbox.id)).all() == [second.id]
    assert visible(guest_engine, A) == [second.id]


def test_the_cleanup_removes_expired_sandboxes_and_old_counts(guest_engine):
    sandboxes = [opened(guest_engine, guest.principal_of(f"g{n}@example.test", KEY)).id
                 for n in range(3)]
    for sandbox_id in sandboxes[:2]:
        shift(sandbox_id, timedelta(hours=3, seconds=1))
    today = cleanup.datetime.now(cleanup.ET).date()
    with engine().begin() as connection:
        for day in (today, today - timedelta(days=2), today - timedelta(days=3)):
            connection.execute(text("INSERT INTO guest_usage VALUES (:p, :day, 'quotes', 1)"),
                               {"p": A, "day": day})
    assert cleanup.purge(limit=1) == 1
    assert cleanup.purge() == 1
    with engine().connect() as connection:
        assert connection.scalars(select(GuestSandbox.id)).all() == sandboxes[2:]
        assert sorted(connection.scalars(select(GuestUsage.day))) == [
            today - timedelta(days=2), today]
    assert cleanup.purge(everything=True) == 1


def test_the_cleanup_runs_every_five_minutes(monkeypatch):
    runs, clock = [], [1000.0]
    monkeypatch.setattr(cleanup, "_last_run", None)
    monkeypatch.setattr(cleanup.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(cleanup, "purge", lambda limit: runs.append(limit) or 0)
    cleanup.tick()
    clock[0] += cleanup.INTERVAL - 1
    cleanup.tick()
    clock[0] += 1
    cleanup.tick()
    assert runs == [cleanup.BATCH, cleanup.BATCH]


def test_the_command_purges(guest_engine, capsys):
    shift(opened(guest_engine, A).id, timedelta(hours=4))
    opened(guest_engine, B)
    from iirp.guest.__main__ import main

    main(["purge"])
    assert capsys.readouterr().out == "guest sandboxes removed: 1\n"
    main(["purge", "--all"])
    assert capsys.readouterr().out == "guest sandboxes removed: 1\n"


def test_a_late_cleanup_warns_the_owner(guest_engine):
    sandbox = opened(guest_engine, A)
    with engine().connect() as connection:
        current = connection.scalar(text("SELECT now()"))
    with Session(engine()) as s:
        assert cleanup.health_groups(s, current) == []
    shift(sandbox.id, timedelta(hours=3, minutes=29))
    with Session(engine()) as s:
        assert cleanup.health_groups(s, current) == []
    shift(sandbox.id, timedelta(minutes=2))
    with Session(engine()) as s:
        (group,) = cleanup.health_groups(s, current)
    assert group["key"] == "guest_cleanup_behind" and group["severity"] == "warning"
    assert group["action"] == {"kind": "command", "value": "./iirp guest-purge"}
    assert current - group["since"] > cleanup.BEHIND


def test_new_guests_wait_while_the_sandboxes_are_full(guest_engine, monkeypatch):
    monkeypatch.setattr(guest, "MAX_SANDBOXES", 2)
    opened(guest_engine, A)
    opened(guest_engine, B)
    with pytest.raises(HTTPException) as caught:
        opened(guest_engine, guest.principal_of("c@example.test", KEY))
    assert caught.value.status_code == 409 and "guest.full" in caught.value.detail
    # Guests who have one keep it; an expired one frees its place.
    opened(guest_engine, A)
    with engine().begin() as connection:
        connection.execute(update(GuestSandbox).where(GuestSandbox.principal == B).values(
            created_at=GuestSandbox.created_at - timedelta(hours=3),
            expires_at=GuestSandbox.expires_at - timedelta(hours=3)))
    opened(guest_engine, guest.principal_of("c@example.test", KEY))


def test_the_probe_passes_the_guest_role_and_not_the_owners(guest_engine):
    with guest_engine.connect() as connection:
        assert dbroles.sandbox_problems(connection) == []
    with engine().connect() as connection:
        problems = dbroles.sandbox_problems(connection)
    assert {"insert on job", "reads another guest's sandbox", "writes watchlist_item",
            "reads another guest's watchlist", "watches a code in another guest's sandbox",
            "opens a sandbox that started hours ago", "opens a sandbox for more than three hours",
            "insert on guest.preferences"} <= set(problems)
    # The probe leaves nothing behind.
    with engine().connect() as connection:
        assert connection.scalar(select(func.count()).select_from(GuestSandbox)) == 0


@pytest.mark.parametrize("drift, problem", [
    ("GRANT INSERT ON security TO iirp_guest", "insert on security"),
    ("ALTER TABLE guest_sandbox DISABLE ROW LEVEL SECURITY", "reads another guest's sandbox"),
    ("ALTER POLICY guest_sandbox_open ON guest_sandbox WITH CHECK"
     " (principal = current_setting('iirp.principal', true))",
     "opens a sandbox that started hours ago"),
    ("ALTER POLICY guest_sandbox_open ON guest_sandbox WITH CHECK"
     " (principal = current_setting('iirp.principal', true)"
     " AND created_at BETWEEN now() - interval '1 minute' AND now() + interval '1 minute')",
     "opens a sandbox for more than three hours"),
    # The view is the owner's: writing through it would write the owner's settings.
    ("GRANT INSERT, UPDATE ON guest.preferences TO iirp_guest", "update on guest.preferences"),
])
def test_a_guest_process_refuses_to_start_on_drift(guest_engine, drift, problem):
    def refuse():
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(dbroles, "engine", lambda: guest_engine)
            dbroles.refuse_writable_role()

    with engine().begin() as connection:
        policy = connection.scalar(text(
            "SELECT pg_get_expr(polwithcheck, polrelid) FROM pg_policy"
            " WHERE polname = 'guest_sandbox_open'"))
    refuse()
    try:
        with engine().begin() as connection:
            connection.execute(text(drift))
        with guest_engine.connect() as connection:
            assert problem in dbroles.sandbox_problems(connection)
        with pytest.raises(RuntimeError):
            refuse()
    finally:
        with engine().begin() as connection:
            connection.execute(text("ALTER TABLE guest_sandbox ENABLE ROW LEVEL SECURITY"))
            connection.execute(text(
                f"ALTER POLICY guest_sandbox_open ON guest_sandbox WITH CHECK ({policy})"))
        dbroles.ensure(PASSWORD)
    refuse()


def test_the_role_holds_what_sandboxes_need(guest_engine, monkeypatch):
    with guest_engine.connect() as connection:
        held = dict(connection.execute(text(
            "SELECT t, has_table_privilege(current_user, t, 'INSERT') FROM"
            " unnest(ARRAY['guest_sandbox', 'guest_usage', 'feed_session', 'job']) AS t")).all())
    assert held == {"guest_sandbox": True, "guest_usage": False, "feed_session": True,
                    "job": False}
    assert dbroles.writable_tables()["guest_sandbox"] == ("INSERT",)
    from iirp import extensions

    monkeypatch.setattr(extensions, "guest_sandbox_tables", lambda: ("feature_saved",))
    assert dbroles.writable_tables()["feature_saved"] == ("INSERT", "UPDATE", "DELETE")


# Only these read or write guests' tables; the owner's and the worker's code does not, so a
# guest's data cannot reach their watchlist, long-term store, read-ahead or notices.
# ``iirp.watchlist`` reads a guest's list in a guest process, and for the worker carrying out
# that guest's request (read only); ``iirp.events.service`` a guest's event lists the same way.
GUEST_TABLE_READERS = ("iirp/guest/", "iirp/models/", "iirp/dbroles.py", "iirp/watchlist.py",
                       "iirp/events/service.py")
GUEST_TABLES = re.compile(r"\bGuest(Sandbox|Usage|WatchlistItem|Preferences|Request|Ref|EventSet)\b"
                          r"|\b(FROM|INTO|UPDATE|JOIN)\s+guest_\w+")


def test_only_guest_modules_touch_guest_tables():
    found = [path.relative_to(ROOT / "backend").as_posix()
             for path in sorted((ROOT / "backend/iirp").rglob("*.py"))
             if GUEST_TABLES.search(path.read_text())]
    # An optional feature's migrations create its sandbox tables' policies.
    assert [path for path in found if not path.startswith(GUEST_TABLE_READERS)
            and "/migrations/" not in path] == []
    assert "iirp/guest/__init__.py" in found


def test_guest_marks_belong_to_writes():
    assert access.guest_allowed(guest_sandbox(lambda: None), "PUT")
    assert not access.guest_allowed(guest_sandbox(lambda: None), "GET")
    with pytest.raises(ValueError):
        guest_request(" ")
