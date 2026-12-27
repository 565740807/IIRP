"""Old finished automatic jobs are deleted in bounded batches; anything still needed stays.

Disposable iirp_v1_test_* database; every job is synthetic and never executed.
"""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from iirp.api.app import app
from iirp.db import session
from iirp.jobs import retention
from iirp.models import (
    AnalysisRequest,
    Batch,
    BatchJob,
    BatchPlanSignal,
    Job,
    JobDependency,
    MaintenanceRun,
    RequestReceipt,
    RequestScope,
    SourceObject,
    SourceObservation,
    Subscription,
    now,
)
from sqlalchemy import func, select, text

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

OLD = timedelta(days=45)


def job(s, name, *, kind="market_quote", status="SUCCEEDED", trigger="manual", age=OLD):
    stamp = now() - age
    row = Job(id=name, kind=kind, title=name, target={}, idempotency_key=name, status=status,
              trigger=trigger, created_at=stamp, updated_at=stamp, finished_at=stamp)
    s.add(row)
    s.flush()
    return row


def batch(s, name, *, trigger="automatic", status="SUCCEEDED"):
    s.add(Batch(id=name, request_id=name, scope_key=name, kind="market_quotes", title=name,
                params={}, trigger=trigger, status=status))
    s.add(RequestScope(id=name, batch_id=name, symbol="AAPL"))
    s.flush()
    return name


def link(s, scope, job_id):
    s.add(BatchJob(scope_id=scope, job_id=job_id, active=True))


def remaining():
    with session() as s:
        return set(s.scalars(select(Job.id)))


def test_deletes_only_old_finished_automatic_jobs_nothing_needs():
    with session() as s, s.begin():
        finished = batch(s, "finished")
        partial = batch(s, "partial", status="PARTIAL")
        manual = batch(s, "manual", trigger="manual")
        for name in ("linked", "also-linked", "partial-link", "manual-link", "observed"):
            job(s, name)
        link(s, finished, "linked")
        link(s, finished, "also-linked")
        link(s, finished, "partial-link")
        link(s, partial, "partial-link")
        link(s, manual, "manual-link")
        job(s, "auto-sub", trigger="automatic")
        s.add(Subscription(job_id="auto-sub", source="automatic", active=True))
        job(s, "manual-sub", trigger="automatic")
        s.add(Subscription(job_id="manual-sub", source="manual", active=False))
        job(s, "unlinked-manual")
        job(s, "recent", trigger="automatic", age=timedelta(days=10))
        job(s, "failed", trigger="automatic", status="FAILED")
        job(s, "prerequisite", trigger="automatic")
        job(s, "dependent", trigger="automatic", status="QUEUED")
        s.add(JobDependency(job_id="dependent", prerequisite_id="prerequisite"))
        s.add(SourceObject(sha256="a" * 64, relative_path="aa/" + "a" * 64, byte_size=1,
                           media_type="text/xml"))
        link(s, finished, "observed")
        s.add(SourceObservation(job_id="observed", source_hash="a" * 64, provider="sec", params={}))
        # The newest success of a kind is the "last checked" stamp of status views.
        job(s, "newest-backup", kind="maintenance_backup", trigger="automatic")

    result = retention.prune_jobs()

    assert result["deleted"] == 3 and result["more"] is False
    assert remaining() == {"partial-link", "manual-link", "observed", "manual-sub",
                           "unlinked-manual", "recent", "failed", "prerequisite", "dependent",
                           "newest-backup"}
    with session() as s:
        assert set(s.scalars(select(BatchJob.job_id))) == {
            "partial-link", "manual-link", "observed"}
        assert set(s.scalars(select(Subscription.job_id))) == {"manual-sub"}
        run = s.scalar(select(MaintenanceRun).where(MaintenanceRun.kind == "job_prune"))
        assert run.details["deleted"] == 3
    with TestClient(app, headers={"X-IIRP-Client": "web"}) as client:
        shown = client.get("/api/v1/system").json()["job_retention"]
    assert shown["deleted"] == 3 and shown["ran_at"]


def old_linked_jobs(count):
    with session() as s, s.begin():
        finished = batch(s, "finished")
        for index in range(count):
            job(s, f"old-{index}", age=OLD - timedelta(minutes=index))
            link(s, finished, f"old-{index}")
        job(s, "newest", trigger="automatic", age=timedelta(days=31))


