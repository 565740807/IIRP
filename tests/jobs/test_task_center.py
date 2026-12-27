"""Task grouping and pagination operate on persisted queue states."""
from datetime import timedelta

import pytest
from iirp.db import session
from iirp.jobs import batch_views, batches
from iirp.models import Batch, BatchJob, Job, RequestScope, now

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401
from tests.zh import zh


def test_categories_automatic_history_grouping_and_stable_tie_pagination():
    stamp = now()
    with session() as s, s.begin():
        for i in range(40):
            s.add(Batch(id=f"history-{i:02}", request_id=f"history-{i}", scope_key=f"history-{i}", kind="market_quotes", title="合成历史", params={},
                trigger="automatic" if i < 10 else "manual", policy_key="market" if i < 10 else None, status="SUCCEEDED", created_at=stamp))
        for status in ("RUNNING", "QUEUED", "RETRY_WAIT", "PAUSED", "FAILED", "PARTIAL", "CANCELLED"):
            s.add(Batch(request_id=status, scope_key=status, kind="market_history", title=status, params={}, status=status, created_at=stamp - timedelta(days=1)))
    first = batch_views.list_batches("history")
    assert len(first["items"]) == 15 and first["next_cursor"]
    second = batch_views.list_batches("history", first["next_cursor"])
    third = batch_views.list_batches("history", second["next_cursor"])
    ids = [row["id"] for page in (first, second, third) for row in page["items"]]
    assert len(ids) == len(set(ids)) == 32  # 30 manual + one automatic group + cancelled.
    grouped = [row for page in (first, second, third) for row in page["items"] if row["trigger"] == "automatic"]
    assert len(grouped) == 1 and grouped[0]["history_count"] == 10
    assert len(batch_views.list_batches("history", policy_key="market")["items"]) == 10
    # A persisted planner RUNNING row without an executing job is waiting.
    assert first["counts"] == {"running": 0, "waiting": 3, "attention": 3, "history": 41}
    assert {row["status"] for row in batch_views.list_batches("attention")["items"]} == {"PAUSED", "FAILED", "PARTIAL"}
    with pytest.raises(ValueError, match="batch.offset_invalid"):
        batch_views.list_batches("history", "invalid")


def test_activity_uses_live_leases_active_shared_links_and_preserves_control_state():
    stamp = now()
    with session() as s, s.begin():
        jobs = {}
        for name, status, lease in [
            ("shared", "RUNNING", stamp + timedelta(minutes=5)),
            ("expired", "RUNNING", stamp - timedelta(seconds=1)),
            ("unfenced", "RUNNING", stamp + timedelta(minutes=5)),
            ("queued", "QUEUED", None),
            ("retry", "RETRY_WAIT", None),
        ]:
            job = Job(id=name, kind="market_history", title="合成执行状态", target={"symbol": "ORCL"},
                idempotency_key=name, status=status, lease_token="test-fence" if name != "unfenced" and lease else None,
                lease_until=lease, available_at=stamp + timedelta(minutes=1))
            s.add(job)
            jobs[name] = job
        for name, job_name, active in [
            ("live-a", "shared", True), ("live-b", "shared", True),
            ("detached", "shared", False), ("expired", "expired", True),
            ("unfenced", "unfenced", True), ("queued", "queued", True),
            ("retry", "retry", True), ("planning", None, True),
            ("control", None, True),
        ]:
            batch = Batch(id=name, request_id=name, scope_key=name, kind="market_history", title=name,
                params={}, status="PAUSE_REQUESTED" if name == "control" else "RUNNING", control_version=7)
            s.add(batch)
            s.flush()
            scope = RequestScope(id=name, batch_id=name, symbol="ORCL", status="RUNNING")
            s.add(scope)
            s.flush()
            if job_name:
                s.add(BatchJob(scope_id=name, job_id=job_name, active=active))
    running = batch_views.list_batches("running")
    waiting = batch_views.list_batches("waiting")
    assert {row["id"] for row in running["items"]} == {"live-a", "live-b", "control"}
    assert {row["id"] for row in waiting["items"]} == {"detached", "expired", "unfenced", "queued", "retry", "planning"}
    assert running["counts"] == waiting["counts"] == {"running": 3, "waiting": 6, "attention": 0, "history": 0}
    for row in waiting["items"]:
        detail = batch_views.get_batch(row["id"])["batch"]
        assert row["status"] == detail["status"] == "RUNNING"
        assert row["activity_status"] == detail["activity_status"] == "WAITING"
    for row in running["items"] + waiting["items"]:
        detail = batch_views.get_batch(row["id"])["batch"]
        assert row["stage"] == detail["items"][0]["progress"]["stage"]
    queued = batch_views.get_batch("queued")["batch"]["items"][0]["progress"]
    retry = batch_views.get_batch("retry")["batch"]["items"][0]["progress"]
    assert zh(queued["stage"]) == "等待 Yahoo 通道 · 补齐历史日线"
    assert queued["current_target"] == {"symbol": "ORCL"}
    assert queued["retry_at"] is None
    assert queued["activity_status"] == "QUEUED"
    assert zh(retry["stage"]) == "等待来源重试 · 补齐历史日线"
    assert retry["current_target"] == {"symbol": "ORCL"}
    assert retry["retry_at"] == (stamp + timedelta(minutes=1)).isoformat()
    assert retry["activity_status"] == "RETRY_WAIT"
    detached = batch_views.get_batch("detached")["batch"]["items"][0]["progress"]
    assert zh(detached["stage"]) == "等待可执行任务" and not detached["current_target"]
    assert detached["activity_status"] == "WAITING"
    with session() as s:
        assert s.get(Batch, "queued").control_version == 7
        assert s.get(Job, "shared").lease_token == "test-fence"
        assert not s.get(BatchJob, ("detached", "shared")).active


