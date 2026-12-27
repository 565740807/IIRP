"""Every route a guest may call, called once by a guest process on the guest database role.

The browser fixtures' synthetic data (``scripts/e2e_data.seed``) fill a disposable
iirp_v1_test_* database; ``iirp.dbroles.ensure`` sets up the role, and the process then runs
with ``IIRP_GUEST`` on, connected as ``iirp_guest``. A read that still writes or queues a job
fails on that role (SQLSTATE 42501 or 25006, answered 403 ``guest.read_only``), so no route may
answer that, nor any 5xx. Routes of optional features that have not marked theirs for guests
stay refused before their handlers and are not called here.
"""

import json
import logging
import os
import re
import runpy
from contextlib import contextmanager
from datetime import date, timedelta

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from iirp import dbroles, extensions
from iirp.access import GUEST_POST_READ, GUEST_READ, GUEST_REQUEST, GUEST_SANDBOX, mark_of
from iirp.config import ROOT, settings
from iirp.db import engine, session
from iirp.insider.transactions import map_transaction_security
from iirp.models import (
    EventSet,
    Owner,
    Security,
    SecurityIdentifier,
    SourceObject,
    TransactionEvent,
)
from sqlalchemy import create_engine, delete, select, update
from sqlalchemy.engine import make_url

from tests.jobs.test_lifecycle import lifecycle_database
from tests.test_guest_role import drop_guest_role

# The guest database role is server-wide: files that use it run one after another.
pytestmark = pytest.mark.xdist_group("guest_role")

__all__ = ["lifecycle_database"]
PASSWORD = "synthetic-guest-smoke"
COMPANY = "0000000123"
# Stocks outside the index lists that the owner starts watching between the rounds, besides
# ``PROBE``, and their companies: each has trades shown after its split (``e2e_data.SPLITS``).
TAKEN = {"SPLT": "0000000191", "RVRS": "0000000192"}
# A code only the owner's watchlist holds, in no index. Installed features write it into the
# data they derive from the watchlist (``guest_sentinel(s, code, ids)`` in their e2e fixtures,
# returning probes the owner's answers show ``marker`` in; a guest's answers ``status``, 200 by
# default, without it); no guest answer may tell it.
SENTINEL = "ZZWATCH"
# A guest read that writes, answered 403 (SQLSTATE 42501 or 25006) or logged where a read
# swallows the failure.
REFUSALS = ("refused by the database", "InsufficientPrivilege", "ReadOnlySqlTransaction",
            "permission denied", "read-only transaction")