def fail_on_window(monkeypatch, number, fail):
    """Make the ``number``-th window read fail; return the window sizes read."""
    read, sizes = retention._read_window, []

    def reading(position, cutoff, size):
        sizes.append(size)
        if len(sizes) == number:
            fail()
        return read(position, cutoff, size)

    monkeypatch.setattr(retention, "_read_window", reading)
    return sizes


def statement_timeout():
    with session() as s, s.begin():
        s.execute(text("SET LOCAL statement_timeout = '50ms'"))
        s.execute(text("SELECT pg_sleep(1)"))


def test_bounded_runs_continue_until_done_then_wait_a_day(monkeypatch):
    monkeypatch.setattr(retention, "SCAN", 3)
    old_linked_jobs(8)

    assert retention.prune_due()
    first = retention.prune_jobs(limit=5)
    assert first["deleted"] == 5 and first["more"] is True
    assert retention.prune_due()
    second = retention.prune_jobs(limit=5)
    assert second["deleted"] == 3 and second["more"] is False
    assert remaining() == {"newest"}
    assert not retention.prune_due() and retention.prune_tick()["jobs"] is None


def test_a_statement_timeout_keeps_finished_windows_and_halves_the_next(monkeypatch):
    monkeypatch.setattr(retention, "SCAN", 4)
    monkeypatch.setattr(retention, "MIN_SCAN", 1)
    old_linked_jobs(10)
    sizes = fail_on_window(monkeypatch, 2, statement_timeout)

    first = retention.prune_jobs()
    assert first["deleted"] == 4 and first["more"] is True and first["timed_out"] is True
    assert first["scan"] == 2 and first["after"][1] == "old-3"
    with session() as s:
        run = retention.latest_run(s)
        assert run.status == "SUCCEEDED" and run.details["after"] == first["after"]
    assert retention.prune_due()
    second = retention.prune_jobs()
    assert second["deleted"] == 6 and second["more"] is False and second["timed_out"] is False
    assert sizes == [4, 4, 2, 2, 2, 2] and second["scan"] == 4
    assert remaining() == {"newest"}


def test_a_run_that_stops_early_leaves_the_cursor_of_its_last_window(monkeypatch):
    monkeypatch.setattr(retention, "SCAN", 3)
    old_linked_jobs(8)
    read = retention._read_window

    def crash():
        raise RuntimeError("worker stopped")

    fail_on_window(monkeypatch, 2, crash)
    with pytest.raises(RuntimeError):
        retention.prune_jobs()
    with session() as s:
        run = retention.latest_run(s)
        assert run.status == "RUNNING" and run.details["more"] is True
        assert run.details["deleted"] == 3 and run.details["after"][1] == "old-2"
    monkeypatch.setattr(retention, "_read_window", read)
    assert retention.prune_due()
    assert retention.prune_jobs()["deleted"] == 5
    assert remaining() == {"newest"}


def test_retained_jobs_are_read_again_only_when_the_walk_restarts(monkeypatch):
    with session() as s, s.begin():
        open_batch = batch(s, "open", status="PARTIAL")
        job(s, "waiting", age=OLD + timedelta(hours=1))
        link(s, open_batch, "waiting")
        job(s, "newest", trigger="automatic", age=timedelta(days=1))
    assert retention.prune_jobs()["deleted"] == 0
    with session() as s, s.begin():
        s.get(Batch, "open").status = "SUCCEEDED"
        job(s, "aged", trigger="automatic", age=timedelta(days=32))

    # The next day's run reads only jobs past the cursor.
    continued = retention.prune_jobs()
    assert continued["deleted"] == 1 and continued["scanned"] == 1
    assert remaining() == {"waiting", "newest"}
    monkeypatch.setattr(retention, "RESTART", timedelta(0))
    restarted = retention.prune_jobs()
    assert restarted["deleted"] == 1 and restarted["scanned"] == 1
    assert remaining() == {"newest"}


def test_a_reference_made_after_the_scan_keeps_the_job():
    with session() as s, s.begin():
        finished = batch(s, "finished")
        live = batch(s, "live", status="RUNNING")
        for name in ("shared", "other"):
            job(s, name)
            link(s, finished, name)
        job(s, "recent", age=timedelta(days=1))
    cutoff = now() - timedelta(days=retention.retention_days())
    # A planner links the old job to a running demand between the scan and the delete.
    with session() as s, s.begin():
        link(s, live, "shared")

    assert retention._delete_window(["shared", "other"], cutoff) == 1
    assert remaining() == {"shared", "recent"}
    with session() as s:
        assert s.scalar(select(func.count()).select_from(BatchJob)) == 2