def test_scope_targets_live_execution_before_expired_or_detached_shared_jobs():
    stamp = now()
    with session() as s, s.begin():
        s.add(Batch(id="mixed", request_id="mixed", scope_key="mixed", kind="market_history",
            title="合成混合租约", params={}, status="RUNNING"))
        s.flush()
        s.add(RequestScope(id="mixed", batch_id="mixed", symbol="ORCL", status="RUNNING"))
        for name, symbol, live, priority in [("expired", "ORCL", False, 0), ("live", "^GSPC", True, 10), ("detached", "^IXIC", True, 0)]:
            s.add(Job(id=name, kind="market_history", title=name, target={"symbol": symbol}, idempotency_key=name,
                status="RUNNING", priority=priority, lease_token=name,
                lease_until=stamp + timedelta(minutes=5) if live else stamp - timedelta(seconds=1)))
        s.flush()
        for name in ("expired", "live", "detached"):
            s.add(BatchJob(scope_id="mixed", job_id=name, active=name != "detached"))
    detail = batch_views.get_batch("mixed")["batch"]
    progress = detail["items"][0]["progress"]
    assert detail["activity_status"] == progress["activity_status"] == "RUNNING"
    assert progress["current_target"] == {"symbol": "^GSPC"}
    assert zh(progress["stage"]) == "补齐历史日线" and not progress["retry_at"]
    assert batch_views.list_batches("running")["items"][0]["stage"] == progress["stage"]


def test_list_rows_summarize_the_detail_without_per_ticker_items():
    stamp = now()
    with session() as s, s.begin():
        s.add(Batch(id="summary", request_id="summary", scope_key="summary", kind="market_history",
            title="合成摘要", params={"purpose": "monthly"}, status="RUNNING"))
        s.flush()
        for symbol, status, reason in [
            ("AAPL", "READY", None), ("MSFT", "WAITING", "合成等待"),
            ("NVDA", "RUNNING", None), ("ORCL", "WAITING", "后一个等待"),
        ]:
            s.add(RequestScope(id=symbol, batch_id="summary", symbol=symbol, status=status,
                wait_reason=reason))
        s.flush()
        for name, symbol, status in [
            ("a1", "AAPL", "SUCCEEDED"), ("a2", "AAPL", "SUCCEEDED"),
            ("m1", "MSFT", "QUEUED"), ("m2", "MSFT", "SUCCEEDED"), ("n1", "NVDA", "RUNNING"),
        ]:
            live = status == "RUNNING"
            s.add(Job(id=name, kind="market_history", title=name, target={"symbol": symbol},
                idempotency_key=name, status=status, lease_token=name if live else None,
                lease_until=stamp + timedelta(minutes=5) if live else None))
            s.flush()
            s.add(BatchJob(scope_id=symbol, job_id=name, active=True))
    row = batch_views.list_batches("running")["items"][0]
    detail = batch_views.get_batch("summary")["batch"]
    items = detail["items"]
    assert "items" not in row and "price_range" not in row
    assert (row["scopes_total"], row["scopes_ready"]) == (4, 1) == (
        len(items), sum(item["status"] == "READY" for item in items))
    assert (row["jobs_done"], row["jobs_total"]) == (3, 5) == (
        sum(item["jobs_done"] for item in items), sum(item["jobs_total"] for item in items))
    running = next(item for item in items if item["progress"]["activity_status"] == "RUNNING")
    assert running["symbol"] == "NVDA" and row["stage"] == running["progress"]["stage"]
    assert row["wait_reason"] == "合成等待"
    shared = ("id", "kind", "title", "status", "activity_status", "params", "trigger")
    assert {key: row[key] for key in shared} == {key: detail[key] for key in shared}