# Every route a guest with an identity saves through, in order: (method, path template, path,
# body). A new one needs its line here; an installed feature's, in its e2e fixtures
# (``GUEST_SAVES``, each with a fifth item: the name its answer's ``id`` is kept under for the
# paths after it, the name and where the id is in the answer, or None).
SAVES = (
    ("POST", "/api/v1/watchlist", "/api/v1/watchlist", {"ticker": "DEMO"}),
    ("POST", "/api/v1/watchlist/import", "/api/v1/watchlist/import", {"text": "TEST"}),
    ("PUT", "/api/v1/watchlist/order", "/api/v1/watchlist/order", {"tickers": ["TEST", "DEMO"]}),
    ("PUT", "/api/v1/watchlist/threshold", "/api/v1/watchlist/threshold", {"move_threshold": 7}),
    ("PUT", "/api/v1/watchlist/{ticker}/seen", "/api/v1/watchlist/DEMO/seen",
     {"at": "2026-01-02T15:00:00Z"}),
    ("PUT", "/api/v1/watchlist/acknowledged", "/api/v1/watchlist/acknowledged",
     {"at": "2026-01-03T15:00:00Z"}),
    ("DELETE", "/api/v1/watchlist/{ticker}", "/api/v1/watchlist/TEST", None),
    ("PUT", "/api/v1/display", "/api/v1/display", {"colors": {"preset": "asia"}}),
    ("POST", "/api/v1/events/sets", "/api/v1/events/sets",
     {"kind": "custom", "request_id": "smoke-set", "text": json.dumps({"events": [
         {"ticker": "DEMO", "date": "2024-06-10", "session": "during", "name": "Keynote"}]})}),
    ("PUT", "/api/v1/events/sets/{set_id}", "/api/v1/events/sets/{saved}", {"title": "Renamed"}),
    ("DELETE", "/api/v1/events/sets/{set_id}", "/api/v1/events/sets/{saved}", None),
)
# Every route a guest with an identity asks for work through (``iirp.guest.requests``), the same
# way. A new one needs its line here.
REQUESTS = (
    ("POST", "/api/v1/prices/refresh", "/api/v1/prices/refresh", {"symbol": "DEMO"}),
    ("POST", "/api/v1/securities/{symbol}/classification/refresh",
     "/api/v1/securities/DEMO/classification/refresh", None),
    ("POST", "/api/v1/market/{symbol}/history", "/api/v1/market/DEMO/history", None),
    ("POST", "/api/v1/transactions/{transaction_id}/price-window",
     "/api/v1/transactions/{transaction}/price-window", {"request_id": "smoke-window"}),
    ("POST", "/api/v1/insider/prices", "/api/v1/insider/prices",
     {"n": 5, "items": [{"ticker": "DEMO", "date": "{clock}"}], "foreground": True}),
    ("POST", "/api/v1/sectors/prices", "/api/v1/sectors/prices", {"foreground": True}),
    ("POST", "/api/v1/insider/quotes", "/api/v1/insider/quotes", {"symbols": ["DEMO"]}),
    ("POST", "/api/v1/insider/lookup", "/api/v1/insider/lookup", {"query": "DEMO"}),
    ("POST", "/api/v1/insider/fetch", "/api/v1/insider/fetch", {"cik": "123", "kind": "company"}),
    ("POST", "/api/v1/analyses", "/api/v1/analyses",
     {"request_id": "smoke-analysis", "kind": "monthly", "tickers": ["DEMO"],
      "historical_years": 1, "benchmark": None}),
    # The owner's analyses and event list: each fails as not found, the guest's own only.
    ("POST", "/api/v1/analyses/{analysis_id}/refresh", "/api/v1/analyses/{monthly}/refresh",
     None),
    ("POST", "/api/v1/events/sets/{set_id}/analyses", "/api/v1/events/sets/{event_set}/analyses",
     {"request_id": "smoke-events"}),
    ("POST", "/api/v1/events/analyses/{analysis_id}/refresh",
     "/api/v1/events/analyses/{event_dates}/refresh", None),
    ("POST", "/api/v1/events/analyses/{analysis_id}/variant",
     "/api/v1/events/analyses/{event_dates}/variant", {"request_id": "smoke-variant", "n": 3}),
)
# A code someone once looked up (its security is saved) that the owner starts watching between
# rounds of guest reads (``test_the_owners_watchlist_changes_no_guest_answer``).
PROBE = "ZZPROBE"
# A guest's own request: none of anyone else's is found.
REQUEST_STATE = "/api/v1/guest/requests/{request_id}"
# A guest's own SEC lookup, the same.
LOOKUP_STATE = "/api/v1/insider/lookup/{job_id}"
# The owner's analyses, in the owner's batches, which guests do not see; nor the owner's event
# lists.
OWNER_ANALYSES = tuple(f"/api/v1{prefix}/analyses/{{analysis_id}}{suffix}"
                       for prefix in ("", "/events") for suffix in ("", "/today", "/export"))
OWNERS = (*OWNER_ANALYSES, "/api/v1/events/sets/{set_id}")


def switch(environment: dict):
    """Set or remove these variables and start over with new settings and a new engine."""
    engine().dispose()
    for key, value in environment.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    engine.cache_clear()
    settings.cache_clear()


