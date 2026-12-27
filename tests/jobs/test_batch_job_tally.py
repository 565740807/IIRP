"""The batches' job counts kept by the database match counting the links, after every writer."""
import threading
import time
import uuid
from datetime import timedelta

import pytest
from iirp.db import session
from iirp.jobs import batch_views, batches, retention, tallies
from iirp.jobs.queue import claim, control, fenced, recover
from iirp.models import (
    Batch,
    BatchJob,
    BatchJobTally,
    BatchPlanSignal,
    Job,
    RequestScope,
    now,
)
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import OperationalError

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

KIND = "fixture_check"


def make_batch(name, symbols=("AAPL",), status="RUNNING", **fields):
    with session() as s, s.begin():
        s.add(Batch(id=name, request_id=name, scope_key=name, kind="market_history", title=name,
                    params={}, status=status, **fields))
        s.flush()
        for symbol in symbols:
            s.add(RequestScope(id=f"{name}-{symbol}", batch_id=name, symbol=symbol,
                               status="RUNNING"))


def link(scope_id, target, **options):
    with session() as s, s.begin():
        return batches.add_job(s, s.get(RequestScope, scope_id), KIND, {"part": target},
                               **options).id


def start(job_id):
    """The job leased to a worker, as ``claim`` leaves it."""
    with session() as s, s.begin():
        s.execute(update(Job).where(Job.id == job_id).values(
            status="RUNNING", lease_token=str(uuid.uuid4()),
            lease_until=now() + timedelta(seconds=30)))
    with session() as s:
        return s.get(Job, job_id)


def finish(job_id, status="SUCCEEDED", **options):
    assert fenced(start(job_id), status=status, **options)


def status(job_id):
    with session() as s:
        return s.scalar(select(Job.status).where(Job.id == job_id))


def assert_counts_match():
    """Every batch's tally is whole and equals its links counted one by one."""
    with session() as s:
        ids = s.scalars(select(Batch.id)).all()
        kept, counted = tallies.tallied(s, ids), tallies.linked(s, ids)
        orphans = s.scalar(select(func.count()).select_from(BatchJobTally)
                           .where(BatchJobTally.batch_id.not_in(ids)))
    assert set(kept) == set(ids)
    assert kept == {identifier: counted.get(identifier, (0, 0)) for identifier in ids}
    assert orphans == 0
    return kept


def test_each_queue_and_control_transition_keeps_the_counts(clean_lifecycle):  # noqa: F811
    make_batch("first", ("AAA", "BBB"))
    make_batch("second")
    shared = link("first-AAA", "shared")
    with session() as s, s.begin():
        batches.add_job(s, s.get(RequestScope, "second-AAPL"), KIND, {"part": "shared"})
    failing, cancelled, paused, expired = (link("first-BBB", name) for name in
                                           ("failing", "cancelled", "paused", "expired"))
    assert assert_counts_match() == {"first": (5, 0), "second": (1, 0)}

    # The claim leases a job; only success counts.
    claimed = claim({KIND})
    assert claimed is not None and claimed.status == "RUNNING"
    assert fenced(claimed, status="QUEUED")
    finish(shared)
    assert assert_counts_match() == {"first": (5, 1), "second": (1, 1)}

    # A failure, a retry by hand, a wait for another attempt and then success.
    finish(failing, "FAILED", error="synthetic")
    assert assert_counts_match()["first"] == (5, 1)
    control(failing, "retry")
    assert status(failing) == "QUEUED"
    finish(failing, "RETRY_WAIT", retry_seconds=0)
    assert assert_counts_match()["first"] == (5, 1)
    finish(failing)
    assert assert_counts_match()["first"] == (5, 2)

    control(cancelled, "cancel")
    control(paused, "pause")
    assert (status(cancelled), status(paused)) == ("CANCELLED", "PAUSED")
    control(paused, "resume")
    # A lease that ran out goes back to the queue.
    job = start(expired)
    with session() as s, s.begin():
        s.execute(update(Job).where(Job.id == job.id)
                  .values(lease_until=now() - timedelta(seconds=1)))
        recover(s)
    assert status(expired) == "QUEUED"
    assert assert_counts_match()["first"] == (5, 2)

    # A new batch reusing finished work counts it as done at once.
    make_batch("third")
    reused = link("third-AAPL", "shared")
    assert reused == shared
    assert assert_counts_match()["third"] == (1, 1)

    # Pausing and resuming a batch flips its links, and cancelling stops its jobs.
    batches.control_batch("first", "pause")
    assert (status(paused), status(expired)) == ("PAUSED", "PAUSED")
    batches.control_batch("first", "resume")
    assert (status(paused), status(expired)) == ("QUEUED", "QUEUED")
    batches.control_batch("second", "cancel")
    assert assert_counts_match() == {"first": (5, 2), "second": (1, 1), "third": (1, 1)}


