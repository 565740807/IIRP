"""A company's checkup as the stock page reads it (iirp.checkup.api).

Uses a disposable iirp_v1_test_* database; the checkups are computed from the saved company
facts samples and synthetic prices (``tests.checkup.test_compute.world``).
"""

import json

from fastapi.testclient import TestClient
from iirp.api.app import app
from iirp.checkup import fetch
from iirp.checkup.models import CheckupFinancials
from iirp.db import session
from iirp.jobs.queue import claim

from tests.checkup.test_compute import APPLE, TODAY, world  # noqa: F401
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

EMPTY = {"symbol": None, "computed_at": None, "as_of": None, "sector": None,
         "sector_source": None, "member": False, "financial": False, "financials": None,
         "items": [], "below": 0, "judged": 0, "history": []}


def test_ready_pending_and_not_covered(world):  # noqa: F811
    client = TestClient(app)
    with session() as s, s.begin():
        fetch.sync(s, fetch.now())
    # Seen as covered, not computed yet.
    assert client.get(f"/api/v1/checkup/{APPLE}").json() == {
        **EMPTY, "issuer_id": APPLE, "state": "pending"}
    with session() as s, s.begin():
        fetch.schedule(s)
    fetch.run(claim({fetch.KIND}), lambda: False)
    body = client.get(f"/api/v1/checkup/{APPLE}").json()
    assert body["state"] == "ready" and body["symbol"] == "AAPL"
    assert body["as_of"] == str(TODAY) and len(body["items"]) == 9
    assert body["financials"]["status"] == "ok" and len(body["history"]) == 20
    assert client.get("/api/v1/checkup/0000000009").json() == {
        **EMPTY, "issuer_id": "0000000009", "state": "not_covered"}
    # A company no longer covered has no read due: it is not pending.
    with session() as s, s.begin():
        s.add(CheckupFinancials(issuer_id="0000000009", status="ok", values={},
                                attempted_at=fetch.now(), failures=0, due_at=None))
    assert client.get("/api/v1/checkup/0000000009").json()["state"] == "not_covered"
    assert client.get("/api/v1/checkup/AAPL").status_code == 422


def test_the_tabs_contract_matches_the_route():
    from iirp.checkup.openapi import SCHEMA, contract

    assert json.loads(SCHEMA.read_text()) == contract()
    assert not any("checkup" in path for path in app.openapi()["paths"])