@pytest.fixture(scope="module")
def seeded(lifecycle_database, tmp_path_factory):
    """The browser fixtures' ids, and the process switched to a guest on the guest role."""
    import scripts.e2e_data as fixtures

    runtime = tmp_path_factory.mktemp("guest-runtime")
    owner = {key: os.environ.get(key) for key in ("IIRP_DATABASE_URL", "IIRP_RUNTIME_DIR",
                                                   "IIRP_GUEST", "IIRP_GUEST_PRINCIPAL_KEY")}
    switch({"IIRP_RUNTIME_DIR": str(runtime)})
    with pytest.MonkeyPatch.context() as patch:
        # The test server's host name differs from the browser stack's; the database is the
        # module's own iirp_v1_test_* one.
        patch.setattr(fixtures, "require_test_database", lambda: None)
        fixtures.seed(runtime / "fixtures.json")
    ids = json.loads((runtime / "fixtures.json").read_text())
    with session() as s:
        ids["digest"] = s.scalar(select(SourceObject.sha256).where(
            SourceObject.relative_path.like("synthetic/%")).limit(1))
        ids["person"] = s.scalar(select(Owner.id).order_by(Owner.id).limit(1))
        ids["event_set"] = s.scalar(select(EventSet.id).limit(1))
        ids["company"] = s.scalar(select(TransactionEvent.issuer_id).where(
            TransactionEvent.issuer_id == COMPANY).limit(1))
        security = s.scalar(select(Security).where(Security.symbol == "DEMO"))
    # The owner confirms the trade's security, as an export needs (the fixtures leave it out).
    with session() as s, s.begin():
        s.add(SecurityIdentifier(security_id=security.id, provider="synthetic-guest-smoke",
                                 symbol="DEMO", valid_from=date(2000, 1, 1)))
    map_transaction_security(ids["transaction"], {"security_id": security.id,
                                                  "evidence": "synthetic issuer and class"})
    ids["sentinel"] = watched_only(ids)
    dbroles.ensure(PASSWORD)
    guest_url = make_url(owner["IIRP_DATABASE_URL"]).set(username=dbroles.ROLE,
                                                          password=PASSWORD)
    switch({"IIRP_DATABASE_URL": guest_url.render_as_string(hide_password=False),
            "IIRP_GUEST": "1", "IIRP_GUEST_PRINCIPAL_KEY": "synthetic-guest-smoke-identity-key"})
    try:
        yield ids
    finally:
        switch(owner)
        drop_guest_role()


def watched_only(ids):
    """Add the sentinel to the owner's watchlist and let each feature derive its data from it;
    the probes, each checked here to show its marker to the owner."""
    from iirp.api.app import app
    from iirp.models import WatchlistItem, now

    probes = []
    with session() as s, s.begin():
        s.add(WatchlistItem(ticker=SENTINEL, added_at=now() - timedelta(days=30)))
        for path in sorted((ROOT / "frontend/src/features").glob("*/e2e/seed.py")):
            if derive := runpy.run_path(str(path)).get("guest_sentinel"):
                probes += derive(s, SENTINEL, ids)
    owner = TestClient(app, headers={"X-IIRP-Client": "web"})
    for probe in probes:
        answer = owner.get(probe["path"], params=probe.get("query", {}))
        assert answer.status_code == 200 and probe["marker"] in answer.text, (probe, answer.text)
    return probes


def guest_routes():
    from iirp.api.app import app

    return [route for route in iter_route_contexts(app.routes)
            if isinstance(route.original_route, APIRoute)
            and mark_of(route.endpoint) in (GUEST_READ, GUEST_POST_READ)]


