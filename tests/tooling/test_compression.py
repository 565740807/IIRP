"""Responses are gzip-compressed when the browser accepts it and the body is large enough."""

from fastapi.testclient import TestClient
from iirp.api.app import app


def test_large_responses_are_compressed_for_clients_that_accept_gzip():
    client = TestClient(app)
    compressed = client.get("/openapi.json", headers={"Accept-Encoding": "gzip"})
    assert compressed.headers["content-encoding"] == "gzip"
    assert "accept-encoding" in compressed.headers["vary"].lower()
    raw = client.get("/openapi.json", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in raw.headers
    assert compressed.json() == raw.json()
    assert int(compressed.headers["content-length"]) < len(raw.content) / 4


def test_small_responses_stay_uncompressed():
    response = TestClient(app).get("/health/live", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert len(response.content) < 1024
    assert "content-encoding" not in response.headers
