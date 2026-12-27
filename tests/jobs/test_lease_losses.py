"""A long step keeps its job's lease; a job that keeps losing it at the same point stops."""
import threading
import time
from datetime import timedelta

from iirp.api import health
from iirp.db import session
from iirp.jobs import queue
from iirp.jobs.queue import claim, control, create_job, fenced, renewing
from iirp.messages import decode
from iirp.models import Job, now
from sqlalchemy import update

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

KIND = "fixture_check"


def claimed():
    create_job(KIND, {})
    return claim({KIND})


def expire(job):
    with session() as s, s.begin():
        s.execute(update(Job).where(Job.id == job.id)
                  .values(lease_until=now() - timedelta(seconds=1)))


def reload(job):
    with session() as s:
        return s.get(Job, job.id)


def test_a_step_longer_than_the_lease_keeps_it(monkeypatch, clean_lifecycle):  # noqa: F811
    monkeypatch.setattr(queue, "RENEW_SECONDS", 0.1)
    job = claimed()
    renewed = []
    original = queue.fenced

    def recording(job, **kwargs):
        found = original(job, **kwargs)
        renewed.append((time.monotonic(), found))
        return found

    monkeypatch.setattr(queue, "fenced", recording)

    def work():
        # Without a renewal the lease would end in the middle of this step.
        with session() as s, s.begin():
            s.execute(update(Job).where(Job.id == job.id)
                      .values(lease_until=now() + timedelta(seconds=0.3)))
        time.sleep(1.0)
        return "done"

    started = time.monotonic()
    assert renewing(job, work) == "done"
    assert renewed and all(found for _, found in renewed)
    stamps = [started, *(at for at, _ in renewed)]
    assert max(b - a for a, b in zip(stamps, stamps[1:])) < 0.3
    # Claimed once and still held: the step's write commits.
    assert fenced(job, status="SUCCEEDED")
    assert (reload(job).status, reload(job).attempts) == ("SUCCEEDED", 1)


def test_a_step_returns_none_once_its_lease_is_lost_and_waits_for_the_work(
        monkeypatch, clean_lifecycle):  # noqa: F811
    monkeypatch.setattr(queue, "RENEW_SECONDS", 0.05)
    job = claimed()
    finished = threading.Event()

    def work():
        expire(job)
        time.sleep(0.3)
        finished.set()
        return "late"

    assert renewing(job, work) is None
    assert finished.is_set()
    assert not fenced(job, status="SUCCEEDED")


def test_a_job_losing_its_lease_at_the_same_point_fails_and_warns(
        clean_lifecycle, caplog):  # noqa: F811
    job = claimed()
    for attempt in range(1, queue.LEASE_LOSSES):
        expire(job)
        job = claim({KIND})
        assert (job.status, job.attempts) == ("RUNNING", attempt + 1)
        assert job.checkpoint[queue.LEASE_LOST]["count"] == attempt
    expire(job)
    assert claim({KIND}) is None
    failed = reload(job)
    assert (failed.status, failed.lease_token) == ("FAILED", None)
    assert failed.finished_at is not None
    assert decode(failed.error) == {"code": "job.lease_lost",
                                    "params": {"count": queue.LEASE_LOSSES}}
    # Each loss is in the log with its count.
    lost = [r.getMessage() for r in caplog.records if r.getMessage().startswith("job lease lost")]
    assert [m.rsplit("in_a_row=", 1)[1] for m in lost] == ["1", "2", "3"]
    with session() as s:
        groups = health._failed(s, now())
    assert [group["key"].split(":")[0] for group in groups] == [f"failed|{KIND}|job.lease_lost"]
    assert groups[0]["severity"] == "warning"
    # A retry starts the count again.
    control(job.id, "retry")
    job = claim({KIND})
    assert queue.LEASE_LOST not in job.checkpoint
    expire(job)
    assert claim({KIND}).status == "RUNNING"