def requests_for(ids, feed):
    """``path template -> (method, concrete path, query, body)``.

    Path parameters come from the fixtures by name; a route with one the fixtures have no
    value for is returned in ``unfilled`` with the parameter, so it is called out, not skipped.
    """
    cutoff = date.fromisoformat(ids["clock"][:10])
    values = {
        "digest": ids["digest"], "group_id": feed["groups"][0]["id"],
        "transaction_id": ids["transaction"], "symbol": "DEMO", "set_id": ids["event_set"],
        "kind": "company", "cik": COMPANY.lstrip("0"), "path": "market/DEMO",
        "request_id": "guest-check", "job_id": "guest-check",
    }
    # Parameters whose value depends on the route.
    by_route = {
        "/api/v1/companies/{entity_id}": {"entity_id": ids["company"]},
        "/api/v1/companies/{entity_id}/insider-summary": {"entity_id": ids["company"]},
        "/api/v1/people/{entity_id}": {"entity_id": ids["person"]},
        "/api/v1/analyses/{analysis_id}": {"analysis_id": ids["monthly"]},
        "/api/v1/analyses/{analysis_id}/today": {"analysis_id": ids["monthly"]},
        "/api/v1/analyses/{analysis_id}/export": {"analysis_id": ids["monthly"]},
        "/api/v1/events/analyses/{analysis_id}": {"analysis_id": ids["event_dates"]},
        "/api/v1/events/analyses/{analysis_id}/today": {"analysis_id": ids["event_dates"]},
        "/api/v1/events/analyses/{analysis_id}/export": {"analysis_id": ids["event_dates"]},
        "/api/v1/events/prompts/{kind}": {"kind": "custom"},
        "/api/v1/calendar-events/{key}": {"key": "christmas"},
    }
    queries = {
        "/api/v1/prices/refresh": {"symbol": "DEMO"},
        "/api/v1/feed/updates": {"session_id": feed["session_id"], "include_groups": True},
        "/api/v1/feed/groups/{group_id}": {"session_id": feed["session_id"]},
        "/api/v1/search": {"q": "DEMO"},
        "/api/v1/insider/bars": {"ticker": "DEMO",
                                 "start_date": str(cutoff - timedelta(days=60))},
        "/api/v1/insider/windows": {"items": f"DEMO|{cutoff - timedelta(days=7)}|{COMPANY}"},
        "/api/v1/insider/feed-prices": {"revisions": ",".join(
            group["revision_id"] for group in feed["groups"] if group.get("revision_id"))},
        "/api/v1/price-range": {"symbol": "DEMO"},
        "/api/v1/calendar-events": {"symbols": "DEMO"},
        "/api/v1/calendar-events/{key}": {"symbols": "DEMO"},
    }
    bodies = {"/api/v1/prices/today": {"symbol": "DEMO"},
              "/api/v1/tickers/check": {"text": "DEMO, TEST"},
              "/api/v1/events/validate": {"kind": "custom", "text": json.dumps({"events": [
                  {"ticker": "DEMO", "date": "2024-06-10", "session": "during",
                   "name": "Keynote"}]})}}
    # Optional features name their own routes' values in their fixtures: ``guest:<route>`` ->
    # its ``path`` and ``query`` parameters, a read-only POST's ``body`` and, for a route that
    # shows guests only their own records, the ``status`` it answers about the owner's (404).
    for key, given in ids.items():
        if key.startswith("guest:"):
            route = key.removeprefix("guest:")
            by_route[route], queries[route] = given.get("path", {}), given.get("query", {})
            if "body" in given:
                bodies[route] = given["body"]
    planned, unfilled = {}, []
    for route in guest_routes():
        names = re.findall(r"\{(\w+)(?::\w+)?\}", route.path)
        given = {**values, **by_route.get(route.path, {})}
        missing = [name for name in names if given.get(name) is None]
        if missing:
            unfilled.append(f"{route.path}: no fixture value for {', '.join(missing)}")
            continue
        path = re.sub(r"\{(\w+)(?::\w+)?\}", lambda found: str(given[found.group(1)]),
                      route.path)
        method = "POST" if mark_of(route.endpoint) == GUEST_POST_READ else "GET"
        planned[route.path] = (method, "/" + path.lstrip("/"), queries.get(route.path, {}),
                               bodies.get(route.path))
    return planned, unfilled


def expected(ids):
    """The status a feature's route answers that is not 200 (``status`` in its fixtures)."""
    return {key.removeprefix("guest:"): given.get("status", 200)
            for key, given in ids.items() if key.startswith("guest:")}


def built():
    from iirp.api.app import DIST

    return (DIST / "index.html").is_file()


def test_every_guest_route_reads_on_the_guest_role(seeded, caplog):
    from iirp.api.app import app

    caplog.set_level(logging.WARNING)
    with TestClient(app, headers={"X-IIRP-Client": "web"},
                    raise_server_exceptions=False) as client:
        # The process started: its role check found the guest role fit.
        assert client.get("/api/v1/access").json() == {"guest": True, "identity": False,
                                                       "paused": False, "sandbox": None,
                                                       "limits": None}
        feed = client.get("/api/v1/feed")
        assert feed.status_code == 200, feed.text
        planned, unfilled = requests_for(seeded, feed.json())
        assert not unfilled, unfilled
        answers, told = {}, []
        for template, (method, path, query, body) in planned.items():
            response = client.request(method, path, params=query, json=body)
            answers[template] = response.status_code, response.text[:300]
            if SENTINEL in response.text:
                told.append(template)
        # Nothing derived from the owner's watchlist reaches a guest.
        for probe in seeded["sentinel"]:
            answer = client.get(probe["path"], params=probe.get("query", {}))
            if answer.status_code != probe.get("status", 200) or probe["marker"] in answer.text:
                told.append(f"{probe['path']} {probe.get('query', {})}: {answer.status_code}")
    assert told == [], told
    failed = {template: answer for template, answer in answers.items()
              if answer[0] >= 500 or "guest.read_only" in answer[1]}
    # Without a frontend build (tests run before it) the page fallback says so.
    if not built():
        assert answers.pop("/{path:path}")[0] == 503
        failed.pop("/{path:path}", None)
    assert answers.pop(REQUEST_STATE)[0] == 404
    assert answers.pop(LOOKUP_STATE)[0] == 404
    assert {template: answers.pop(template)[0] for template in OWNERS} \
        == dict.fromkeys(OWNERS, 404)
    assert not failed, failed
    # Reads that swallow a failed write (a page snapshot's registration) only log it.
    assert not [record.getMessage() for record in caplog.records
                if record.levelno >= logging.ERROR]
    assert not [word for word in REFUSALS if word in caplog.text]
    # Every route answered with its data: nothing is missing among the fixtures.
    assert {template: answer for template, answer in answers.items()
            if answer[0] != expected(seeded).get(template, 200)} == {}
    assert len(answers) >= 45


