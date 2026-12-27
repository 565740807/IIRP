"""Unexpected operation errors name where they were raised and keep their traceback.

Network errors log one line; a unit that ends FAILED is also recorded by its source.
"""
import logging
from datetime import timedelta
from pathlib import Path

import httpx
from iirp import extensions
from iirp.config import settings
from iirp.db import session
from iirp.extensions import JobSpec
from iirp.jobs import batches, handlers, operations, planner
from iirp.jobs.queue import claim
from iirp.messages import decode, msg
from iirp.models import BatchJob, Job, RequestScope, SourceBudget, now
from sqlalchemy import select, text

from tests.jobs.test_lifecycle import clean_lifecycle, collection, lifecycle_database

__all__ = ["lifecycle_database", "clean_lifecycle"]

TESTS = Path(__file__).resolve().parents[1]


def compare(values):
    # The innermost frame is a generator expression; the location names its function.
    return any(value < 0 for value in values)


def failing(kind, target):
    return compare(["text"])


def test_unexpected_error_names_function_and_keeps_traceback(monkeypatch):
    monkeypatch.setattr(operations, "PACKAGE", TESTS)
    monkeypatch.setattr(operations, "operation", failing)
    output = operations.run_request({"kind": "synthetic", "target": {}})
    error = decode(output["error"])
    assert error["code"] == "source.operation_failed"
    assert error["params"]["error"] == "TypeError"
    assert error["params"]["where"].startswith("tests.jobs.test_operation_errors.compare:")
    assert "in compare" in output["traceback"] and "TypeError" in output["traceback"]


def test_expected_errors_keep_their_message_without_traceback(monkeypatch):
    def rejected(kind, target):
        raise operations.ProviderFailure(msg("source.no_result"))
    monkeypatch.setattr(operations, "operation", rejected)
    output = operations.run_request({"kind": "synthetic", "target": {}})
    assert output["error"] == msg("source.no_result") and "traceback" not in output


def test_worker_logs_child_traceback_and_job_error_names_location(monkeypatch, caplog):
    monkeypatch.setattr(operations, "PACKAGE", TESTS)
    monkeypatch.setattr(operations, "operation", failing)
    batches.create_collection(collection(tickers=["SYNTH"]))
    planner.plan_tick()
    job = claim({"market_identity"})

    class Failed:
        def run(self, kind, target, checkpoint):
            return operations.run_request({"kind": kind, "target": target})

    with caplog.at_level(logging.WARNING):
        handlers.execute_business(job, runner=Failed())
    with session() as s:
        error = decode(s.get(Job, job.id).error)
    assert error["params"]["where"].startswith("tests.jobs.test_operation_errors.compare:")
    logged = [record.getMessage() for record in caplog.records
              if record.getMessage().startswith("operation failed")]
    assert len(logged) == 1 and job.id in logged[0] and "in compare" in logged[0]


def connect(kind, target):
    raise httpx.ConnectError("synthetic network failure")


class Child:
    def run(self, kind, target, checkpoint):
        return operations.run_request({"kind": kind, "target": target})


def claimed_identity():
    batches.create_collection(collection(tickers=["SYNTH"]))
    planner.plan_tick()
    return claim({"market_identity"})


def test_network_error_logs_one_line_and_job_error_names_location(monkeypatch, caplog):
    monkeypatch.setattr(operations, "PACKAGE", TESTS)
    monkeypatch.setattr(operations, "operation", connect)
    output = operations.run_request({"kind": "synthetic", "target": {}})
    assert "traceback" not in output
    assert output["where"].startswith("tests.jobs.test_operation_errors.connect:")
    job = claimed_identity()
    with caplog.at_level(logging.WARNING):
        handlers.execute_business(job, runner=Child())
    with session() as s:
        error = decode(s.get(Job, job.id).error)
    assert error["code"] == "source.operation_failed" and error["params"]["error"] == "ConnectError"
    assert error["params"]["where"].startswith("tests.jobs.test_operation_errors.connect:")
    logged = [record.getMessage() for record in caplog.records
              if record.getMessage().startswith("operation failed")]
    assert len(logged) == 1 and "\n" not in logged[0]
    assert "type=ConnectError" in logged[0]
    assert "where=tests.jobs.test_operation_errors.connect:" in logged[0]