def test_a_job_whose_work_key_a_planner_holds_is_skipped():
    from iirp.jobs.batches import advisory

    with session() as s, s.begin():
        finished = batch(s, "finished")
        for name in ("busy", "idle"):
            job(s, name)
            link(s, finished, name)
        job(s, "recent", age=timedelta(days=1))
    cutoff = now() - timedelta(days=retention.retention_days())
    with session() as planner, planner.begin():
        # add_job holds this lock from its lookup of completed work until commit.
        advisory(planner, ["work", "busy"])
        assert retention._delete_window(["busy", "idle"], cutoff) == 1
    assert remaining() == {"busy", "recent"}


def test_a_pages_own_requests_age_out_and_a_persons_stay():
    from iirp.market.stock_quotes import request_stock_quotes

    with session() as s, s.begin():
        page = request_stock_quotes(s, ["AAPL"])[0]
        person = request_stock_quotes(s, ["MSFT"], manual=True)[0]
        for identifier in (page, person):
            row = s.get(Job, identifier)
            row.status, row.finished_at = "SUCCEEDED", now() - OLD
        job(s, "newest-quotes", kind="market_stock_quotes", trigger="automatic",
            age=timedelta(days=1))

    assert retention.prune_jobs()["deleted"] == 1
    assert remaining() == {person, "newest-quotes"}


def aged_batch(s, name, *, trigger="automatic", status="SUCCEEDED", age=OLD,
               kind="market_quotes", parent=None):
    stamp = now() - age
    s.add(Batch(id=name, request_id=name, scope_key=name, kind=kind, title=name, params={},
                trigger=trigger, status=status, parent_id=parent, created_at=stamp,
                updated_at=stamp))
    s.flush()
    s.add(RequestScope(id=name, batch_id=name, symbol="AAPL"))
    s.add(RequestReceipt(request_id=name, batch_id=name, scope_key=name))
    s.flush()
    return name


def test_deletes_old_settled_automatic_batches_nothing_refers_to():
    kept = {"manual", "running", "recent", "waiting", "analysed", "parent", "child",
            "signalled", "newest"}
    with session() as s, s.begin():
        for name, status in (("done", "SUCCEEDED"), ("gaps", "PARTIAL"), ("failed", "FAILED"),
                             ("cancelled", "CANCELLED")):
            aged_batch(s, name, status=status)
        aged_batch(s, "manual", trigger="manual")
        aged_batch(s, "running", status="RUNNING")
        aged_batch(s, "recent", age=timedelta(days=10))
        aged_batch(s, "waiting", status="PARTIAL")
        job(s, "queued", status="QUEUED")
        link(s, "waiting", "queued")
        aged_batch(s, "analysed")
        s.add(AnalysisRequest(batch_id="analysed", params={}))
        aged_batch(s, "parent")
        aged_batch(s, "child", status="RUNNING", parent="parent")
        aged_batch(s, "signalled", status="PARTIAL")
        s.add(BatchPlanSignal(batch_id="signalled", token="pending"))
        # The newest of its kind, which the status views read.
        aged_batch(s, "newest", kind="sec_latest", status="PARTIAL")
        # A job only the deleted batch links, and one a kept batch links too.
        job(s, "made")
        link(s, "done", "made")
        job(s, "shared")
        link(s, "done", "shared")
        link(s, "recent", "shared")
        job(s, "newest-quote", trigger="automatic", age=timedelta(days=1))

    result = retention.prune_batches()

    assert result["deleted"] == 4 and result["more"] is False
    with session() as s:
        assert set(s.scalars(select(Batch.id))) == kept
        assert set(s.scalars(select(RequestScope.batch_id))) == kept
        assert set(s.scalars(select(RequestReceipt.batch_id))) == kept
        assert set(s.execute(select(BatchJob.scope_id, BatchJob.job_id))) == {
            ("waiting", "queued"), ("recent", "shared")}
        assert s.get(Job, "made").trigger == "automatic"
        assert s.get(Job, "shared").trigger == "manual"
        run = retention.latest_run(s, retention.BATCH_KIND)
        assert run.status == "SUCCEEDED" and run.details["deleted"] == 4
    # Without its batch, the job its batch made is automatic work that job retention deletes.
    retention.prune_jobs()
    assert "made" not in remaining()