def test_a_guest_with_an_identity_saves_and_reads_on_the_guest_role(seeded, caplog):
    from iirp.api.app import app

    caplog.set_level(logging.WARNING)
    saving = {(method, route.path) for route in iter_route_contexts(app.routes)
              if isinstance(route.original_route, APIRoute)
              and mark_of(route.endpoint) == GUEST_SANDBOX for method in route.methods}
    listed = (*((*item, None) for item in SAVES),
              *(item for given in feature_fixtures().values()
                for item in given.get("GUEST_SAVES", ())))
    assert saving == {(method, template) for method, template, _, _, _ in listed}
    login = {"X-IIRP-Client": "web", "Tailscale-User-Login": "smoke@example.test"}
    with TestClient(app, headers=login, raise_server_exceptions=False) as client:
        answers, saved = {}, {}
        for method, template, path, body, keep in listed:
            answers[(method, template)] = client.request(method, path.format(**saved), json=body)
            if template == "/api/v1/events/sets":
                saved["saved"] = answers[(method, template)].json()["set"]["id"]
            if keep is not None:
                name, *steps = (keep, "id") if isinstance(keep, str) else keep
                found = answers[(method, template)].json()
                for step in steps:
                    found = found[step]
                saved[name] = found
        assert {key: (answer.status_code, answer.text[:300]) for key, answer in answers.items()
                if answer.status_code not in (200, 201, 204)} == {}
        access = client.get("/api/v1/access").json()
        assert access["sandbox"] is not None
        assert access["limits"] == {"at_once": 3, "daily": 100, "new_tickers": 30, "sec": 5}
        assert [item["ticker"] for item in client.get("/api/v1/watchlist").json()["items"]] \
            == ["DEMO"]
        planned, _ = requests_for(seeded, client.get("/api/v1/feed").json())
        read = {template: client.request(method, path, params=query, json=body).status_code
                for template, (method, path, query, body) in planned.items()}
    read.pop("/{path:path}", None)
    assert read.pop(REQUEST_STATE) == 404
    assert read.pop(LOOKUP_STATE) == 404
    assert {template: read.pop(template) for template in OWNERS} == dict.fromkeys(OWNERS, 404)
    assert {template: status for template, status in read.items()
            if status != expected(seeded).get(template, 200)} == {}
    assert not [word for word in REFUSALS if word in caplog.text]


@pytest.fixture(scope="module", autouse=True)
def owner_url(lifecycle_database):
    """The module database as its owner, before ``seeded`` switches to the guest role."""
    return os.environ["IIRP_DATABASE_URL"]


def carried_out(url):
    """Run the worker's executor on the owner's role until no request is left queued."""
    from iirp import db
    from iirp.guest import requests

    owner = create_engine(url, connect_args={"options": "-c timezone=UTC"})
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(db, "engine", lambda: owner)
            patch.setattr(settings(), "guest", False)
            while requests.run():
                pass
    finally:
        owner.dispose()


