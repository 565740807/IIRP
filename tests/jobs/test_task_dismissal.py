"""Dismissed attention items move to history until their batch changes again."""
import threading
import time
import uuid
from datetime import datetime, timedelta

from iirp.db import session
from iirp.jobs import batch_views, batches, planner
from iirp.models import Batch, Preferences, RequestScope, now
from sqlalchemy import select, text, update

from tests.jobs.test_lifecycle import (  # noqa: F401
    clean_lifecycle,
    collection,
    lifecycle_client,
    lifecycle_database,
    seed_security,
)


def seed(*statuses, age=timedelta(hours=1)):
    stamp = now() - age
    with session() as s, s.begin():
        for index, status in enumerate(statuses):
            s.add(Batch(id=f"attention-{index}", request_id=f"attention-{index}",
                        scope_key=f"attention-{index}", kind="market_history", title=status,
                        params={"purpose": "monthly", "tickers": ["ORCL"]}, status=status,
                        created_at=stamp - timedelta(minutes=index), updated_at=stamp))
            s.add(RequestScope(batch_id=f"attention-{index}", symbol="ORCL", status=status,
                               wait_reason="market.identity_incomplete"))


def seen(batch_id):
    with session() as s:
        batch = s.get(Batch, batch_id)
        return {"batch_id": batch.id, "updated_at": batch.updated_at}


def attention(view="personal"):
    return [row["id"] for row in batch_views.list_batches("attention", view=view)["items"]]


def change(batch_id, status):
    """What a worker or a retry does: a new state moves updated_at."""
    with session() as s, s.begin():
        s.execute(update(Batch).where(Batch.id == batch_id).values(status=status, updated_at=now()))


def waits_for(pid, timeout=10):
    """Whether another backend queues on a lock held by backend ``pid`` within ``timeout``."""
    deadline = time.monotonic() + timeout
    with session() as s:
        while time.monotonic() < deadline:
            if s.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted"
                             " AND :pid = ANY(pg_blocking_pids(pid))"), {"pid": pid}):
                return True
            time.sleep(0.005)
    return False


def test_dismissal_moves_one_item_to_history_and_keeps_the_batch():
    seed("FAILED", "PARTIAL")
    before = batch_views.list_batches("attention", view="personal")
    assert before["counts"]["attention"] == 2 and before["counts"]["history"] == 0
    with session() as s:
        original = s.get(Batch, "attention-0")
    assert batches.dismiss_batches([seen("attention-0")]) == {"dismissed": 1}
    after = batch_views.list_batches("attention", view="personal")
    assert [row["id"] for row in after["items"]] == ["attention-1"]
    assert after["counts"]["attention"] == 1 and after["counts"]["history"] == 1
    history = batch_views.list_batches("history", view="personal")["items"]
    assert [(row["id"], row["dismissed"]) for row in history] == [("attention-0", True)]
    assert not after["items"][0]["dismissed"]
    # Nothing is cancelled, deleted or rewritten on the batch or its scopes.
    with session() as s:
        batch = s.get(Batch, "attention-0")
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == "attention-0"))
        assert (batch.status, batch.params, batch.updated_at, batch.requested_action,
                batch.control_version) == (original.status, original.params, original.updated_at,
                                           original.requested_action, original.control_version)
        assert (scope.status, scope.wait_reason) == ("FAILED", "market.identity_incomplete")
    assert attention(view="all") == ["attention-1"]


def test_dismiss_all_through_the_api(lifecycle_client):  # noqa: F811
    seed("FAILED", "PARTIAL", "PAUSED")
    items = batch_views.list_batches("attention", view="personal")["items"]
    body = {"items": [{"batch_id": row["id"], "updated_at": row["updated_at"].isoformat()}
                      for row in items]}
    response = lifecycle_client.post("/api/v1/batches/dismissals", json=body)
    assert response.status_code == 200 and response.json() == {"dismissed": 3}
    listed = lifecycle_client.get("/api/v1/batches", params={"category": "attention",
                                                             "view": "personal"}).json()
    assert listed["items"] == [] and listed["counts"]["attention"] == 0
    assert listed["counts"]["history"] == 3
    # A reader's view needs the change it saw, with its time zone.
    for invalid in ({"items": []}, {"items": [{"batch_id": "attention-0",
                                                "updated_at": "2026-10-27T10:00:00"}]}):
        assert lifecycle_client.post("/api/v1/batches/dismissals", json=invalid).status_code == 422


