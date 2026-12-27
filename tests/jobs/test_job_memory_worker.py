"""The worker records a job's memory when the job ends, with the status its last write left."""
import json

import pytest
from iirp.jobs import job_memory, worker
from iirp.jobs.queue import claim, create_job

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database

__all__ = ["lifecycle_database", "clean_lifecycle"]


@pytest.fixture
def records(tmp_path):
    job_memory.configure(tmp_path)
    yield tmp_path / job_memory.FILE
    for handler in list(job_memory.RECORDS.handlers):
        job_memory.RECORDS.removeHandler(handler)
        handler.close()


def run_one(name):
    created, _ = create_job("fixture_check", {"test": name})
    job = claim({"fixture_check"})
    assert job.id == created.id
    worker.execute(job, stopping=lambda: False)
    return job


def test_a_succeeded_and_a_failed_job_are_recorded(monkeypatch, records):
    succeeded = run_one("memory-succeeds")

    def broken(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(worker, "save_object", broken)
    failed = run_one("memory-fails")
    entries = [json.loads(line) for line in records.read_text().splitlines()]
    assert [(e["id"], e["kind"], e["outcome"]) for e in entries] == [
        (succeeded.id, "fixture_check", "SUCCEEDED"),
        (failed.id, "fixture_check", "FAILED"),
    ]
    assert all(e["seconds"] > 0 and e["running"] == 1 for e in entries)