def test_batch_runs_stop_at_their_limit_and_the_next_continues(monkeypatch):
    monkeypatch.setattr(retention, "BATCH_SCAN", 3)
    with session() as s, s.begin():
        for index in range(8):
            aged_batch(s, f"old-{index}", age=OLD + timedelta(minutes=index))
        aged_batch(s, "newest", age=timedelta(days=1))

    assert retention.prune_due(retention.BATCH_KIND)
    first = retention.prune_batches(limit=5)
    assert first["deleted"] == 6 and first["scanned"] == 6 and first["more"] is True
    assert retention.prune_due(retention.BATCH_KIND)
    second = retention.prune_batches(limit=5)
    assert second["deleted"] == 2 and second["more"] is False
    assert not retention.prune_due(retention.BATCH_KIND)
    with session() as s:
        assert set(s.scalars(select(Batch.id))) == {"newest"}


def test_a_batch_run_that_stops_early_is_due_again(monkeypatch):
    with session() as s, s.begin():
        aged_batch(s, "old")
        aged_batch(s, "newest", age=timedelta(days=1))

    def crash(position, cutoff):
        raise RuntimeError("worker stopped")

    monkeypatch.setattr(retention, "_batch_window", crash)
    with pytest.raises(RuntimeError):
        retention.prune_batches()
    assert retention.prune_due(retention.BATCH_KIND)


def test_a_batch_locked_or_needed_again_after_the_scan_is_kept():
    with session() as s, s.begin():
        for name in ("retried", "locked", "free"):
            aged_batch(s, name, status="PARTIAL")
        job(s, "failed", status="FAILED")
        link(s, "retried", "failed")
        aged_batch(s, "newest", age=timedelta(days=1))
    cutoff = now() - timedelta(days=retention.retention_days())
    # A person retries the failed job between the scan and the delete.
    with session() as s, s.begin():
        s.get(Job, "failed").status = "QUEUED"
    with session() as planner, planner.begin():
        planner.execute(select(Batch.id).where(Batch.id == "locked").with_for_update())
        assert [retention._delete_batch(name, cutoff)
                for name in ("retried", "locked", "free")] == [0, 0, 1]
    with session() as s:
        assert set(s.scalars(select(Batch.id))) == {"retried", "locked", "newest"}


def test_a_batch_with_many_links_loses_them_a_bounded_number_per_transaction(monkeypatch):
    from iirp.db import engine
    from sqlalchemy import event

    monkeypatch.setattr(retention, "LINKS", 2)
    with session() as s, s.begin():
        aged_batch(s, "round", status="PARTIAL")
        for index in range(5):
            job(s, f"made-{index}")
            link(s, "round", f"made-{index}")
        aged_batch(s, "newest", age=timedelta(days=1))
    removed = []

    def count(conn, cursor, statement, parameters, context, many):
        if statement.startswith("DELETE FROM batch_job"):
            removed.append(cursor.rowcount)

    event.listen(engine(), "after_cursor_execute", count)
    try:
        assert retention.prune_batches()["deleted"] == 1
    finally:
        event.remove(engine(), "after_cursor_execute", count)
    assert removed == [2, 2, 1]
    with session() as s:
        assert set(s.scalars(select(Batch.id))) == {"newest"}
        assert s.scalar(select(func.count()).select_from(BatchJob)) == 0
        assert set(s.scalars(select(Job.trigger))) == {"automatic"}