def test_new_activity_brings_a_dismissed_item_back():
    seed("FAILED", "PARTIAL")
    batches.dismiss_batches([seen("attention-0"), seen("attention-1")])
    assert attention() == []
    # A retry runs it again, then it fails again: it needs attention in its new state.
    change("attention-0", "RUNNING")
    assert attention() == []
    change("attention-0", "PARTIAL")
    rows = batch_views.list_batches("attention", view="personal")["items"]
    assert [(row["id"], row["status"], row["dismissed"]) for row in rows] == [
        ("attention-0", "PARTIAL", False)]
    # A dismissal made from an older view does not hide the newer state.
    stale = {"batch_id": "attention-0", "updated_at": now() - timedelta(hours=2)}
    assert batches.dismiss_batches([stale]) == {"dismissed": 0}
    assert attention() == ["attention-0"]
    batches.dismiss_batches([seen("attention-0")])
    assert attention() == []


def test_marks_keep_only_items_they_still_hide():
    seed("FAILED", "PARTIAL")
    batches.dismiss_batches([seen("attention-0"), seen("attention-1")])
    change("attention-1", "FAILED")
    batches.dismiss_batches([seen("attention-0"), {"batch_id": "missing", "updated_at": now()}])
    with session() as s:
        marks = s.get(Preferences, 1).values["dismissed_tasks"]
    assert set(marks) == {"attention-0"}


def test_week_old_items_are_history_without_a_mark():
    seed("FAILED", age=timedelta(days=8))
    assert attention() == []
    assert batches.dismiss_batches([seen("attention-0")]) == {"dismissed": 0}
    with session() as s:
        assert s.get(Preferences, 1).values["dismissed_tasks"] == {}


def test_dismissal_does_not_wait_for_or_overwrite_concurrent_writers():
    seed("FAILED")
    mark = seen("attention-0")
    done = threading.Event()
    with session() as worker, worker.begin():
        # A worker holds the batch row and rewrites it while the reader dismisses it.
        batch = worker.get(Batch, "attention-0", with_for_update=True)
        batch.params = {**batch.params, "checkpoint": "worker"}
        batch.status, batch.updated_at = "PARTIAL", now()
        worker.flush()
        thread = threading.Thread(target=lambda: (batches.dismiss_batches([mark]), done.set()))
        thread.start()
        assert done.wait(10), "dismissal waited for the batch row lock"
    thread.join()
    with session() as s:
        batch = s.get(Batch, "attention-0")
        assert (batch.status, batch.params["checkpoint"]) == ("PARTIAL", "worker")
    # The worker's change is newer than what the reader saw, so the item stays visible.
    assert attention() == ["attention-0"]

    # Settings writers lock the preferences row; the dismissal merges after them.
    mark, result = seen("attention-0"), {}
    with session() as settings, settings.begin():
        writer = settings.scalar(text("SELECT pg_backend_pid()"))
        row = settings.get(Preferences, 1, with_for_update=True)
        row.values = {**row.values, "display": {"colors": "synthetic"}}
        thread = threading.Thread(target=lambda: result.update(batches.dismiss_batches([mark])))
        thread.start()
        # Write as soon as it queues on the row lock: it waits at most the session's lock_timeout.
        assert waits_for(writer), "dismissal did not queue on the preferences row lock"
        settings.flush()
    thread.join(10)
    assert result == {"dismissed": 1}
    with session() as s:
        values = s.get(Preferences, 1).values
    assert values["display"] == {"colors": "synthetic"}
    # The first dismissal left an older mark for the same batch; this one replaced it.
    seen_at = datetime.fromisoformat(values["dismissed_tasks"]["attention-0"])
    assert seen_at == mark["updated_at"]
    assert attention() == []


def test_stale_dismissal_does_not_undo_a_newer_one():
    seed("FAILED")
    stale = seen("attention-0")
    change("attention-0", "PARTIAL")
    fresh = seen("attention-0")
    assert batches.dismiss_batches([fresh]) == {"dismissed": 1}
    assert attention() == []
    # A second tab still showing the older state dismisses it again; the later mark stays.
    assert batches.dismiss_batches([stale]) == {"dismissed": 1}
    assert attention() == []


def test_asking_again_for_paused_work_brings_the_batch_back():
    seed_security()
    params = collection()
    identifier = batches.create_collection(params)["batch_id"]
    planner.plan_tick()
    batches.control_batch(identifier, "pause")
    assert attention() == [identifier]
    batches.dismiss_batches([seen(identifier)])
    assert attention() == []
    with session() as s:
        before = s.get(Batch, identifier)
    again = batches.create_collection({**params, "request_id": str(uuid.uuid4())})
    assert again["batch_id"] == identifier and again["reused"]
    # Only the mark goes; the paused batch row, its time and its grouping key stay as they were.
    with session() as s:
        after = s.get(Batch, identifier)
        assert identifier not in s.get(Preferences, 1).values["dismissed_tasks"]
    assert (after.status, after.updated_at, after.scope_key, after.control_version) == (
        "PAUSED", before.updated_at, before.scope_key, before.control_version)
    assert attention() == [identifier]