def test_a_guest_with_an_identity_asks_for_work_on_the_guest_role(owner_url, seeded, caplog,
                                                                    monkeypatch):
    from iirp.api.app import app
    from iirp.guest import requests
    from iirp.guest.requests import HEADER

    # Installed features name their own (``GUEST_REQUESTS`` in their e2e fixtures).
    listed = REQUESTS + tuple(item for given in feature_fixtures().values()
                              for item in given.get("GUEST_REQUESTS", ()))
    # All at once here; the limits have their own tests.
    monkeypatch.setattr(requests, "MAX_OPEN_REQUESTS", len(listed))
    monkeypatch.setattr(requests, "MAX_GUEST_JOBS", 10 * len(listed))
    given = {"transaction": seeded["transaction"], "clock": seeded["clock"][:10],
             **{key: seeded[key] for key in ("monthly", "event_dates", "event_set")}}

    caplog.set_level(logging.WARNING)
    asking = {(method, route.path) for route in iter_route_contexts(app.routes)
              if isinstance(route.original_route, APIRoute)
              and mark_of(route.endpoint) == GUEST_REQUEST for method in route.methods}
    assert asking == {(method, template) for method, template, _, _ in listed}
    login = {"X-IIRP-Client": "web", "Tailscale-User-Login": "smoke-requests@example.test"}
    with TestClient(app, headers=login, raise_server_exceptions=False) as client:
        answers = {(method, template): client.request(
            method, path.format(**given),
            json=json.loads(json.dumps(body).replace("{clock}", given["clock"])))
            for method, template, path, body in listed}
        assert {key: (answer.status_code, answer.text[:300]) for key, answer in answers.items()
                if answer.status_code != 202 or HEADER not in answer.headers} == {}
        ids = {key: answer.headers[HEADER] for key, answer in answers.items()}
        assert {key: client.get(REQUEST_STATE.format(request_id=found)).json()["status"]
                for key, found in ids.items()} == dict.fromkeys(answers, "queued")
        carried_out(owner_url)
        states = {key: client.get(REQUEST_STATE.format(request_id=found)).json()
                  for key, found in ids.items()}
    # SEC requests go one at a time for all guests: one may wait for the other's job.
    left = {key: state["kind"] for key, state in states.items() if state["status"] == "queued"}
    assert len(left) <= 1 and set(left.values()) <= {"sec_lookup", "sec_fetch"}, left
    # The others were carried out, or failed for a reason of their own (such as no SEC
    # contact in the tests), none unexpectedly.
    assert {key: (state["status"], state["message"]) for key, state in states.items()
            if key not in left and state["status"] != "done"
            and (state["message"] or {}).get("code") in (None, "guest.request_failed")} == {}
    assert not [word for word in REFUSALS if word in caplog.text]


def feature_fixtures():
    """Each feature's e2e fixtures (``frontend/src/features/<name>/e2e/seed.py``), by package."""
    return {f"iirp.{path.parent.parent.name}": runpy.run_path(str(path))
            for path in sorted((ROOT / "frontend/src/features").glob("*/e2e/seed.py"))}


def compared(planned, fixtures):
    """The planned reads whose answers must not depend on the owner's watchlist: every public
    route, and a feature's once its fixtures say so (``GUEST_COMPARED``); each as planned and,
    when it names the fixtures' stock code, with ``PROBE`` instead."""
    installed = {module.__name__.rsplit(".", 1)[0] for module in extensions.installed()}
    opted = {package for package, given in fixtures.items() if given.get("GUEST_COMPARED")}
    package = {route.path: ".".join(route.endpoint.__module__.split(".")[:2])
               for route in guest_routes()}
    found = {}
    for template, (method, path, query, body) in planned.items():
        if package.get(template) in installed - opted:
            continue
        found[(template, "fixture")] = method, path, query, body
        probe = json.loads(json.dumps([path, query, body]).replace("DEMO", PROBE))
        if probe != [path, query, body]:
            found[(template, "probe")] = method, *probe
    return found


def flat(value, path="body"):
    """A JSON answer as field path -> value; containers by their kind and length."""
    if isinstance(value, dict):
        items, found = value.items(), {path: "{}"}
    elif isinstance(value, list):
        items, found = enumerate(value), {path: f"[{len(value)}]"}
    else:
        return {path: value}
    for key, item in items:
        found.update(flat(item, f"{path}/{key}"))
    return found


def read_round(planned):
    """Every planned read once, as a guest: its status, snapshot header and fields."""
    from iirp.api.app import app
    from iirp.overview_snapshots import HEADER

    answers = {}
    with TestClient(app, headers={"X-IIRP-Client": "web"},
                    raise_server_exceptions=False) as client:
        for key, (method, path, query, body) in planned.items():
            response = client.request(method, path, params=query, json=body)
            try:
                data = response.json()
            except ValueError:
                data = response.text
            answers[key] = {"status": response.status_code,
                            "snapshot": response.headers.get(HEADER), **flat(data)}
    return answers


# The modules that judge a saved quote fresh, live or delayed at read time.
QUOTE_CLOCK = ("iirp.market.stock_quotes", "iirp.market.reads")


@contextmanager
def one_instant(fixtures):
    """The clock of the modules a compared feature names (``GUEST_CLOCK``) held at one instant,
    and of the saved quotes' freshness (``QUOTE_CLOCK``): a scheduled time passing between two
    reads changes them whatever the owner watches. In a regular session a saved quote is due
    again a minute after it was read, so a slow round would turn it stale."""
    from iirp.models import now

    instant = now()
    with pytest.MonkeyPatch.context() as patch:
        for module in QUOTE_CLOCK:
            patch.setattr(f"{module}.now", lambda: instant)
        for feature in fixtures.values():
            if feature.get("GUEST_COMPARED"):
                for module in feature.get("GUEST_CLOCK", ()):
                    patch.setattr(f"{module}.now", lambda: instant)
        yield


