"""A user's pause, cancel, resume and retry of a large batch, slice by slice (isolated DB)."""
import uuid

import pytest
from iirp.db import engine, session
from iirp.jobs import batch_control, batch_views, batches, planner
from iirp.models import Batch, BatchJob, Job, RequestScope, now
from sqlalchemy import event, func, select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401


@pytest.fixture(autouse=True)
def small_slices(monkeypatch):
    monkeypatch.setattr(batch_control, "SLICE", 3)


@pytest.fixture
def interrupted(monkeypatch):
    """The request stops after its first transaction, as a process that ends there."""
    monkeypatch.setattr(batch_control, "REQUEST_SECONDS", 0.0)


def make(scopes=8, jobs=1, *, status="RUNNING", job_status="QUEUED"):
    """A batch of ``scopes`` scopes with ``jobs`` jobs each."""
    with session() as s, s.begin():
        batch = Batch(request_id=str(uuid.uuid4()), scope_key="k", kind="market_history",
                      title="Synthetic", params={"long_prices": True}, trigger="automatic",
                      status=status)
        s.add(batch)
        s.flush()
        for index in range(scopes):
            scope = RequestScope(batch_id=batch.id, symbol=f"S{index:03}",
                                 status="RUNNING" if status == "RUNNING" else "FAILED")
            s.add(scope)
            s.flush()
            for _ in range(jobs):
                add(s, scope, job_status)
        return batch.id


def add(s, scope, status="QUEUED"):
    job = Job(kind="market_long_history", title="Synthetic", idempotency_key=str(uuid.uuid4()),
              status=status, priority=60)
    s.add(job)
    s.flush()
    s.add(BatchJob(scope_id=scope.id, job_id=job.id, active=True))
    return job


def state(batch_id):
    """The batch, and how many of its scopes, jobs and links are in each state."""
    with session() as s:
        batch = s.get(Batch, batch_id)
        scopes = select(RequestScope.id).where(RequestScope.batch_id == batch_id)
        linked = select(BatchJob.job_id).where(BatchJob.scope_id.in_(scopes))
        return (batch.status, batch.requested_action,
                dict(s.execute(select(RequestScope.status, func.count()).where(
                    RequestScope.batch_id == batch_id).group_by(RequestScope.status)).all()),
                dict(s.execute(select(Job.status, func.count()).where(Job.id.in_(linked))
                               .group_by(Job.status)).all()),
                s.scalar(select(func.count()).select_from(BatchJob).where(
                    BatchJob.scope_id.in_(scopes), BatchJob.active.is_(True))))


@pytest.mark.parametrize("scopes,jobs", [(8, 1), (1, 8), (3, 3), (7, 0)])
@pytest.mark.parametrize("cut", [False, True])
def test_a_large_batch_pauses_resumes_and_cancels_whole(monkeypatch, scopes, jobs, cut):
    batch_id, total = make(scopes, jobs), scopes * jobs
    if cut:
        monkeypatch.setattr(batch_control, "REQUEST_SECONDS", 0.0)
        monkeypatch.setattr(planner, "ROUND_SECONDS", 0.0)
    # Planning the resumed scopes is not this test's concern.
    monkeypatch.setattr(planner, "_plan_scope", lambda s, scope, batch, *capacities: None)

    def ask(action, passing, settled):
        answer = batches.control_batch(batch_id, action)["batch"]
        assert answer["status"] == (passing if cut else settled)
        for _ in range(6 if cut else 0):
            planner.plan_tick()

    def counted(status, active):
        return ({status: scopes}, {status: total} if total else {}, active)

    ask("pause", "PAUSE_REQUESTED", "PAUSED")
    assert state(batch_id) == ("PAUSED", "pause", *counted("PAUSED", 0))
    ask("resume", "QUEUED", "QUEUED")
    status, action, *rest = state(batch_id)
    assert action is None and status in ("QUEUED", "RUNNING")
    assert rest == list(counted("QUEUED", total))
    ask("cancel", "CANCEL_REQUESTED", "CANCELLED")
    assert state(batch_id) == ("CANCELLED", "cancel", *counted("CANCELLED", 0))


def test_a_retry_queues_every_failed_job_again(interrupted):
    batch_id = make(8, status="FAILED", job_status="FAILED")
    answer = batches.control_batch(batch_id, "retry_failed")["batch"]
    # Part way through the batch waits, and is neither planned nor failed.
    assert answer["status"] == "QUEUED" and answer["requested_action"] == "retry_failed"
    assert state(batch_id)[3] == {"QUEUED": 3, "FAILED": 5}
    planner.plan_tick()
    assert state(batch_id) == ("QUEUED", None, {"QUEUED": 8}, {"QUEUED": 8}, 8)


