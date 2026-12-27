"""What the owner sees of the guest entry and may do about it (``iirp.guest.owner``): counts
without content, the pause of guests' saving and clearing it all.

Disposable iirp_v1_test_* database; the guest role is created on the temporary test server and
dropped afterwards. Logins and codes are synthetic; no job runs.
"""

from datetime import datetime

import pytest
from iirp.config import settings
from iirp.db import engine, session
from iirp.guest import cleanup, requests
from iirp.guest.owner import saving_paused
from iirp.models import Batch, GuestRequest, GuestSandbox, GuestUsage, Preferences
from sqlalchemy import func, select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database
from tests.test_guest_requests import ask, carried_out
from tests.test_guest_role import guest_role
from tests.test_guest_sandbox import A, B
from tests.test_guest_watchlist import client, code, guest_process, tickers

# The guest database role is server-wide: files that use it run one after another.
pytestmark = pytest.mark.xdist_group("guest_role")

__all__ = ["clean_lifecycle", "guest_process", "guest_role", "lifecycle_database"]
OVERVIEW, PAUSE, CLEAR = (f"/api/v1/guest/{name}" for name in ("overview", "pause", "clear"))


@pytest.fixture(autouse=True)
def no_usage(lifecycle_database):  # noqa: F811
    yield
    with session() as s, s.begin():
        s.query(GuestUsage).delete()


def test_the_owner_sees_counts_and_no_content(guest_process, monkeypatch):
    owner = client()
    assert owner.get(OVERVIEW).json() == {
        "enabled": False, "paused": False, "limits": {"guests": 20, "daily": 100, "jobs": 10},
        "asked_today": 0, "requests_today": 0, "jobs": 0, "guests": []}
    guest_process()
    client(A).post("/api/v1/watchlist", json={"ticker": "SECRET"})
    ask(client(A), "HIDDEN")
    client(B).post("/api/v1/watchlist", json={"ticker": "SECRET"})
    carried_out(guest_process)
    ask(client(A), "HIDDEN2")
    guest_process(False)
    with session() as s, s.begin():
        # A guest whose data is gone still counts among today's.
        s.add(GuestUsage(principal="c" * 32, day=datetime.now(cleanup.ET).date(),
                         kind=requests.ALL, count=4))
    monkeypatch.setattr(settings(), "guest_db_password", "synthetic")
    answer = owner.get(OVERVIEW)
    seen = answer.json()
    assert seen["enabled"] and seen["asked_today"] == 2 and seen["requests_today"] == 5
    first, second = seen["guests"]
    assert (first["label"], first["requests_today"], first["open_requests"]) == (A[:6], 1, 1)
    assert (second["label"], second["requests_today"], second["open_requests"]) == (B[:6], 0, 0)
    assert set(first) == {"label", "started_at", "expires_at", "requests_today", "open_requests"}
    # Neither what a guest saved or asked for, nor the whole of their identity's hash.
    for hidden in ("SECRET", "HIDDEN", A, B, "guest-a@"):
        assert hidden not in answer.text


def test_guests_reach_none_of_it(guest_process):
    guest_process()
    for guest in (client(A), client()):
        assert code(guest.get(OVERVIEW)) == "guest.owner_only"
        assert code(guest.put(PAUSE, json={"paused": False})) == "guest.read_only"
        assert code(guest.post(CLEAR)) == "guest.read_only"


def test_the_owner_pauses_guests_saving(guest_process):
    owner = client()
    owner.put("/api/v1/display", json={"colors": {"preset": "asia", "up": None, "down": None}})
    guest_process()
    a = client(A)
    assert tickers(a.post("/api/v1/watchlist", json={"ticker": "AAPL"})) == ["AAPL"]
    asked = ask(a)
    guest_process(False)
    assert owner.put(PAUSE, json={"paused": True}).json()["paused"] is True
    with session() as s:
        saved = s.get(Preferences, 1)
        version = saved.version
        assert saved.values["display"]["colors"]["preset"] == "asia"
    assert owner.put(PAUSE, json={"paused": True}).json()["paused"] is True
    with session() as s:
        assert s.get(Preferences, 1).version == version
    # The worker starts nothing the guests asked for before.
    assert requests.run() == 0
    with session() as s:
        assert s.scalar(select(func.count()).select_from(Batch)) == 0

    guest_process()
    assert a.get(f"/api/v1/guest/requests/{asked['id']}").json()["message"]["code"] == "guest.paused"
    assert a.get("/api/v1/access").json()["paused"] is True
    for response in (a.post("/api/v1/watchlist", json={"ticker": "MSFT"}),
                     a.delete("/api/v1/watchlist/AAPL"),
                     a.post("/api/v1/prices/refresh", json={"symbol": "NVDA"})):
        assert response.status_code == 403 and code(response) == "guest.paused"
    # A new guest opens no sandbox either, not even by a page's due quotes; reading goes on.
    assert code(client(B).post("/api/v1/watchlist", json={"ticker": "MSFT"})) == "guest.paused"
    token = requests.WRITABLE.set(False)
    from iirp.db import PRINCIPAL
    principal = PRINCIPAL.set(A)
    try:
        requests.ask_later({"AAPL"})
    finally:
        PRINCIPAL.reset(principal)
        requests.WRITABLE.reset(token)
    assert tickers(a.get("/api/v1/watchlist")) == ["AAPL"]
    guest_process(False)
    with session() as s:
        assert s.scalar(select(func.count()).select_from(GuestSandbox)) == 1
        assert s.scalars(select(GuestRequest.kind)).all() == ["refresh"]

    # The owner's own saving never stops, and lifting the pause opens the guests' again.
    assert tickers(owner.post("/api/v1/watchlist", json={"ticker": "OWNR"})) == ["OWNR"]
    assert owner.put(PAUSE, json={"paused": False}).json()["paused"] is False
    assert not saving_paused()
    guest_process()
    assert tickers(a.post("/api/v1/watchlist", json={"ticker": "MSFT"})) == ["AAPL", "MSFT"]


def test_the_owner_clears_every_guests_data(guest_process):
    owner = client()
    owner.post("/api/v1/watchlist", json={"ticker": "OWNR"})
    guest_process()
    a, b = client(A), client(B)
    a.post("/api/v1/watchlist", json={"ticker": "AAPL"})
    ask(b)
    carried_out(guest_process)
    guest_process(False)
    assert owner.post(CLEAR).json()["guests"] == []
    with session() as s:
        # B's batch was open: it is cancelled, and the expired sandbox goes in the next round.
        assert s.scalars(select(GuestSandbox.principal)).all() == [B]
        assert s.scalars(select(Batch.status)).all() == ["CANCELLED"]
    guest_process()
    assert tickers(a.get("/api/v1/watchlist")) == []
    assert b.get("/api/v1/access").json()["sandbox"] is None
    guest_process(False)
    assert cleanup.purge() == 1
    assert tickers(owner.get("/api/v1/watchlist")) == ["OWNR"]
    with engine().connect() as connection:
        assert connection.scalar(select(func.count()).select_from(GuestSandbox)) == 0