@pytest.mark.parametrize("category,status", [("waiting", "RUNNING"), ("attention", "PARTIAL")])
def test_repeated_automatic_work_groups_within_category_and_opens_stable_individual_pages(category, status):
    stamp = now()
    with session() as s, s.begin():
        for i in range(34):
            s.add(Batch(id=f"auto-{i:02}", request_id=f"auto-{i}", scope_key=f"auto-{i}", kind="sec_latest",
                title="合成自动计划", params={}, trigger="automatic", policy_key="sec", status=status,
                created_at=stamp))
        s.add(Batch(id="other-category", request_id="other-category", scope_key="other-category", kind="sec_latest",
            title="同计划另一分类", params={}, trigger="automatic", policy_key="sec", status="SUCCEEDED"))
    grouped = batch_views.list_batches(category)
    assert len(grouped["items"]) == 1 and grouped["items"][0]["history_count"] == 34
    assert grouped["counts"][category] == 34
    ids, cursor = [], ""
    while True:
        page = batch_views.list_batches(category, cursor, policy_key="sec")
        ids.extend(row["id"] for row in page["items"])
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert ids == [f"auto-{i:02}" for i in range(33, -1, -1)]
    assert len(set(ids)) == 34 and "other-category" not in ids


def test_personal_drawer_filters_items_and_counts_without_deleting_background():
    from uuid import uuid4

    from iirp.api.schemas import CollectionInput
    from iirp.db import session
    from iirp.jobs import batch_views
    from iirp.models import Batch
    values = CollectionInput.model_validate({"request_id": str(uuid4()), "kind": "sec_latest"}).model_dump(mode="json")
    manual = batches.create_collection(values)
    with session() as s, s.begin():
        auto, _ = batches._create(s, {**values, "request_id": str(uuid4())}, trigger="automatic", policy_key="sec")
        auto_id = auto.id
    personal = batch_views.list_batches("active", view="personal")
    assert [item["id"] for item in personal["items"]] == [manual["batch_id"]]
    assert personal["counts"]["running"] + personal["counts"]["waiting"] == 1
    complete = batch_views.list_batches("active")
    assert complete["counts"]["running"] + complete["counts"]["waiting"] == 2
    with session() as s:
        assert s.get(Batch, auto_id) is not None


def _reference_stage(s, batch):
    """The task list's step read one batch at a time (the per-row reads the list replaced)."""
    from iirp.models import ACTIVE
    from sqlalchemy import and_, case, select

    executing = and_(Job.status == "RUNNING", Job.lease_token.is_not(None), Job.lease_until > now())
    scope = s.scalars(
        select(RequestScope).where(RequestScope.batch_id == batch.id).order_by(
            select(BatchJob.job_id).join(Job, Job.id == BatchJob.job_id)
            .where(BatchJob.scope_id == RequestScope.id, BatchJob.active.is_(True), executing)
            .exists().desc(),
            RequestScope.symbol,
        ).limit(1)
    ).first()
    if scope is None:
        return None
    job = s.scalars(
        select(Job).join(BatchJob, BatchJob.job_id == Job.id)
        .where(BatchJob.scope_id == scope.id, BatchJob.active.is_(True), Job.status.in_(ACTIVE))
        .order_by(case((executing, 0), else_=1), Job.priority, Job.created_at).limit(1)
    ).first()
    return batch_views.scope_progress(
        scope, [job] if job else [], planning_error=batch.planning_error,
        planning_retry_at=batch.planning_retry_at, batch_status=batch.status,
    )["stage"]