def spec_with(failed):
    def unused(*args):
        raise AssertionError("a failed unit never persists")
    return {"market_identity": JobSpec(lane="market", title="synthetic", operation=unused,
                                       persist=unused, failed=failed)}


def test_source_records_only_the_final_failure(monkeypatch):
    monkeypatch.setattr(operations, "operation", failing)
    calls = []

    def record(s, current, error):
        calls.append((current.id, error))
    monkeypatch.setattr(extensions, "job_specs", lambda: spec_with(record))
    job = claimed_identity()
    handlers.execute_business(job, runner=Child())
    with session() as s:
        assert s.get(Job, job.id).status == "RETRY_WAIT"
    assert calls == []
    job.attempts = 3
    with session() as s, s.begin():
        current = s.get(Job, job.id)
        current.status, current.lease_token = "RUNNING", job.lease_token
        current.lease_until = now() + timedelta(seconds=30)
        s.get(SourceBudget, "yfinance").next_allowed_at = now()
    handlers.execute_business(job, runner=Child())
    with session() as s:
        current = s.get(Job, job.id)
        assert current.status == "FAILED"
    assert calls == [(job.id, current.error)]
    assert decode(current.error)["params"]["where"]


def test_job_still_fails_when_the_source_record_fails(monkeypatch):
    def broken(s, current, error):
        s.execute(text("SELECT 1/0"))
    monkeypatch.setattr(extensions, "job_specs", lambda: spec_with(broken))
    job = claimed_identity()

    class Raising:
        def run(self, kind, target, checkpoint):
            raise TimeoutError("source unit exceeded its time limit")

    handlers.execute_business(job, runner=Raising())
    with session() as s:
        current = s.get(Job, job.id)
        assert current.status == "FAILED" and current.lease_token is None
        assert decode(current.error)["code"] == "job.unit_failed"


def test_scope_timeout_retries_without_recording_a_source_failure(monkeypatch, caplog):
    # A lock timeout is a retry, not a final failure, so the source row stays as it was.
    calls = []
    monkeypatch.setattr(extensions, "job_specs",
                        lambda: spec_with(lambda s, current, error: calls.append(error)))
    job = claimed_identity()

    class Answering:
        def run(self, kind, target, checkpoint):
            return {"ok": True, "data": {}}

    with session() as holder, holder.begin():
        held = holder.scalars(select(RequestScope.id)
                              .join(BatchJob, BatchJob.scope_id == RequestScope.id)
                              .where(BatchJob.job_id == job.id)
                              .with_for_update(of=RequestScope)).all()
        assert held
        with caplog.at_level(logging.WARNING):
            handlers.execute_business(job, runner=Answering())
        # The retry is written while the scope is still held.
        with session() as s:
            current = s.get(Job, job.id)
            assert current.status == "RETRY_WAIT" and current.lease_token is None
            assert current.attempts == job.attempts - 1
            assert decode(current.error)["code"] == "job.database_busy"
    assert calls == []
    failures = [record for record in caplog.records
                if record.getMessage().startswith("business unit failed")]
    assert len(failures) == 1 and failures[0].exc_info is None
    assert "statement=55P03 SELECT request_scope" in failures[0].getMessage()


def test_statement_timeout_keeps_its_traceback_and_call_site(monkeypatch, caplog):
    job = claimed_identity()

    def slow_persist(s, current, *args):
        s.execute(text("SET LOCAL statement_timeout = '20ms'"))
        s.execute(text("SELECT pg_sleep(0.1)"))

    class Answering:
        def run(self, kind, target, checkpoint):
            return {"ok": True, "data": {}}

    monkeypatch.setattr(handlers, "_persist", slow_persist)
    with caplog.at_level(logging.WARNING):
        handlers.execute_business(job, runner=Answering())
    [failure] = [record for record in caplog.records
                 if record.getMessage().startswith("business unit failed")]
    assert failure.exc_info is not None and "statement=" not in failure.getMessage()
    assert "in slow_persist" in caplog.text and "QueryCanceled" in caplog.text
    with session() as s:
        current = s.get(Job, job.id)
        assert current.status == "RETRY_WAIT" and current.lease_token is None
        assert current.attempts == job.attempts - 1
        assert decode(current.error)["code"] == "job.database_busy"