def test_a_later_request_replaces_one_part_way_through(interrupted):
    batch_id = make(8)
    batches.control_batch(batch_id, "pause")
    assert state(batch_id)[3] == {"PAUSED": 3, "QUEUED": 5}
    batches.control_batch(batch_id, "cancel")
    planner.plan_tick()
    assert state(batch_id) == ("CANCELLED", "cancel", {"CANCELLED": 8}, {"CANCELLED": 8}, 0)


def test_a_job_held_in_a_later_slice_leaves_the_rest_to_planning():
    batch_id = make(8)
    with session() as s:
        last = s.scalars(select(RequestScope.id).where(RequestScope.batch_id == batch_id)
                         .order_by(RequestScope.id)).all()[-1]
        held = s.scalar(select(BatchJob.job_id).where(BatchJob.scope_id == last))
    with session() as holder, holder.begin():
        holder.get(Job, held, with_for_update=True)
        # The request is saved, so it answers with the batch still pausing instead of an error.
        assert batches.control_batch(batch_id, "pause")["batch"]["status"] == "PAUSE_REQUESTED"
        planner.plan_tick()  # Still held: nothing is lost, and nothing reads as done.
        assert state(batch_id)[:2] == ("PAUSE_REQUESTED", "pause")
        assert state(batch_id)[3] == {"PAUSED": 6, "QUEUED": 2}
    planner.plan_tick()
    assert state(batch_id) == ("PAUSED", "pause", {"PAUSED": 8}, {"PAUSED": 8}, 0)


def test_a_running_job_in_a_later_slice_keeps_the_batch_pausing():
    from datetime import timedelta

    batch_id = make(1, 8)
    with session() as s, s.begin():
        job = s.get(Job, s.scalars(select(BatchJob.job_id).order_by(BatchJob.job_id)).all()[-1])
        job.status, job.lease_token = "RUNNING", str(uuid.uuid4())
        job.lease_until = now() + timedelta(minutes=1)
        job_id = job.id
    batches.control_batch(batch_id, "pause")
    planner.plan_tick()
    expected = ("PAUSE_REQUESTED", "pause", {"PAUSE_REQUESTED": 1},
                {"PAUSED": 7, "PAUSE_REQUESTED": 1}, 0)
    assert state(batch_id) == expected
    with session() as s, s.begin():
        job = s.get(Job, job_id)
        assert job.control_version == 1  # The planner's own pass does not ask again.
        job.status, job.lease_token, job.lease_until = "PAUSED", None, None
    planner.plan_tick()
    assert state(batch_id) == ("PAUSED", "pause", {"PAUSED": 1}, {"PAUSED": 8}, 0)


def test_a_slice_keeps_jobs_another_batch_still_wants():
    batch_id, other = make(8), make(1, 0)
    with session() as s, s.begin():
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == other))
        shared = s.scalars(select(BatchJob.job_id)).all()[-1]
        s.add(BatchJob(scope_id=scope.id, job_id=shared, active=True))
    batches.control_batch(batch_id, "cancel")
    assert state(batch_id)[3] == {"CANCELLED": 7, "QUEUED": 1}
    with session() as s:
        assert s.get(Job, shared).status == "QUEUED" and s.get(Job, shared).requested_action is None


def test_a_batchs_detail_reads_its_jobs_in_pages(monkeypatch):
    monkeypatch.setattr(batch_views, "LINKS", 4)
    batch_id = make(5, 2)
    with session() as s, s.begin():
        links = s.scalars(select(BatchJob).order_by(BatchJob.scope_id, BatchJob.job_id)).all()
        s.get(Job, links[0].job_id).status = "SUCCEEDED"
        first = links[0].scope_id
    statements = []

    def record(conn, cursor, statement, *_):
        statements.append(statement)

    event.listen(engine(), "before_cursor_execute", record)
    try:
        items = batch_views.get_batch(batch_id)["batch"]["items"]
    finally:
        event.remove(engine(), "before_cursor_execute", record)
    assert [item["symbol"] for item in items] == [f"S{index:03}" for index in range(5)]
    assert {item["id"]: (item["jobs_done"], item["jobs_total"]) for item in items} == {
        item["id"]: (int(item["id"] == first), 2) for item in items}
    # Ten links in pages of four, two reads a page, whatever the number of scopes.
    assert len([text for text in statements if "batch_job" in text or "FROM job" in text]) <= 7