def changed(first, second, after):
    """Fields of each answer in ``after`` that differ from ``first``, except those that already
    differ between ``first`` and ``second`` (read before anything changed: times, sessions)."""
    missing = object()
    found = {}
    for key, before in first.items():
        again, later = second[key], after[key]
        noise = {field for field in before.keys() | again.keys()
                 if before.get(field, missing) != again.get(field, missing)}
        fields = sorted(field for field in before.keys() | later.keys() if field not in noise
                        and before.get(field, missing) != later.get(field, missing))
        if fields:
            found[key] = {field: (before.get(field), later.get(field)) for field in fields[:5]}
    return found


@contextmanager
def as_owner(url):
    """The owner's process on the owner's role, for a while."""
    from iirp import db

    owner = create_engine(url, connect_args={"options": "-c timezone=UTC"})
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(db, "engine", lambda: owner)
            patch.setattr(settings(), "guest", False)
            yield
    finally:
        owner.dispose()


def fields(row):
    from sqlalchemy import inspect

    return {attribute.key: getattr(row, attribute.key)
            for attribute in inspect(row).mapper.column_attrs}


def set_aside(codes):
    """Each code's long-term series (its fields and bars), size facts and 24-hour cache, removed:
    the stocks as nothing keeps them long-term. ``watch`` brings them back as the owner's."""
    from iirp.models import LongPriceBar, LongPriceSeries, PriceCache, StockSize

    columns = [column for column in LongPriceBar.__table__.columns if column.name != "cache_id"]
    saved = {}
    with session() as s, s.begin():
        for code in codes:
            row = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == code))
            bars = [dict(bar) for bar in s.execute(
                select(*columns).where(LongPriceBar.cache_id == row.id)).mappings()]
            size = s.get(StockSize, code)
            saved[code] = fields(row), bars, fields(size) if size else None
            if size is not None:
                s.delete(size)
            s.execute(delete(PriceCache).where(PriceCache.security_id == row.security_id))
            s.delete(row)
    return saved


def read_overview_ahead(again=False):
    """The worker's read-ahead of the default Insider overview (``iirp.page_snapshots``), as
    the owner; ``again`` once its inputs changed."""
    from iirp import overview_snapshots, page_snapshots
    from iirp.jobs.queue import claim
    from iirp.models import PageSnapshot, now

    with session() as s, s.begin():
        page_snapshots.register(s, "overview", {}, now())
        if again:
            s.execute(update(PageSnapshot).values(stale_at=now()))
            page_snapshots._request(s, page_snapshots.key_for("overview", {}), now())
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(overview_snapshots, "_busy", lambda s: None)
        while (job := claim({page_snapshots.KIND})) is not None:
            page_snapshots.run(job, lambda: False)


