"""The read-only guest mode answers only routes marked for guests (``iirp.access``)."""

import asyncio
import inspect
import logging
import re
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from iirp import access, dbroles, extensions
from iirp.access import (
    GUEST_POST_READ,
    GUEST_READ,
    GUEST_REQUEST,
    GUEST_SANDBOX,
    OWNER_ONLY,
    REASON,
    guest_allowed,
    mark_of,
)
from iirp.config import ROOT, settings
from iirp.guest import DAILY_LIMITS
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import Request
from starlette.routing import Mount

# The public read-only POSTs: queries whose answer needs a typed body or names today's session,
# and the checks of what a new analysis or event list is given.
PUBLIC_READ_POSTS = {
    "/api/v1/analyses/{analysis_id}/today",
    "/api/v1/events/analyses/{analysis_id}/today",
    "/api/v1/prices/today",
    "/api/v1/sectors/rotation/today",
    "/api/v1/events/validate",
    "/api/v1/tickers/check",
}
# Every read-only POST, optional features' own included, stays a short list.
MAX_READ_POSTS = 11
WRITES = ("POST", "PUT", "PATCH", "DELETE")
# Marks of routes that save, and so need a guest with an identity.
SAVES = (GUEST_SANDBOX, GUEST_REQUEST)


@pytest.fixture
def app():
    from iirp.api.app import app

    return app


@pytest.fixture
def as_guest(monkeypatch):
    monkeypatch.setattr(settings(), "guest", True)


def api_routes(routes) -> list:
    """Every API route with its full path, those of included routers as well."""
    return [route for route in iter_route_contexts(routes) if isinstance(route.original_route, APIRoute)]


def feature_endpoints() -> dict:
    """Each installed optional feature's route handlers, by its extension module."""
    return {module.__name__: {route.endpoint for router in getattr(module, "ROUTERS", ())
                              for route in api_routes(router.routes)}
            for module in extensions.installed()}


def classified_scope(app) -> list:
    """Public routes, and the routes of every feature that has started marking its own."""
    features = feature_endpoints()
    pending = set().union(*(endpoints for endpoints in features.values()
                            if not any(mark_of(endpoint) for endpoint in endpoints)))
    return [route for route in api_routes(app.routes) if route.endpoint not in pending]


def concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "guest-check", path)


def code(response) -> str | None:
    return (response.json().get("detail") or {}).get("code")


def test_marks_match_their_methods(app):
    wrong = []
    for route in api_routes(app.routes):
        mark = mark_of(route.endpoint)
        if mark in (GUEST_READ, OWNER_ONLY) and not route.methods <= access.READ_METHODS:
            wrong.append(f"{sorted(route.methods)} {route.path}: {mark} is for GET routes")
        if mark in (GUEST_SANDBOX, GUEST_REQUEST) and not route.methods <= access.WRITE_METHODS:
            wrong.append(f"{sorted(route.methods)} {route.path}: {mark} is for write routes")
        if mark == GUEST_POST_READ and (route.methods != {"POST"}
                                        or not getattr(route.endpoint, REASON, "").strip()):
            wrong.append(f"{sorted(route.methods)} {route.path}: a read-only POST with a reason")
    assert not wrong


def test_every_get_route_is_classified_for_guests(app):
    unclassified = [route.path for route in classified_scope(app)
                    if "GET" in route.methods and mark_of(route.endpoint) not in (GUEST_READ, OWNER_ONLY)]
    assert not unclassified, (
        "mark these GET routes @guest_read or @owner_only (iirp.access): " + ", ".join(unclassified))


def test_read_only_posts_stay_a_short_list(app):
    features = set().union(*feature_endpoints().values())
    posts = [route for route in api_routes(app.routes) if mark_of(route.endpoint) == GUEST_POST_READ]
    assert {route.path for route in posts if route.endpoint not in features} == PUBLIC_READ_POSTS
    assert len(posts) <= MAX_READ_POSTS


def test_only_documentation_and_assets_are_outside_the_gate(app):
    """Routes that are not API routes skip the gate's dependency: only FastAPI's own pages,
    which a guest process does not create, and the built frontend's assets."""
    documentation = {app.openapi_url, app.docs_url, f"{app.docs_url}/oauth2-redirect", app.redoc_url}
    others = [route for route in iter_route_contexts(app.routes)
              if not isinstance(route.original_route, APIRoute)]
    assert all(route.path in documentation
               or (isinstance(route.original_route, Mount) and route.name == "assets")
               for route in others)
    assert FastAPI(**access.documentation_urls()).routes
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings(), "guest", True)
        assert not FastAPI(**access.documentation_urls()).routes


def test_guest_gets_403_from_every_route_not_marked_for_guests(app, as_guest):
    client = TestClient(app, headers={"X-IIRP-Client": "web"})
    checked, wrong = 0, []
    for route in api_routes(app.routes):
        for method in sorted(route.methods):
            if guest_allowed(route.endpoint, method):
                continue
            body = {"json": {}} if method in ("POST", "PUT", "PATCH") else {}
            response = client.request(method, concrete(route.path), **body)
            expected = "guest.read_only" if method in WRITES else "guest.owner_only"
            checked += 1
            if response.status_code != 403 or code(response) != expected:
                wrong.append(f"{method} {route.path}: {response.status_code}")
    # A public install (no exclusion list: its optional packages are left out) has over 60 such
    # routes; the private checkout's optional modules bring them past 150.
    assert checked > (150 if (ROOT / ".publish-exclude").exists() else 50)
    assert not wrong


