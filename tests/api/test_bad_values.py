"""Values no page sends (a cut link, a hand-typed address) are refused as such, not answered
as a server error or as a database that is down."""

import pytest
from fastapi.testclient import TestClient

from tests.jobs.test_lifecycle import lifecycle_database

__all__ = ["lifecycle_database"]


@pytest.fixture
def client(lifecycle_database):  # noqa: F811
    from iirp.api.app import app

    return TestClient(app, headers={"X-IIRP-Client": "web"}, raise_server_exceptions=False)


def refused(response) -> tuple:
    return response.status_code, response.json()["detail"]["code"]


def test_a_search_past_its_limit_says_so(client):
    response = client.get("/api/v1/search", params={"q": "a" * 101})
    assert refused(response) == (422, "search.too_long")
    assert response.json()["detail"]["params"] == {"max": 100}
    assert client.get("/api/v1/search", params={"q": "a" * 100}).status_code == 200


@pytest.mark.parametrize("path, query", [
    # A NUL character, which PostgreSQL's text cannot hold.
    ("/api/v1/search", {"q": "\x00"}),
    ("/api/v1/transactions/%00", {}),
    # A window counted back from the calendar's first day.
    ("/api/v1/insider/windows", {"items": "DEMO|0001-01-01|1"}),
])
def test_a_value_the_database_or_the_calendar_cannot_take_is_refused(client, path, query):
    assert refused(client.get(path, params=query)) == (422, "http.value_invalid")


def test_refusals_a_route_does_not_answer_itself_keep_their_message(client, monkeypatch):
    from iirp.api import reads
    from iirp.messages import NotFoundError

    def missing(_q):
        raise NotFoundError("source.not_found")

    monkeypatch.setattr(reads, "search", missing)
    assert refused(client.get("/api/v1/search", params={"q": "a"})) == (404, "source.not_found")
