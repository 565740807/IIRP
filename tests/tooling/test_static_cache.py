"""Hashed static assets can stay cached while the shell and API remain fresh."""

import os

from fastapi import FastAPI
from fastapi.responses import Response
from fastapi.testclient import TestClient
from iirp.api.app import same_origin


def test_only_successful_assets_receive_long_term_cache_headers():
    application = FastAPI()
    application.middleware("http")(same_origin)

    @application.get("/assets/example-deadbeef.js")
    def asset():
        return Response("example", media_type="application/javascript")

    @application.get("/assets/missing.js", status_code=404)
    def missing():
        return Response(status_code=404)

    @application.get("/")
    def shell():
        return Response("shell", headers={"Cache-Control": "no-cache"})

    @application.get("/api/example")
    def api():
        return Response("data")

    client = TestClient(application)
    asset_response = client.get("/assets/example-deadbeef.js")
    assert asset_response.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert "cache-control" not in client.get("/assets/missing.js").headers
    assert client.get("/").headers["cache-control"] == "no-cache"
    assert client.get("/api/example").headers["cache-control"] == "no-store"


def test_api_answers_name_the_current_frontend_build(tmp_path, monkeypatch):
    import iirp.api.app as web

    application = FastAPI()
    application.middleware("http")(same_origin)

    @application.get("/api/example")
    def api():
        return Response("data")

    @application.get("/")
    def shell():
        return Response("shell")

    monkeypatch.setattr(web, "DIST", tmp_path)
    monkeypatch.setattr(web, "_build", (-1.0, None))
    client = TestClient(application)
    assert "x-iirp-build" not in client.get("/api/example").headers
    manifest = tmp_path / ".vite/manifest.json"
    manifest.parent.mkdir()
    manifest.write_text('{"index.html": {"file": "assets/index-aaaa1111.js"}}')
    assert client.get("/api/example").headers["x-iirp-build"] == "assets/index-aaaa1111.js"
    assert "x-iirp-build" not in client.get("/").headers
    # A rebuilt frontend is picked up without restarting the server.
    manifest.write_text('{"index.html": {"file": "assets/index-bbbb2222.js"}}')
    stat = manifest.stat()
    os.utime(manifest, (stat.st_atime, stat.st_mtime + 5))
    assert client.get("/api/example").headers["x-iirp-build"] == "assets/index-bbbb2222.js"
    manifest.write_text("not json")
    os.utime(manifest, (stat.st_atime, stat.st_mtime + 10))
    assert "x-iirp-build" not in client.get("/api/example").headers
