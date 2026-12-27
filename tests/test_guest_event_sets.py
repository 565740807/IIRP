"""Guests' own event lists (``guest_event_set``) and which analyses a guest reads (row-level
security on ``analysis_request``, ``analysis_result`` and ``research_track``), through the
application on the real guest role.

Disposable iirp_v1_test_* database; the guest role is created on the temporary test server and
dropped afterwards. Logins, codes and events are synthetic; no job runs.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from iirp import db, dbroles
from iirp.db import engine, session
from iirp.events import prompts
from iirp.events import service as event_service
from iirp.models import (
    AnalysisRequest,
    AnalysisResult,
    Batch,
    GuestEventSet,
    GuestRef,
    GuestSandbox,
    ResearchTrack,
    Security,
)
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import DBAPIError

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database, seed_security
from tests.test_guest_role import PASSWORD, guest_role, guest_url
from tests.test_guest_sandbox import A, B, as_guest
from tests.test_guest_watchlist import client, code, guest_process, owner_rows

# The guest database role is server-wide: files that use it run one after another.
pytestmark = pytest.mark.xdist_group("guest_role")

__all__ = ["clean_lifecycle", "guest_process", "guest_role", "lifecycle_database"]
SETS = "/api/v1/events/sets"


def custom(*names, ticker="AAPL"):
    return json.dumps({"events": [
        {"ticker": ticker, "date": f"2024-06-{10 + index:02d}", "session": "during", "name": name}
        for index, name in enumerate(names)]})


def created(response):
    assert response.status_code == 201, response.text
    return response.json()["set"]["id"]


def ids(response):
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


def test_guests_keep_their_own_event_lists(guest_process):
    seed_security("AAPL")
    owner = client()
    mine = created(owner.post(SETS, json={"kind": "custom", "text": custom("Owner event")}))
    guest_process()
    a, b, anonymous = client(A), client(B), client()
    assert ids(anonymous.get(SETS)) == []
    refused = anonymous.post(SETS, json={"kind": "custom", "text": custom("Nobody")})
    assert refused.status_code == 403 and code(refused) == "guest.identity_required"
    body = {"kind": "custom", "text": custom("A event"), "request_id": "a-1", "analyze": True}
    first = a.post(SETS, json=body)
    own = created(first)
    # A guest's analysis is a request of its own, not part of saving the list.
    assert first.json().get("analysis") is None
    # The same request again is the same list.
    assert created(a.post(SETS, json=body)) == own
    assert ids(a.get(SETS)) == [own]
    assert ids(a.get(SETS, params={"kind": "earnings"})) == []
    assert ids(b.get(SETS)) == []
    assert a.get(f"{SETS}/{mine}").status_code == 404
    assert b.get(f"{SETS}/{own}").status_code == 404
    changed = a.put(f"{SETS}/{own}", json={"title": "Renamed", "text": custom("A1", "A2")})
    assert changed.status_code == 200, changed.text
    assert (changed.json()["title"], changed.json()["event_count"]) == ("Renamed", 2)
    assert b.put(f"{SETS}/{own}", json={"title": "Taken"}).status_code == 404
    assert b.delete(f"{SETS}/{own}").status_code == 404
    assert a.delete(f"{SETS}/{mine}").status_code == 404
    assert a.delete(f"{SETS}/{own}").status_code == 200
    assert ids(a.get(SETS)) == []
    guest_process(False)
    assert ids(owner.get(SETS)) == [mine]
    assert owner.get(f"{SETS}/{mine}").json()["title"] != "Renamed"
    assert owner_rows(GuestEventSet) == 0


def test_a_guests_lists_are_bounded(guest_process, monkeypatch):
    seed_security("AAPL")
    monkeypatch.setattr(event_service, "GUEST_SETS", 2)
    monkeypatch.setattr(event_service, "GUEST_EVENTS", 3)
    guest_process()
    a = client(A)
    first = created(a.post(SETS, json={"kind": "custom", "text": custom("One")}))
    created(a.post(SETS, json={"kind": "custom", "text": custom("Two")}))
    full = a.post(SETS, json={"kind": "custom", "text": custom("Three")})
    assert full.status_code == 422 and code(full) == "events.guest_sets_full"
    assert full.json()["detail"]["params"]["limit"] == 2
    long = a.put(f"{SETS}/{first}", json={"text": custom("1", "2", "3", "4")})
    assert long.status_code == 422 and code(long) == "events.guest_set_too_long"
    # The owner's lists have no such bounds.
    guest_process(False)
    owner = client()
    for name in ("One", "Two", "Three"):
        created(owner.post(SETS, json={"kind": "custom", "text": custom(name, "1", "2", "3")}))


def test_the_guest_role_does_not_read_the_owners_lists(guest_process):
    seed_security("AAPL")
    created(client().post(SETS, json={"kind": "custom", "text": custom("Owner event")}))
    guest_process()
    created(client(A).post(SETS, json={"kind": "custom", "text": custom("A event")}))
    with as_guest(db.engine(), A) as s:
        assert s.scalar(select(func.count()).select_from(GuestEventSet)) == 1
    with pytest.raises(DBAPIError) as caught, as_guest(db.engine(), A) as s:
        s.execute(text("SELECT count(*) FROM event_set"))
    assert caught.value.orig.sqlstate == "42501"


def test_a_guests_saves_at_once_count_one_after_another(guest_process, monkeypatch):
    seed_security("AAPL")
    monkeypatch.setattr(event_service, "GUEST_SETS", 2)
    guest_process()
    a = client(A)
    created(a.post(SETS, json={"kind": "custom", "text": custom("One")}))
    entered, second = [], Event()
    check = event_service._guest_bounds

    def slow(*args, **kwargs):
        check(*args, **kwargs)
        entered.append(1)
        if len(entered) == 1:
            # Hold the first save open; without a lock the other one counts the same lists.
            second.wait(2)
        else:
            second.set()

    monkeypatch.setattr(event_service, "_guest_bounds", slow)

    def save(name):
        return a.post(SETS, json={"kind": "custom", "text": custom(name)}).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(save, ["Two", "Three"])) == [201, 422]
    with as_guest(db.engine(), A) as s:
        assert s.scalar(select(func.count()).select_from(GuestEventSet)) == 2


def test_a_guest_reads_the_built_in_prompts_and_checks_input(guest_process):
    seed_security("AAPL")
    owner = client()
    saved = owner.put("/api/v1/events/prompts/custom", params={"language": "en"},
                      json={"text": "The owner's own prompt"})
    assert saved.status_code == 200 and not saved.json()["is_default"]
    guest_process()
    for reader in (client(A), client()):
        prompt = reader.get("/api/v1/events/prompts/custom", params={"language": "en"})
        assert prompt.status_code == 200, prompt.text
        assert prompt.json()["is_default"]
        assert prompt.json()["text"] == prompts.DEFAULTS[("custom", "en")]
        checked = reader.post("/api/v1/events/validate",
                              json={"kind": "custom", "text": custom("Keynote")})
        assert checked.status_code == 200 and checked.json()["valid"], checked.text
        reviewed = reader.post("/api/v1/tickers/check", json={"text": "AAPL, NOPE1"})
        assert reviewed.status_code == 200, reviewed.text
        assert reviewed.json()["canonical"]["AAPL"] == "AAPL"
    # Nothing was opened by reading.
    guest_process(False)
    assert owner_rows(GuestSandbox) == 0


def analysis(s, name, trigger, sandbox=None, kind="monthly"):
    batch = Batch(request_id=name, scope_key=name, kind="market_history", title=name,
                  params={"tickers": ["AAPL"]}, trigger=trigger, status="SUCCEEDED")
    s.add(batch)
    s.flush()
    request = AnalysisRequest(batch_id=batch.id, params={"kind": kind, "tickers": ["AAPL"]})
    s.add(request)
    s.flush()
    security = s.scalar(select(Security.id).where(Security.symbol == "AAPL"))
    s.add(AnalysisResult(analysis_id=request.id, security_id=security, input_key=name,
                         inputs={}, data={"kind": kind}))
    s.add(ResearchTrack(origin_id=request.id, latest_id=request.id))
    if sandbox is not None:
        s.add(GuestRef(sandbox_id=sandbox, kind="batch", ref_id=batch.id))
    return request.id


def test_guests_read_only_the_analyses_their_requests_made(guest_process):
    seed_security("AAPL")
    guest_process()
    assert client(A).post("/api/v1/watchlist", json={"ticker": "AAPL"}).status_code == 200
    guest_process(False)
    with session() as s, s.begin():
        sandbox = s.scalar(select(GuestSandbox.id))
        owners = analysis(s, "owners", "manual")
        automatic = analysis(s, "automatic", "automatic")
        guests = analysis(s, "guests", "guest", sandbox)
    owner = client()
    recent = [item["id"] for item in owner.get("/api/v1/analyses").json()["items"]]
    # The owner's list leaves guests' analyses out.
    assert sorted(recent) == sorted([owners, automatic])
    guest_process()
    assert [item["id"] for item in client(A).get("/api/v1/analyses").json()["items"]] == [guests]
    assert client(B).get("/api/v1/analyses").json()["items"] == []
    assert client().get("/api/v1/analyses").json()["items"] == []
    assert client(A).get(f"/api/v1/analyses/{owners}").status_code == 404
    seen = {}
    for principal in (A, B, None):
        with as_guest(db.engine(), principal) as s:
            seen[principal] = {table: set(s.scalars(text(statement)))
                               for table, statement in (
                ("analysis_request", "SELECT id FROM analysis_request"),
                ("analysis_result", "SELECT analysis_id FROM analysis_result"),
                ("research_track", "SELECT origin_id FROM research_track"))}
    # An automatic batch's analysis shows as the batch does; the owner's never.
    assert seen[A] == dict.fromkeys(seen[A], {guests, automatic})
    assert seen[B] == seen[None] == dict.fromkeys(seen[B], {automatic})


def test_the_probe_checks_the_analyses(guest_role):
    seed_security("AAPL")
    dbroles.ensure(PASSWORD)
    with session() as s, s.begin():
        analysis(s, "owners", "manual")
    guest_engine = create_engine(guest_url())
    try:
        with guest_engine.connect() as connection:
            assert dbroles.sandbox_problems(connection) == []
        with engine().begin() as connection:
            connection.execute(text("ALTER TABLE analysis_result DISABLE ROW LEVEL SECURITY"))
        try:
            with guest_engine.connect() as connection:
                assert {"no row-level security on analysis_result",
                        "reads the owner's analyses"} <= set(dbroles.sandbox_problems(connection))
        finally:
            with engine().begin() as connection:
                connection.execute(text("ALTER TABLE analysis_result ENABLE ROW LEVEL SECURITY"))
        with engine().begin() as connection:
            connection.execute(text(
                "CREATE POLICY wide ON analysis_request FOR SELECT USING (true)"))
        try:
            with guest_engine.connect() as connection:
                assert {"analysis_request policy shows more than guests' own rows",
                        "reads the owner's analyses"} <= set(dbroles.sandbox_problems(connection))
        finally:
            with engine().begin() as connection:
                connection.execute(text("DROP POLICY wide ON analysis_request"))
        with guest_engine.connect() as connection:
            assert dbroles.sandbox_problems(connection) == []
            # The owner's edited prompts, export manifests and event lists are not read at all.
            for table in ("prompt_template", "export_manifest", "event_set"):
                assert not connection.scalar(text(
                    "SELECT has_table_privilege(current_user, :t, 'SELECT')"), {"t": table})
    finally:
        guest_engine.dispose()
    with engine().connect() as connection:
        assert connection.scalar(select(func.count()).select_from(GuestSandbox)) == 0