def gate(route, method: str):
    """The gate as a request matched to ``route`` meets it (the router sets the original)."""
    request = Request({"type": "http", "method": method, "route": route.original_route,
                       "headers": []})
    return asyncio.run(access.guest_gate(request))


def test_marked_routes_pass_the_gate_and_others_do_not(app, as_guest):
    for route in api_routes(app.routes):
        for method in route.methods:
            if guest_allowed(route.endpoint, method) and mark_of(route.endpoint) in SAVES:
                # A save needs a VPN identity; these requests have none.
                with pytest.raises(HTTPException) as refused:
                    gate(route, method)
                assert "guest.identity_required" in refused.value.detail
            elif guest_allowed(route.endpoint, method):
                assert gate(route, method) is None
            else:
                with pytest.raises(HTTPException) as refused:
                    gate(route, method)
                assert refused.value.status_code == 403
    marked = {route.path for route in api_routes(app.routes) if mark_of(route.endpoint) == GUEST_READ}
    assert {"/api/v1/access", "/health/live", "/{path:path}"} <= marked


def test_owner_process_passes_every_route(app):
    for route in api_routes(app.routes):
        for method in route.methods:
            assert gate(route, method) is None
    client = TestClient(app, headers={"X-IIRP-Client": "web"})
    # Not refused by the gate: the body is checked as before.
    assert client.put("/api/v1/display", json={"unknown": 1}).status_code == 422


@pytest.mark.parametrize("guest", [False, True])
def test_access_says_whether_this_is_the_guest_entry(app, monkeypatch, guest):
    monkeypatch.setattr(settings(), "guest", guest)
    response = TestClient(app).get("/api/v1/access")
    assert response.status_code == 200
    # Without a VPN identity there is no sandbox (tests/test_guest_sandbox.py).
    assert response.json() == {"guest": guest, "identity": False, "paused": False,
                               "sandbox": None, "limits": None}


class Refused(Exception):
    def __init__(self, sqlstate):
        self.sqlstate = sqlstate


def database_error(sqlstate):
    from iirp.api.app import db_error

    error = SQLAlchemyError()
    error.orig = Refused(sqlstate)
    request = Request({"type": "http", "method": "GET", "path": "/api/v1/home", "headers": [],
                       "query_string": b"", "route": SimpleNamespace(path_format="/api/v1/home")})
    return asyncio.run(db_error(request, error))


@pytest.mark.parametrize("sqlstate", ["42501", "25006"])
def test_database_refusals_are_403_for_guests_only(monkeypatch, caplog, sqlstate):
    import json

    response = database_error(sqlstate)
    assert response.status_code == 503
    assert json.loads(response.body)["detail"]["code"] == "http.database_unavailable"
    monkeypatch.setattr(settings(), "guest", True)
    with caplog.at_level(logging.WARNING, logger="iirp.api.app"):
        response = database_error(sqlstate)
    assert response.status_code == 403
    assert json.loads(response.body)["detail"]["code"] == "guest.read_only"
    assert f"({sqlstate}): GET /api/v1/home" in caplog.text
    assert database_error("57014").status_code == 503


@pytest.mark.parametrize("guest", [False, True])
def test_guest_process_writes_no_defaults_at_startup(app, monkeypatch, guest):
    from iirp.api import app as module

    calls = []

    def ensure_defaults():
        calls.append("defaults")
        raise SQLAlchemyError("no database in this test")

    monkeypatch.setattr(settings(), "guest", guest)
    monkeypatch.setattr(settings(), "guest_principal_key", "k" * 32)
    monkeypatch.setattr(module, "ensure_defaults", ensure_defaults)
    monkeypatch.setattr(extensions, "startup", lambda: calls.append("startup"))
    # The guest process's role check has its own test (tests/test_guest_role.py).
    monkeypatch.setattr(dbroles, "refuse_writable_role", lambda: None)

    async def start():
        async with module.lifespan(app):
            pass
    asyncio.run(start())
    assert calls == ([] if guest else ["defaults"])


def test_every_guest_request_kind_has_an_executor(app):
    from iirp.guest.requests import KINDS

    kinds = {route.path: getattr(route.endpoint, access.KIND) for route in api_routes(app.routes)
             if mark_of(route.endpoint) == GUEST_REQUEST}
    assert kinds and {path: kind for path, kind in kinds.items() if kind not in KINDS} == {}
    assert all(spec.limit is None or spec.limit in DAILY_LIMITS for spec in KINDS.values())


def test_a_guest_request_route_is_the_owners_handler_unless_a_guest_calls(monkeypatch):
    from iirp.guest import requests

    def handler(symbol: str, force: bool = False):
        return {"symbol": symbol, "force": force}

    marked = access.guest_request("refresh")(handler)
    assert marked("AAPL", force=True) == {"symbol": "AAPL", "force": True}
    assert inspect.signature(marked) == inspect.signature(handler)
    monkeypatch.setattr(settings(), "guest", True)
    monkeypatch.setattr(requests, "submit", lambda kind, payload: (kind, payload))
    assert marked(symbol="AAPL", force=True) == ("refresh", {"symbol": "AAPL", "force": True})