def test_rows_moved_between_scopes_jobs_and_batches_stay_counted(clean_lifecycle):  # noqa: F811
    make_batch("one", ("AAA", "BBB"))
    make_batch("two")
    done, waiting = link("one-AAA", "done"), link("one-BBB", "waiting")
    finish(done)
    with session() as s, s.begin():
        # No writer re-keys a link or moves a scope; the counts follow if one does.
        s.execute(update(BatchJob).where(BatchJob.job_id == done).values(scope_id="two-AAPL"))
    assert assert_counts_match() == {"one": (1, 0), "two": (1, 1)}
    with session() as s, s.begin():
        s.execute(update(BatchJob).where(BatchJob.job_id == waiting).values(job_id=done))
    assert assert_counts_match() == {"one": (1, 1), "two": (1, 1)}
    with session() as s, s.begin():
        s.execute(update(RequestScope).where(RequestScope.id == "one-BBB")
                  .values(batch_id="two"))
    assert assert_counts_match() == {"one": (0, 0), "two": (2, 2)}


def test_retention_deletes_links_jobs_and_batches_with_their_counts(clean_lifecycle):  # noqa: F811
    old = now() - timedelta(days=400)
    make_batch("kept", status="SUCCEEDED", trigger="automatic")
    make_batch("gone", status="SUCCEEDED", trigger="automatic", updated_at=old)
    make_batch("newest", status="SUCCEEDED", trigger="automatic")
    stale, recent = link("kept-AAPL", "stale"), link("kept-AAPL", "recent")
    link("gone-AAPL", "stale")
    for job_id in (stale, recent):
        finish(job_id)
    link("newest-AAPL", "newest")
    finish(link("newest-AAPL", "newest-done"))
    with session() as s, s.begin():
        s.execute(update(Job).where(Job.id == stale).values(finished_at=old, trigger="automatic"))
        # The completions asked for planning; retention leaves a batch with a pending signal.
        s.execute(delete(BatchPlanSignal))
    assert assert_counts_match() == {"kept": (2, 2), "gone": (1, 1), "newest": (2, 1)}
    # A settled automatic batch past its age goes with its links; its count rows go too.
    assert retention._delete_batch("gone", now() - timedelta(days=30)) == 1
    assert assert_counts_match() == {"kept": (2, 2), "newest": (2, 1)}
    # An old finished job goes, and so does its link from the batch kept.
    assert retention._delete_window([stale], now() - timedelta(days=30)) == 1
    assert assert_counts_match() == {"kept": (1, 1), "newest": (2, 1)}


def _overlapping(job_ids, *, hold=0.2):
    """Complete the jobs at once, each in its own transaction, and return the results."""
    leased = [start(job_id) for job_id in job_ids]
    barrier = threading.Barrier(len(leased))
    results, errors = [], []

    def write(_s, _current):
        barrier.wait(timeout=10)
        time.sleep(hold)

    def complete(job):
        try:
            results.append(fenced(job, status="SUCCEEDED", business_write=write))
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=complete, args=(job,)) for job in leased]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not errors
    return results


def test_workers_completing_at_once_lose_no_count(clean_lifecycle):  # noqa: F811
    symbols = tuple(f"S{i}" for i in range(6))
    make_batch("left", symbols)
    make_batch("right", symbols)
    jobs = []
    for symbol in symbols:
        job_id = link(f"left-{symbol}", symbol)
        with session() as s, s.begin():
            batches.add_job(s, s.get(RequestScope, f"right-{symbol}"), KIND, {"part": symbol})
        jobs.append(job_id)
    assert _overlapping(jobs[:2]) == [True, True]
    assert assert_counts_match() == {"left": (6, 2), "right": (6, 2)}
    assert _overlapping(jobs[2:], hold=0.05) == [True] * 4
    assert assert_counts_match() == {"left": (6, 6), "right": (6, 6)}
    with session() as s:
        rows = dict(s.execute(select(BatchJobTally.batch_id, func.count())
                              .group_by(BatchJobTally.batch_id)).all())
    # Completions merge the rows they find free; what a busy one left is merged by the next.
    assert all(count <= len(jobs) for count in rows.values())
    finish(link("left-S0", "later"))
    assert assert_counts_match()["left"] == (7, 7)