def _mixed_batches(stamp, count):
    """Batches with no tickers, idle tickers, waiting, retrying, live and expired leases."""
    kinds = ("market_history", "sec_latest", "market_quotes", "event_dates")
    with session() as s, s.begin():
        for i in range(count):
            status = ("RUNNING", "QUEUED", "PAUSED", "SUCCEEDED", "PARTIAL", "RETRY_WAIT")[i % 6]
            s.add(Batch(id=f"mix-{i:02}", request_id=f"mix-{i}", scope_key=f"mix-{i}", kind=kinds[i % 4],
                title="合成混合", params={}, status=status, created_at=stamp - timedelta(minutes=i),
                trigger="automatic" if i % 5 == 0 else "manual", policy_key="sec" if i % 5 == 0 else None))
        s.flush()
        for i in range(count):
            for k in range(i % 4):
                scope_id = f"mix-{i:02}-{k}"
                s.add(RequestScope(id=scope_id, batch_id=f"mix-{i:02}", symbol=("ORCL", "AAPL", "^GSPC")[k],
                    status=("RUNNING", "WAITING", "READY")[(i + k) % 3]))
                s.flush()
                for j in range((i + k) % 3 + 1):
                    name = f"{scope_id}-{j}"
                    shape = (i * 7 + k * 3 + j) % 5
                    status = ("RUNNING", "RUNNING", "QUEUED", "RETRY_WAIT", "SUCCEEDED")[shape]
                    s.add(Job(id=name, kind=("market_history", "sec_discover", "market_quote")[j % 3],
                        title=name, target={"symbol": "ORCL", "form": "10-K"}, idempotency_key=name,
                        status=status, priority=(i + j) % 3,
                        lease_token=name if status == "RUNNING" else None,
                        lease_until=stamp + timedelta(minutes=5 if shape == 0 else -1)
                        if status == "RUNNING" else None,
                        available_at=stamp + timedelta(minutes=j)))
                    s.flush()
                    s.add(BatchJob(scope_id=scope_id, job_id=name, active=(i + j) % 4 != 3))


def test_list_steps_and_counts_match_the_per_batch_reads_in_a_fixed_number_of_statements():
    from iirp.db import engine
    from sqlalchemy import event, func, select

    stamp = now()
    _mixed_batches(stamp, 60)
    sent = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        sent.append(statement)

    event.listen(engine(), "before_cursor_execute", capture)
    try:
        listed = {category: batch_views.list_batches(category)
                  for category in ("all", "running", "waiting", "attention", "history")}
    finally:
        event.remove(engine(), "before_cursor_execute", capture)
    second = batch_views.list_batches("all", listed["all"]["next_cursor"])
    rows = [row for page in [*listed.values(), second] for row in page["items"]]
    assert len(listed["all"]["items"]) == 50 and {row["stage"] for row in rows} - {None}
    newest = [row["id"] for row in listed["all"]["items"] + second["items"]]
    assert newest == [f"mix-{i:02}" for i in range(60)] and not second["next_cursor"]
    assert all(row["history_count"] == 1 for row in listed["all"]["items"] + second["items"])
    by_policy = batch_views.list_batches("waiting", policy_key="sec")["items"]
    assert by_policy and all(row["policy_key"] == "sec" and row["history_count"] == 1 for row in by_policy)
    with session() as s:
        activity = batch_views._batch_activity_status()
        states = dict(s.execute(select(Batch.id, activity)).all())
        for row in rows:
            assert row["stage"] == _reference_stage(s, s.get(Batch, row["id"])), row["id"]
            assert row["activity_status"] == states[row["id"]], row["id"]
        # Nothing is dismissed or a week old here, so each tab is its activity states.
        tabs = {"running": ["RUNNING", "PAUSE_REQUESTED", "CANCEL_REQUESTED"],
                "waiting": ["QUEUED", "WAITING", "RETRY_WAIT"],
                "attention": ["PAUSED", "FAILED", "PARTIAL"], "history": ["SUCCEEDED", "CANCELLED"]}
        expected = {category: s.scalar(select(func.count()).select_from(Batch).where(
            Batch.trigger != "guest", activity.in_(states))) for category, states in tabs.items()}
    assert all(page["counts"] == expected for page in listed.values())
    assert sum(expected.values()) == 60 and all(expected.values())
    # Each list reads its rows, counts and summaries in the same few statements at any size.
    assert len(sent) <= 5 * 8
