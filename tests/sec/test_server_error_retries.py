"""A filing document that failed on SEC server errors is fetched again later the same day."""
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from iirp.api.health import _failed
from iirp.db import session
from iirp.jobs import operations
from iirp.jobs.handlers import execute_business
from iirp.jobs.queue import claim
from iirp.models import Job, SourceBudget, now
from iirp.sec import retries
from iirp.sec.fetch import run_sec_operation
from iirp.sec.retries import RETRY_AFTER, retry_server_errors
from sqlalchemy import select, update

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401
from tests.sec.test_sec_sources import ACCESSION, SUBMISSION_URL, submission

TARGET = {"accession": ACCESSION, "submission_url": SUBMISSION_URL}


def answering(status=None, error=None):
    """A source unit whose SEC fetch answers ``status``, raises ``error`` or serves the filing."""
    requests = []

    def fetch(url):
        requests.append(url)
        if error:
            raise error
        if status:
            request = httpx.Request("GET", url)
            raise httpx.HTTPStatusError("synthetic", request=request,
                                        response=httpx.Response(status, request=request))
        return submission()

    def operation(kind, target):
        return run_sec_operation(kind, target, fetch=fetch)

    def run(kind, target, checkpoint):
        original = operations.operation
        operations.operation = operation
        try:
            return operations.run_request({"kind": kind, "target": target})
        finally:
            operations.operation = original
    return SimpleNamespace(run=run, requests=requests)


def document():
    with session() as s, s.begin():
        s.add(Job(kind="sec_document", title="synthetic", target=TARGET,
                  idempotency_key="synthetic-document", priority=0))


def attempt(runner):
    with session() as s, s.begin():
        s.get(Job, identifier()).available_at = now()
        budget = s.get(SourceBudget, "sec")
        if budget:
            budget.next_allowed_at = now()
    job = claim({"sec_document"})
    assert job is not None
    execute_business(job, runner=runner)
    with session() as s:
        return s.get(Job, job.id)


def identifier():
    with session() as s:
        return s.query(Job.id).filter(Job.kind == "sec_document").scalar()


def fail_three_times(runner):
    for _ in range(3):
        job = attempt(runner)
    assert job.status == "FAILED"
    return job


def failed_ago(delay):
    """Move the failure ``delay`` into the past and run the retry step."""
    with session() as s, s.begin():
        job = s.get(Job, identifier())
        job.finished_at = now() - delay
    with session() as s, s.begin():
        retry_server_errors(s, now())
    with session() as s:
        return s.get(Job, identifier())


@pytest.mark.parametrize("failure", [{"status": 503}, {"error": httpx.ReadTimeout("synthetic")},
                                     {"error": httpx.ConnectError("synthetic")}])
def test_server_error_failure_is_retried_later_and_succeeds(failure):
    document()
    down = answering(**failure)
    job = fail_three_times(down)
    assert job.checkpoint[retries.SERVER_ERROR] is True and len(down.requests) == 3
    with session() as s:
        assert [group["count"] for group in _failed(s, now())] == [1]
    # Not before the first wait has passed.
    assert failed_ago(RETRY_AFTER[0] - timedelta(minutes=1)).status == "FAILED"
    job = failed_ago(RETRY_AFTER[0] + timedelta(minutes=1))
    assert job.status == "QUEUED" and job.attempts == 0 and job.error is None
    assert job.finished_at is None and len(job.checkpoint[retries.RETRIES]) == 1
    job = attempt(answering())
    assert job.status == "SUCCEEDED"
    # The data page's health no longer lists the earlier failure.
    with session() as s:
        assert _failed(s, now()) == []


def test_missing_document_is_not_retried():
    document()
    # 404 has its own answer (filing unavailable); 400 fails the job as a client error.
    runner = answering(status=400)
    job = fail_three_times(runner)
    assert job.checkpoint[retries.SERVER_ERROR] is False
    assert failed_ago(timedelta(hours=12)).status == "FAILED"


def test_retries_stop_after_the_limit():
    document()
    down = answering(status=502)
    fail_three_times(down)
    for wait in RETRY_AFTER:
        assert failed_ago(wait + timedelta(minutes=1)).status == "QUEUED"
        fail_three_times(down)
    assert len(down.requests) == 3 * (len(RETRY_AFTER) + 1)
    job = failed_ago(timedelta(hours=12))
    assert job.status == "FAILED" and len(job.checkpoint[retries.RETRIES]) == len(RETRY_AFTER)
    # Failures older than the window are left for a manual retry.
    with session() as s, s.begin():
        s.get(Job, identifier()).checkpoint = {retries.SERVER_ERROR: True}
    assert failed_ago(retries.RETRY_WINDOW + timedelta(minutes=1)).status == "FAILED"


def test_an_outage_s_documents_come_back_a_few_at_a_time_and_leave_room_for_other_jobs():
    from iirp.jobs.queue import enqueue

    ago = now() - RETRY_AFTER[0]
    with session() as s, s.begin():
        s.add_all(Job(kind="sec_document", title="synthetic", target={"accession": str(number)},
                      idempotency_key=f"outage-{number:03d}", status="FAILED", attempts=3,
                      checkpoint={retries.SERVER_ERROR: True},
                      finished_at=ago - timedelta(minutes=200 - number)) for number in range(120))
        s.add_all(Job(kind="sec_document", title="synthetic", target={"accession": f"new{number}"},
                      idempotency_key=f"new-{number}") for number in range(2))

    def queued():
        with session() as s:
            return sorted(s.scalars(select(Job.idempotency_key).where(
                Job.status == "QUEUED", Job.idempotency_key.like("outage-%"))))

    with session() as s, s.begin():
        retry_server_errors(s, now())
        # The queue every job shares still takes other jobs.
        enqueue(s, "fixture_check", {}, "automatic")
    first = queued()
    assert first == [f"outage-{number:03d}" for number in range(retries.PLACES - 2)]
    with session() as s, s.begin():
        retry_server_errors(s, now())
    assert queued() == first
    # As documents finish, the next ones come back.
    with session() as s, s.begin():
        s.execute(update(Job).where(Job.idempotency_key.in_(first[:10])).values(
            status="SUCCEEDED", finished_at=now()))
        retry_server_errors(s, now())
    assert len(queued()) == retries.PLACES - 2 and "outage-039" in queued()


def test_sec_schedule_runs_the_retry_step(monkeypatch):
    from iirp.jobs import schedule
    from iirp.jobs.batches import defaults
    from iirp.models import CollectionStrategy

    calls = []
    monkeypatch.setattr(retries, "retry_server_errors", lambda s, current: calls.append(current))
    with session() as s, s.begin():
        defaults(s)
        policy = s.get(CollectionStrategy, "sec")
        current = now()
        schedule._sec_schedule(s, policy, current, "retry-step")
    assert calls == [current]
