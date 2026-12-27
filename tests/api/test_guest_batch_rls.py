"""Row-level security on ``batch`` (migration ``0050_guest_requests``) and on the analyses
(``analysis_request``, ``analysis_result``, ``research_track``, migration
``0054_guest_analysis``) changes no guest read but the owner's own batches and analyses: every
guest route answers the same with it on and off, except that the owner's analyses, made in the
owner's batches, are not found.

The browser fixtures' synthetic data on the guest role, as in ``test_guest_smoke``; disposable
iirp_v1_test_* database.
"""

import os
from contextlib import contextmanager
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from freezegun import configure, freeze_time
from freezegun.config import settings as freeze_settings
from iirp.db import engine
from sqlalchemy import create_engine, text

from tests.api.test_guest_smoke import (
    LOOKUP_STATE,
    OWNER_ANALYSES,
    REQUEST_STATE,
    expected,
    requests_for,
    seeded,
)
from tests.jobs.test_lifecycle import lifecycle_database

# The guest database role is server-wide: files that use it run one after another.
pytestmark = pytest.mark.xdist_group("guest_role")

__all__ = ["lifecycle_database", "seeded"]

# Fields that tell the moment of reading, not the data: a reading session each read opens,
# times counted from now.
MOMENTS = {"observed_at", "generated_at", "now", "as_of", "server_time", "session_id",
           "target_session_id", "next_run_at"}
# The tables each case turns row-level security on and off for, and what their policies hide
# from guests in the fixtures: the owner's batches, the analyses made in them.
SECURED = {
    "batch": (("batch",), "SELECT count(*) FROM batch WHERE trigger <> 'automatic'"),
    "analyses": (("analysis_request", "analysis_result", "research_track"),
                 "SELECT count(*) FROM analysis_request r JOIN batch b ON b.id = r.batch_id"
                 " WHERE b.trigger <> 'automatic'"),
}


@pytest.fixture(scope="module", autouse=True)
def owner_url(lifecycle_database):
    """The module database as its owner, before ``seeded`` switches to the guest role."""
    return os.environ["IIRP_DATABASE_URL"]


def steady(answer):
    """An answer without the fields that change from one read to the next, nor values equal to
    the answer's own ``now`` (a time due by the moment of reading is given as that moment)."""
    def strip(value, moment):
        if isinstance(value, dict):
            return {key: strip(item, moment) for key, item in value.items() if key not in MOMENTS}
        if isinstance(value, list):
            return [strip(item, moment) for item in value]
        return "now" if moment is not None and value == moment else value
    try:
        found = answer.json()
    except ValueError:
        return answer.status_code, answer.text
    return answer.status_code, strip(found, found.get("now") if isinstance(found, dict) else None)


def first_difference(a, b, path=""):
    """Where two answers first differ: ``(path, a's value, b's value)``, or None."""
    if type(a) is not type(b) or not isinstance(a, (dict, list, tuple)):
        return None if a == b else (path, repr(a)[:200], repr(b)[:200])
    keys = sorted({*a, *b}) if isinstance(a, dict) else range(max(len(a), len(b)))
    for key in keys:
        def at(value):
            return value.get(key) if isinstance(value, dict) else (
                value[key] if key < len(value) else None)
        if found := first_difference(at(a), at(b), f"{path}/{key}"):
            return found
    return None


def answers(ids):
    from iirp.api.app import app

    # Without the start-up check, which refuses a role whose batches are not secured.
    client = TestClient(app, headers={"X-IIRP-Client": "web"}, raise_server_exceptions=False)
    planned, _ = requests_for(ids, client.get("/api/v1/feed").json())
    return {template: steady(client.request(method, path, params=query, json=body))
            for template, (method, path, query, body) in planned.items()
            if template not in (REQUEST_STATE, LOOKUP_STATE, "/{path:path}")}


@contextmanager
def one_moment(instant):
    """Every clock in the process held at ``instant``, the request threads' too. The two reads
    compared must see the same moment: a wall-clock boundary passing between them (the overnight
    hours starting at 20:00 Eastern, a scheduled job falling late) changes an answer whatever
    row-level security does."""
    from iirp.api.app import app

    app.openapi()  # FastAPI prepares lazy route adapters before datetime is frozen.
    previous = freeze_settings.default_ignore_list
    configure(default_ignore_list=[])
    try:
        with freeze_time(instant):
            yield
    finally:
        configure(default_ignore_list=previous)


def secure(url, enabled, case):
    """Turn row-level security on a case's tables on or off, as the owner; the rows it hides."""
    tables, hides = SECURED[case]
    owner = create_engine(url)
    try:
        with owner.begin() as connection:
            state = "ENABLE" if enabled else "DISABLE"
            for table in tables:
                connection.execute(text(f"ALTER TABLE {table} {state} ROW LEVEL SECURITY"))
            return connection.scalar(text(hides))
    finally:
        owner.dispose()


@pytest.mark.parametrize("case", SECURED)
def test_row_level_security_changes_no_guest_read(owner_url, seeded, case):
    assert engine().url.username == "iirp_guest"
    # The fixtures hold the owner's own batches and analyses, which guests do not see.
    assert secure(owner_url, True, case) > 0
    with one_moment(datetime.now(timezone.utc)):
        secured = answers(seeded)
        secure(owner_url, False, case)
        try:
            unsecured = answers(seeded)
        finally:
            secure(owner_url, True, case)
    differ = {template: (secured[template], unsecured[template]) for template in secured
              if secured[template] != unsecured[template]}
    hidden = {template for template, (answer, before) in differ.items()
              if answer[0] == 404 and before[0] == 200 and answer[1]["detail"]["code"]
              in ("analysis.not_found", "events.not_found")}
    # Optional features' routes that read the owner's analyses (answered 404 to guests, ``status``
    # in their fixtures) may be among them. With the batches hidden, the owner's analyses are
    # already not found whether or not the analyses' own policies hide them.
    declared = {template for template, status in expected(seeded).items() if status == 404}
    found = ({template for template in OWNER_ANALYSES if template in secured}
             if case == "batch" else set())
    assert hidden - declared == found
    left = {template: first_difference(*pair) for template, pair in differ.items()
            if template not in hidden}
    assert not left, "\n".join(f"{template}: {found}" for template, found in left.items())