@pytest.mark.parametrize("first", ["completion", "link"])
def test_a_new_link_and_the_job_s_completion_in_either_order(first, clean_lifecycle):  # noqa: F811
    """The link's foreign key and the completion's row lock order the two transactions."""
    make_batch("early")
    make_batch("late")
    job_id = link("early-AAPL", "shared")
    job = start(job_id)
    holding, released, errors = threading.Event(), threading.Event(), []

    def add_link():
        try:
            with session() as s, s.begin():
                s.add(BatchJob(scope_id="late-AAPL", job_id=job_id, active=True))
                s.flush()
                if first == "link":
                    holding.set()
                    released.wait(10)
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    def complete():
        try:
            assert fenced(job, status="SUCCEEDED")
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    if first == "link":
        other = threading.Thread(target=add_link)
        other.start()
        assert holding.wait(10)
        finisher = threading.Thread(target=complete)
        finisher.start()
        time.sleep(0.1)
        released.set()
        finisher.join(10)
        other.join(10)
    else:
        with session() as s, s.begin():
            s.get(Job, job_id, with_for_update=True)
            other = threading.Thread(target=add_link)
            other.start()
            time.sleep(0.1)
            s.execute(update(Job).where(Job.id == job_id).values(
                status="SUCCEEDED", lease_token=None, lease_until=None))
        other.join(10)
    assert not errors
    assert assert_counts_match() == {"early": (1, 1), "late": (1, 1)}


@pytest.mark.parametrize("hold", [0.2, 1.0])
def test_a_shared_computation_s_completion_waits_for_a_new_link(hold, clean_lifecycle):  # noqa: F811
    """A completion that does not lock its job first (a shared computation's) waits for a link
    made meanwhile and then counts it; a linking transaction open past the 500 ms lock timeout
    makes the completion fail instead, and nothing is counted twice or lost."""
    make_batch("early")
    make_batch("late")
    job_id = link("early-AAPL", "computed")
    holding, errors = threading.Event(), []

    def add_link():
        try:
            with session() as s, s.begin():
                s.add(BatchJob(scope_id="late-AAPL", job_id=job_id, active=True))
                s.flush()
                holding.set()
                time.sleep(hold)
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    other = threading.Thread(target=add_link)
    other.start()
    assert holding.wait(10)
    started, failed = time.monotonic(), None
    try:
        with session() as s, s.begin():
            s.execute(update(Job).where(Job.id == job_id).values(status="SUCCEEDED"))
    except OperationalError as exc:
        failed = getattr(exc.orig, "sqlstate", None)
    waited = time.monotonic() - started
    other.join(10)
    assert not errors
    if hold < 0.5:
        assert failed is None and waited >= hold / 2
        assert assert_counts_match() == {"early": (1, 1), "late": (1, 1)}
    else:
        assert failed == "55P03" and waited < hold
        assert status(job_id) == "QUEUED"
        assert assert_counts_match() == {"early": (1, 0), "late": (1, 0)}


def _delete_batch_in_thread(batch_id, committing, errors):
    """Delete the batch as retention does, holding the transaction open until ``committing``."""
    holding = threading.Event()

    def run():
        try:
            with session() as s, s.begin():
                scopes = select(RequestScope.id).where(RequestScope.batch_id == batch_id)
                s.execute(delete(BatchJob).where(BatchJob.scope_id.in_(scopes)))
                s.execute(delete(RequestScope).where(RequestScope.batch_id == batch_id))
                s.execute(delete(Batch).where(Batch.id == batch_id))
                holding.set()
                committing.wait(10)
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    assert holding.wait(10), errors
    return thread


def _older_batch(name):
    make_batch(name)
    link(f"{name}-AAPL", f"{name}-job")
    with session() as s, s.begin():
        s.execute(delete(BatchPlanSignal))
    _forget(name)


