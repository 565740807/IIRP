"""The owner's page refuses requests that name another VPN login (IIRP_OWNER_LOGINS)."""

import pytest
from fastapi.testclient import TestClient
from iirp.api.app import OwnerLogins, app, owner_logins
from iirp.api.serve import PROXY_PORT
from iirp.config import settings
from starlette.staticfiles import StaticFiles

OWNER = "Owner@Example.com"
OTHER = "someone@example.com"
HEADER = "Tailscale-User-Login"
WRITE = {"X-IIRP-Client": "web"}
# A page, an asset, a GET endpoint, a health probe and writes: nothing is left open.
READS = ("/", "/insider", "/assets/index-synthetic.js", "/api/v1/access", "/health/live")
WRITES = (("PUT", "/api/v1/display"), ("POST", "/api/v1/diagnostics/collections"),
          ("DELETE", "/api/v1/watchlist/synthetic"))


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def owners(monkeypatch):
    monkeypatch.setattr(settings(), "owner_logins", f" {OWNER} , ,second@example.com")


def refused(response) -> bool:
    return (response.status_code == 403
            and response.json()["detail"]["code"] == "http.owner_login_only")


def test_the_list_ignores_case_spaces_and_empty_names(owners):
    assert owner_logins() == {"owner@example.com", "second@example.com"}


def test_another_login_is_refused_everywhere(client, owners):
    for path in READS:
        assert refused(client.get(path, headers={HEADER: OTHER})), path
    for method, path in WRITES:
        response = client.request(method, path, json={}, headers={**WRITE, HEADER: OTHER})
        assert refused(response), (method, path)
    # An empty value and a second header naming another login are refused as well.
    assert refused(client.get("/api/v1/access", headers={HEADER: ""}))
    assert refused(client.get("/api/v1/access", headers=[(HEADER, OWNER), (HEADER, OTHER)]))


def test_the_owner_passes_in_any_case_and_requests_without_the_header_pass(client, owners):
    for headers in ({HEADER: OWNER}, {HEADER: " OWNER@example.COM "},
                    {HEADER: "second@example.com"}, {}):
        for path in READS:
            assert not refused(client.get(path, headers=headers)), (path, headers)
        assert client.get("/api/v1/access", headers=headers).json()["guest"] is False
        # Past the login check, the origin check and validation answer as usual.
        posted = client.post("/api/v1/diagnostics/collections", json={"kind": "unknown"},
                             headers={**WRITE, **headers})
        assert posted.status_code == 422
        unmarked = client.post("/api/v1/diagnostics/collections", json={}, headers=headers)
        assert unmarked.json()["detail"]["code"] == "http.client_header_missing"


def test_without_owner_logins_nothing_is_checked(client, monkeypatch):
    monkeypatch.setattr(settings(), "owner_logins", " , ")
    assert client.get("/api/v1/access", headers={HEADER: OTHER}).json()["guest"] is False
    assert client.post("/api/v1/diagnostics/collections", json={"kind": "unknown"},
                       headers={**WRITE, HEADER: OTHER}).status_code == 422


def test_the_guest_process_does_not_check(client, owners, monkeypatch):
    monkeypatch.setattr(settings(), "guest", True)
    # Without the guest identity key the login names no sandbox (iirp.guest).
    assert client.get("/api/v1/access", headers={HEADER: OTHER}).json() == {
        "guest": True, "identity": False, "paused": False, "sandbox": None, "limits": None}


def test_built_assets_are_refused_to_another_login(tmp_path, owners):
    (tmp_path / "index-synthetic.js").write_text("export {}")
    client = TestClient(OwnerLogins(StaticFiles(directory=tmp_path)))
    assert client.get("/index-synthetic.js", headers={HEADER: OWNER}).status_code == 200
    assert client.get("/index-synthetic.js").status_code == 200
    assert refused(client.get("/index-synthetic.js", headers={HEADER: OTHER}))


def test_the_login_check_runs_before_the_host_and_origin_checks(client, owners):
    assert app.user_middleware[0].cls is OwnerLogins
    assert refused(client.get("/api/v1/access", headers={"Host": "evil.example", HEADER: OTHER}))
    assert refused(client.post("/api/v1/diagnostics/collections", json={"kind": "unknown"},
                               headers={"Origin": "https://evil.example", HEADER: OTHER}))


@pytest.fixture
def proxy_listener(monkeypatch):
    # As iirp.api.serve marks it; nothing else does.
    monkeypatch.setattr(app.state, "proxy_port", PROXY_PORT, raising=False)


def proxy_client():
    # A request on the listener the VPN's proxy points at.
    return TestClient(app, base_url=f"http://testserver:{PROXY_PORT}")


def test_a_proxied_request_without_a_login_is_refused(owners, proxy_listener):
    # A tagged device through ``tailscale serve``: no login header, whatever Host it names.
    proxied = proxy_client()
    for path in READS:
        assert refused(proxied.get(path)), path
        assert refused(proxied.get(path, headers={"Host": "127.0.0.1"})), path
    assert refused(proxied.post("/api/v1/diagnostics/collections", json={"kind": "unknown"},
                                headers=WRITE))
    assert not refused(proxied.get("/api/v1/access", headers={HEADER: OWNER}))
    assert refused(proxied.get("/api/v1/access", headers={HEADER: OTHER}))
    # This machine's listener needs no login, whatever Host it names.
    for host in ("127.0.0.1:18081", "localhost", "iirp.example.ts.net"):
        assert not refused(TestClient(app).get("/api/v1/access", headers={"Host": host})), host


def test_without_owner_logins_the_proxy_listener_is_refused(monkeypatch, proxy_listener):
    monkeypatch.setattr(settings(), "owner_logins", "")
    assert refused(proxy_client().get("/api/v1/access", headers={HEADER: OWNER}))
    assert not refused(TestClient(app).get("/api/v1/access"))


def test_a_page_started_otherwise_has_no_proxy_listener_on_any_port(owners):
    # The e2e server, say, on 18082: its requests are this machine's.
    assert getattr(app.state, "proxy_port", None) is None
    assert not refused(proxy_client().get("/api/v1/access"))


def test_the_page_listens_for_this_machine_and_for_the_proxy(monkeypatch):
    from iirp.api import serve

    monkeypatch.setattr(app.state, "proxy_port", None, raising=False)
    ports, ran = [], []
    monkeypatch.setattr(serve, "listener", lambda port: ports.append(port) or port)
    monkeypatch.setattr(serve.uvicorn.Server, "run", lambda _server, sockets: ran.append(sockets))
    serve.main()
    assert ports == [serve.LOCAL_PORT, PROXY_PORT] == [18081, 18082]
    assert ran == [ports] and app.state.proxy_port == PROXY_PORT