def test_a_batch_run_reads_only_old_batches_whatever_the_history(monkeypatch):
    """Each statement of a run, executed for its values and as a generic plan with sequential
    scans off, reads no more rows than the old batches it handles, beside 2,000 recent ones;
    nor every job that an old history round links."""
    from iirp.db import engine
    from sqlalchemy import event

    from tests.jobs.test_history_reads import executed, read
    from tests.jobs.test_probe_scans import label

    history, limit = 2000, 200
    monkeypatch.setattr(retention, "LINKS", 100)
    recent = now() - timedelta(days=10)
    with session() as s, s.begin():
        s.execute(text("""
            INSERT INTO job (id, kind, title, target, idempotency_key, status, trigger, priority,
                             control_version, progress_done, progress_total, checkpoint, attempts,
                             available_at, created_at, updated_at, finished_at)
            SELECT 'hist-' || g, 'market_quote', 'history', '{}'::jsonb, md5('hist-' || g),
                   'SUCCEEDED', 'manual', 10, 0, 1, 1, '{}'::jsonb, 1, :at, :at, :at, :at
            FROM generate_series(1, :n) AS g"""), {"n": history, "at": recent})
        s.execute(text("""
            INSERT INTO batch (id, request_id, scope_key, kind, title, params, trigger, status,
                               control_version, created_at, updated_at)
            SELECT 'hist-' || g, 'hist-' || g, md5('hist-' || g), 'market_quotes', 'history',
                   '{}'::jsonb, 'automatic', 'PARTIAL', 0, :at, :at
            FROM generate_series(1, :n) AS g"""), {"n": history, "at": recent})
        s.execute(text("""
            INSERT INTO request_scope (id, batch_id, symbol, status, checkpoint)
            SELECT id, id, 'HIST', 'PARTIAL', '{}'::jsonb FROM batch WHERE id LIKE 'hist-%'"""))
        s.execute(text("""
            INSERT INTO request_receipt (request_id, batch_id, scope_key)
            SELECT id, id, scope_key FROM batch WHERE id LIKE 'hist-%'"""))
        s.execute(text("""
            INSERT INTO batch_job (scope_id, job_id, active)
            SELECT id, id, true FROM batch WHERE id LIKE 'hist-%'"""))
        for index in range(3):
            aged_batch(s, f"old-{index}")
            job(s, f"old-{index}")
            link(s, f"old-{index}", f"old-{index}")
        aged_batch(s, "round", kind="sec_history", status="PARTIAL")
        aged_batch(s, "newest-round", kind="sec_history", age=timedelta(days=1))
        s.execute(text("""
            INSERT INTO job (id, kind, title, target, idempotency_key, status, trigger, priority,
                             control_version, progress_done, progress_total, checkpoint, attempts,
                             available_at, created_at, updated_at, finished_at)
            SELECT 'round-' || g, 'sec_document', 'round', '{}'::jsonb, md5('round-' || g),
                   'SUCCEEDED', 'manual', 10, 0, 1, 1, '{}'::jsonb, 1, :at, :at, :at, :at
            FROM generate_series(1, :n) AS g"""), {"n": history // 2, "at": recent})
        s.execute(text("""
            INSERT INTO batch_job (scope_id, job_id, active)
            SELECT 'round', id, true FROM job WHERE id LIKE 'round-%'"""))
        aged_batch(s, "analysed")
        s.add(AnalysisRequest(batch_id="analysed", params={}))
    with session() as s, s.begin():
        s.execute(text("ANALYZE"))

    watched = {"batch", "request_scope", "request_receipt", "batch_job", "job",
               "analysis_request", "batch_plan_signal"}
    grown, writes, replaying = {}, [], [False]

    def check(statement, parameters):
        for step in executed(statement, parameters or {}):
            if step.get("Relation Name") in watched and read(step) >= limit:
                grown.setdefault(label(statement), set()).add(
                    f"{step['Relation Name']} {step['Node Type']} {round(read(step))}")

    def capture(conn, cursor, statement, parameters, context, many):
        verb = statement.lstrip().split(None, 1)[0].upper()
        if replaying[0] or verb not in {"SELECT", "WITH", "UPDATE", "DELETE"}:
            return
        if verb in {"UPDATE", "DELETE"} or "FOR UPDATE" in statement:
            # Replayed afterwards: from another connection now it would wait for this one.
            writes.append((statement, parameters))
            return
        # Reads are replayed now, while the old batches they decide about still exist.
        replaying[0] = True
        try:
            check(statement, parameters)
        finally:
            replaying[0] = False

    event.listen(engine(), "before_cursor_execute", capture)
    try:
        retention.prune_batches()
    finally:
        event.remove(engine(), "before_cursor_execute", capture)
    with session() as s:
        assert s.scalar(select(func.count()).select_from(Batch)) == history + 2
    for statement, parameters in writes:
        check(statement, parameters)
    assert grown == {}, "\n".join(f"{key}: {sorted(steps)}" for key, steps in grown.items())