def test_a_recount_racing_a_batch_deletion_leaves_no_rows_behind(clean_lifecycle):  # noqa: F811
    """A batch deleted while the recount runs loses its rows whichever commits first."""
    make_batch("kept")
    _older_batch("deleted-meanwhile")
    _older_batch("deleted-later")
    errors, now_ = [], threading.Event()
    now_.set()
    # The deletion commits after the recount's snapshot, before the recount commits: the baseline
    # is written for a batch already gone, and the sweep after the recount removes it.
    with session() as s, s.begin():
        assert tallies.recount(s) == 2
        _delete_batch_in_thread("deleted-meanwhile", now_, errors).join(10)
    assert tallies.remove_orphans() == 1
    # The deletion commits after the recount: its deferred trigger removes the new baseline.
    _forget("deleted-later")
    committing = threading.Event()
    later = _delete_batch_in_thread("deleted-later", committing, errors)
    assert tallies.backfill() == 1
    committing.set()
    later.join(10)
    assert not errors
    assert assert_counts_match() == {"kept": (0, 0)}


def _forget(batch_id):
    """The batch as one made before the tally: its rows hold only later differences."""
    with session() as s, s.begin():
        s.execute(delete(BatchJobTally).where(BatchJobTally.batch_id == batch_id))


def test_older_batches_are_counted_from_links_until_the_recount(clean_lifecycle, monkeypatch):  # noqa: F811
    make_batch("older", ("AAA", "BBB"))
    make_batch("newer")
    first = link("older-AAA", "first")
    link("older-BBB", "second")
    link("newer-AAPL", "third")
    finish(first)
    _forget("older")
    finish(link("older-AAA", "after"))
    with session() as s:
        assert "older" not in tallies.tallied(s, ["older", "newer"])
    asked = []
    original = tallies.linked

    def counting(s, ids):
        asked.append(list(ids))
        return original(s, ids)

    monkeypatch.setattr(tallies, "linked", counting)
    rows = {row["id"]: (row["jobs_total"], row["jobs_done"])
            for row in batch_views.list_batches()["items"]}
    assert rows == {"older": (3, 2), "newer": (1, 0)}
    assert asked == [["older"]]
    monkeypatch.setattr(tallies, "linked", original)

    # A difference not committed when the recount reads stays and adds to its baseline.
    late = link("older-BBB", "late")
    _forget("older")
    job = start(late)
    started, release, errors = threading.Event(), threading.Event(), []

    def complete():
        try:
            def write(s, current):
                current.status = "SUCCEEDED"
                s.flush()
                started.set()
                release.wait(10)
            assert fenced(job, status="SUCCEEDED", business_write=write, lock_links=False)
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    thread = threading.Thread(target=complete)
    thread.start()
    assert started.wait(10)
    assert tallies.backfill() == 1
    release.set()
    thread.join(10)
    assert not errors
    assert assert_counts_match() == {"older": (4, 3), "newer": (1, 0)}
    assert tallies.backfill() == 0
    asked.clear()
    monkeypatch.setattr(tallies, "linked", counting)
    batch_views.list_batches()
    assert asked == [[]]


def test_the_tally_steps_down_and_up(clean_lifecycle):  # noqa: F811
    from alembic import command
    from alembic.script import ScriptDirectory
    from iirp.extensions import alembic_config

    def triggers():
        with session() as s:
            return set(s.scalars(text(
                "SELECT tgname FROM pg_trigger WHERE tgname LIKE 'batch_job_tally%'")))

    assert len(triggers()) == 7
    make_batch("before")
    finish(link("before-AAPL", "done"))
    config = alembic_config()
    parent = ScriptDirectory.from_config(config).get_revision("0057_batch_job_tally")
    command.downgrade(config, parent.down_revision)
    try:
        assert not triggers()
        with session() as s:
            assert s.scalar(text("SELECT to_regclass('public.batch_job_tally')")) is None
        link("before-AAPL", "while-down")
    finally:
        command.upgrade(config, "heads")
    assert len(triggers()) == 7
    make_batch("after")
    finish(link("after-AAPL", "after"))
    with session() as s:
        assert set(tallies.tallied(s, ["before", "after"])) == {"after"}
        assert tallies.job_counts(s, ["before", "after"]) == {"before": (2, 1), "after": (1, 1)}
    assert tallies.backfill() == 1
    assert assert_counts_match() == {"before": (2, 1), "after": (1, 1)}