def test_progress_between_losses_never_stops_a_job(clean_lifecycle):  # noqa: F811
    job = claimed()
    # A job that ends its attempt on its own (here: waits) starts the count again.
    expire(job)
    job = claim({KIND})
    assert job.checkpoint[queue.LEASE_LOST]["count"] == 1
    assert fenced(job, status="RETRY_WAIT", retry_seconds=0)
    assert queue.LEASE_LOST not in reload(job).checkpoint
    job = claim({KIND})
    for step in range(1, 2 * queue.LEASE_LOSSES + 1):
        # Each attempt moves on: a done count, or the checkpoint alone.
        if step % 2:
            assert fenced(job, done=step)
        else:
            assert fenced(job, checkpoint={"step": step})
        expire(job)
        job = claim({KIND})
        assert job.status == "RUNNING"
        assert job.checkpoint[queue.LEASE_LOST]["count"] == 1
    # The same checkpoint written again is not progress.
    for _ in range(queue.LEASE_LOSSES - 1):
        assert fenced(job, checkpoint=dict(job.checkpoint))
        expire(job)
        job = claim({KIND}) or reload(job)
    assert reload(job).status == "FAILED"


def test_pause_and_cancel_of_an_expired_lease_are_not_counted(clean_lifecycle):  # noqa: F811
    job = claimed()
    for _ in range(queue.LEASE_LOSSES):
        control(job.id, "pause")
        expire(job)
        assert claim({KIND}) is None
        assert reload(job).status == "PAUSED"
        control(job.id, "resume")
        job = claim({KIND})
        assert job.status == "RUNNING"
    assert queue.LEASE_LOST not in job.checkpoint
    control(job.id, "cancel")
    expire(job)
    assert claim({KIND}) is None
    assert reload(job).status == "CANCELLED"


def size_job():
    with session() as s, s.begin():
        s.add(Job(kind="company_size", title="synthetic", idempotency_key="5" * 64,
                  trigger="automatic", target={"fetch": False, "day": "2026-12-21"}))
    return claim({"company_size"})


def test_reading_every_series_before_the_request_keeps_the_lease(monkeypatch, clean_lifecycle):  # noqa: F811
    """The company size run reads every series' last bars first; from a cold disk that outlasts
    the lease, and the run then did it all again."""
    from iirp.jobs import handlers

    monkeypatch.setattr(queue, "RENEW_SECONDS", 0.1)
    job = size_job()

    def slow(_job):
        with session() as s, s.begin():
            s.execute(update(Job).where(Job.id == job.id)
                      .values(lease_until=now() + timedelta(seconds=0.4)))
        time.sleep(1.2)
        return {"prices": []}

    monkeypatch.setattr(handlers, "prepare_target", slow)
    handlers.execute_business(job)
    done = reload(job)
    assert (done.status, done.attempts, done.error) == ("SUCCEEDED", 1, None)


def test_a_pause_asked_while_the_series_are_read_takes_effect(monkeypatch, clean_lifecycle):  # noqa: F811
    from iirp.jobs import handlers

    monkeypatch.setattr(queue, "RENEW_SECONDS", 0.1)
    job = size_job()

    def asked(_job):
        control(job.id, "pause")
        time.sleep(0.4)
        return {"prices": []}

    monkeypatch.setattr(handlers, "prepare_target", asked)
    handlers.execute_business(job)
    paused = reload(job)
    assert (paused.status, paused.lease_token) == ("PAUSED", None)


def test_a_successor_waits_for_a_lease_whatever_was_asked_of_its_job(clean_lifecycle):  # noqa: F811
    """The check at worker start reads only the states a leased job can be in."""
    from iirp.jobs.ownership import previous_leases_drained

    assert previous_leases_drained()
    job = claimed()
    assert reload(job).status in queue.LEASED and not previous_leases_drained()
    control(job.id, "pause")
    assert reload(job).status in queue.LEASED and not previous_leases_drained()
    control(job.id, "cancel")
    assert reload(job).status in queue.LEASED and not previous_leases_drained()
    expire(job)
    assert previous_leases_drained()