def watch(ids, fixtures, saved):
    """What the owner's watching the set-aside codes and ``PROBE`` leaves in the shared data, as
    the worker saves it: the watches; their long-term series marked watched, with their daily
    bars and size facts (``PROBE`` DEMO's), and the local copies the owner's analyses of them
    build (``long_prices.materialize``: every bar, splits included); each comparing feature's
    derived rows
    (``guest_sentinel``); the read-ahead of the watched companies (``iirp.overview_snapshots``;
    DEMO's as well, an index member the owner watches), and the Insider overview read again."""
    from iirp import overview_snapshots
    from iirp.api.app import app
    from iirp.jobs.queue import claim
    from iirp.market.long_prices import WATCHED
    from iirp.market.stock_quotes import stock_quote
    from iirp.models import (
        LongPriceBar,
        LongPriceSeries,
        MarketQuote,
        PriceCache,
        PriceCacheBar,
        StockSize,
        WatchlistItem,
        now,
    )

    with session() as s, s.begin():
        probe = s.scalar(select(Security.id).where(Security.symbol == PROBE))
        demo = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "DEMO"))
        columns = [column for column in LongPriceBar.__table__.columns if column.name != "cache_id"]
        bars = [dict(bar) for bar in s.execute(
            select(*columns).where(LongPriceBar.cache_id == demo.id)).mappings()]
        size = fields(s.get(StockSize, "DEMO"))
        given = {**saved, PROBE: ({**{key: value for key, value in fields(demo).items()
                                      if key != "id"}, "symbol": PROBE, "security_id": probe},
                                  bars, {**size, "symbol": PROBE, "cik": None})}
        for code, (row, bars, size) in given.items():
            if s.get(WatchlistItem, code) is None:
                s.add(WatchlistItem(ticker=code, added_at=now()))
            series = LongPriceSeries(**{**row, "details": {**(row["details"] or {}), WATCHED: True}})
            s.add(series)
            s.flush()
            s.execute(LongPriceBar.__table__.insert(), [{**bar, "cache_id": series.id}
                                                        for bar in bars])
            if size is not None:
                s.add(StockSize(**size))
            if code in TAKEN:
                copy = PriceCache(security_id=row["security_id"], start_date=row["start_date"],
                                  end_date=row["complete_through"],
                                  complete_through=row["complete_through"],
                                  provider="local_long_prices", fetched_at=now(),
                                  expires_at=now() + timedelta(hours=24), details={})
                s.add(copy)
                s.flush()
                s.execute(PriceCacheBar.__table__.insert(), [
                    {key: value for key, value in {**bar, "cache_id": copy.id}.items()
                     if key in PriceCacheBar.__table__.columns} for bar in bars])
            # The owner's watchlist keeps its codes' quotes fresh (``iirp.guest.quotes``).
            s.merge(MarketQuote(symbol=code, fetched_at=now(), data=stock_quote(code, {
                "regularMarketPrice": 25.4, "regularMarketTime": now().timestamp(),
                "regularMarketPreviousClose": 25, "currency": "USD"}, now())))
        for feature in fixtures.values():
            if feature.get("GUEST_COMPARED") and (derive := feature.get("guest_sentinel")):
                derive(s, PROBE, ids)
    # One company at a time, as the scheduler queues them.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(overview_snapshots, "_busy", lambda s: None)
        for company, code in ((COMPANY, "DEMO"), *((cik, code) for code, cik in TAKEN.items())):
            with session() as s, s.begin():
                overview_snapshots.request(company, code, s)
            job = claim({overview_snapshots.KIND})
            assert job is not None
            overview_snapshots.run(job, lambda: False)
    read_overview_ahead(again=True)
    # The owner's own reads show what was derived.
    owner = TestClient(app, headers={"X-IIRP-Client": "web"})
    for code in (PROBE, *TAKEN):
        assert owner.get(f"/api/v1/market/{code}").status_code == 200
    summary = owner.get(f"/api/v1/companies/{COMPANY}/insider-summary", params={"months": 6})
    assert summary.status_code == 200 and overview_snapshots.HEADER in summary.headers
    assert overview_snapshots.HEADER in owner.get("/api/v1/insider/overview").headers


def test_the_owners_watchlist_changes_no_guest_answer(owner_url, seeded):
    """Each guest read (public, and of features that compare theirs) answers the same, field by
    field, before and after the owner starts watching codes and the worker derives their data:
    ``PROBE`` (no company) and the ``TAKEN`` stocks (trades shown after a split). Before, none
    has a long-term series, as for stocks nothing else keeps."""
    fixtures = feature_fixtures()
    with as_owner(owner_url):
        with session() as s, s.begin():
            s.add(Security(symbol=PROBE, name="SYNTHETIC probe", instrument="EQUITY",
                           currency="USD", exchange="NYSE", calendar="XNYS", status="VERIFIED"))
        saved = set_aside(TAKEN)
        read_overview_ahead()
    from iirp.api.app import app

    with TestClient(app, headers={"X-IIRP-Client": "web"}) as client:
        planned, unfilled = requests_for(seeded, client.get("/api/v1/feed").json())
    assert not unfilled, unfilled
    reads = compared(planned, fixtures)
    # Their trades, in their companies' histories and summaries, and their charts.
    for code, company in TAKEN.items():
        for template in ("/api/v1/companies/{entity_id}",
                         "/api/v1/companies/{entity_id}/insider-summary", "/api/v1/insider/bars"):
            method, path, query, body = planned[template]
            reads[(template, code)] = method, path.replace(COMPANY, company), \
                {**query, "ticker": code} if "ticker" in query else query, body
    assert any(variant == "probe" for _, variant in reads)
    with one_instant(fixtures):
        first, second = read_round(reads), read_round(reads)
        with as_owner(owner_url):
            watch(seeded, fixtures, saved)
        found = changed(first, second, read_round(reads))
    assert not found, json.dumps({" ".join(key): value for key, value in found.items()},
                                 default=str, indent=1)