class Answering:
    """A source that answers one identity request, counting the requests."""

    def __init__(self, before=lambda: None):
        self.calls, self.before = 0, before

    def run(self, kind, target, checkpoint):
        self.calls += 1
        self.before()
        return {"ok": True, "data": {"metadata": {
            "symbol": "SYNTH", "quoteType": "EQUITY", "currency": "USD", "exchange": "NMS"}}}


def short_of_space(monkeypatch, short):
    monkeypatch.setattr(settings(), "min_free_bytes", 2**62 if short else 0)


def test_a_job_waits_for_disk_space_and_goes_on_once_there_is_room(monkeypatch):
    """Under the reserve nothing can be saved. The job failed on its first attempt, and nothing
    asked for it again when space was free."""
    short_of_space(monkeypatch, True)
    source = Answering()
    job = claimed_identity()
    handlers.execute_business(job, runner=source)
    with session() as s, s.begin():
        waiting = s.get(Job, job.id)
        assert (waiting.status, waiting.attempts) == ("RETRY_WAIT", 0)
        assert decode(waiting.error)["code"] == "storage.disk_low"
        assert waiting.available_at > now() + timedelta(minutes=9)
        waiting.available_at = now()
    assert source.calls == 0  # Its answer could not have been saved.
    short_of_space(monkeypatch, False)
    handlers.execute_business(claim({"market_identity"}), runner=source)
    with session() as s:
        done = s.get(Job, job.id)
        assert (done.status, done.error, source.calls) == ("SUCCEEDED", None, 1)


def test_space_running_out_during_the_request_waits_too(monkeypatch):
    source = Answering(before=lambda: short_of_space(monkeypatch, True))
    job = claimed_identity()
    handlers.execute_business(job, runner=source)
    with session() as s:
        waiting = s.get(Job, job.id)
        assert (waiting.status, waiting.attempts, source.calls) == ("RETRY_WAIT", 0, 1)


def test_cleaning_up_does_not_wait_for_the_space_it_frees(monkeypatch):
    ran = []
    short_of_space(monkeypatch, True)
    monkeypatch.setattr("iirp.storage.maintenance.execute_maintenance",
                        lambda job, stopping: ran.append(job.kind))
    with session() as s, s.begin():
        s.add(Job(kind="maintenance_clean", title="synthetic", idempotency_key="c" * 64))
    handlers.execute_business(claim({"maintenance_clean"}))
    assert ran == ["maintenance_clean"]


def held_budget(kind, target):
    """A request that cannot claim its slot: another transaction holds the budget row."""
    with session() as s, s.begin():
        s.merge(SourceBudget(provider="sec", next_allowed_at=now(), failures=0))
    with session() as holder, holder.begin():
        holder.get(SourceBudget, "sec", with_for_update=True)
        operations.reserve_sec()


def test_a_busy_database_does_not_use_up_a_documents_attempts(monkeypatch, caplog):
    """Three lock timeouts on the shared SEC budget within four minutes failed a filing's
    document; not a failure of SEC's, it was not put back and waited for the weekly round."""
    monkeypatch.setattr(operations, "operation", held_budget)
    output = operations.run_request({"kind": "sec_document", "target": {}})
    assert output["database_busy"] and "traceback" not in output
    job = claimed_identity()
    with caplog.at_level(logging.WARNING):
        for _ in range(4):
            handlers.execute_business(job, runner=Child())
            with session() as s, s.begin():
                waiting = s.get(Job, job.id)
                assert (waiting.status, waiting.attempts) == ("RETRY_WAIT", 0)
                assert decode(waiting.error)["code"] == "job.database_busy"
                assert waiting.available_at <= now() + timedelta(seconds=5)
                waiting.available_at = now()
            job = claim({"market_identity"})
    assert "operation waits for the database" in caplog.text
    assert "iirp.jobs.operations.reserve_sec" in caplog.text
    with session() as s:
        # The source did nothing wrong: it is not told to slow down.
        assert s.get(SourceBudget, "yfinance").failures == 0


def test_a_wrong_statement_still_fails(monkeypatch):
    def wrong(kind, target):
        with session() as s:
            s.execute(text("SELECT missing_column FROM job"))

    monkeypatch.setattr(operations, "operation", wrong)
    output = operations.run_request({"kind": "sec_document", "target": {}})
    assert "database_busy" not in output and "missing_column" in output["traceback"]
