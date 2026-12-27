"""Guests' requests for work (``iirp.guest.requests``): saved by the guest process on the real
guest role, carried out by the worker's executor on the owner's role, limited, ranked after the
owner's work and removed with the sandbox.

Disposable iirp_v1_test_* database; the guest role is created on the temporary test server and
dropped afterwards. Logins and codes are synthetic; no job runs, so nothing reaches a provider.
"""

import uuid
from datetime import timedelta

import pytest
from iirp import db, dbroles
from iirp.analysis.calendar import ET
from iirp.db import engine, session
from iirp.guest import DAILY_LIMITS, MAX_GUEST_JOBS, MAX_OPEN_REQUESTS, cleanup, requests
from iirp.jobs import queue
from iirp.jobs.batch_views import list_batches
from iirp.jobs.batches import demand_priority
from iirp.models import (
    Batch,
    BatchJob,
    GuestRef,
    GuestRequest,
    GuestSandbox,
    GuestUsage,
    Job,
    RequestScope,
    Subscription,
    now,
)
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database
from tests.test_guest_role import PASSWORD, guest_role, guest_url
from tests.test_guest_sandbox import A, B, as_guest, shift
from tests.test_guest_watchlist import client, code, guest_process

# The guest database role is server-wide: files that use it run one after another.
pytestmark = pytest.mark.xdist_group("guest_role")

__all__ = ["clean_lifecycle", "guest_process", "guest_role", "lifecycle_database"]
REFRESH = "/api/v1/prices/refresh"


def ask(guest, symbol="AAPL"):
    answer = guest.post(REFRESH, json={"symbol": symbol})
    assert answer.status_code == 202, answer.text
    assert answer.headers[requests.HEADER] == answer.json()["id"]
    return answer.json()


def carried_out(guest_process, limit=requests.BATCH):
    """Run the worker's executor once, on the owner's role, and switch back to the guest."""
    guest_process(False)
    try:
        return requests.run(limit)
    finally:
        guest_process()


def owner_scalar(statement, **params):
    with engine().connect() as connection:
        return connection.scalar(text(statement), params)


def test_a_guest_asks_and_the_worker_does_what_the_owner_route_does(guest_process):
    guest_process()
    a, b, anonymous = client(A), client(B), client()
    refused = anonymous.post(REFRESH, json={"symbol": "AAPL"})
    assert refused.status_code == 403 and code(refused) == "guest.identity_required"
    asked = ask(a)
    assert (asked["kind"], asked["status"], asked["reply"]) == ("refresh", "queued", None)
    # The same request again, still open, is the first.
    assert ask(a)["id"] == asked["id"]
    assert a.get(f"/api/v1/guest/requests/{asked['id']}").json()["status"] == "queued"
    assert b.get(f"/api/v1/guest/requests/{asked['id']}").status_code == 404
    assert anonymous.get(f"/api/v1/guest/requests/{asked['id']}").status_code == 404
    assert a.get(REFRESH, params={"symbol": "AAPL"}).json()["status"] == "idle"

    assert carried_out(guest_process) == 1
    done = a.get(f"/api/v1/guest/requests/{asked['id']}").json()
    assert done["status"] == "done" and done["message"] is None
    assert done["reply"]["symbol"] == "AAPL" and done["reply"]["accepted"] is True
    assert done["reply"]["status"] == "queued"
    # The guest reads their own update; another guest and the owner do not.
    assert a.get(REFRESH, params={"symbol": "AAPL"}).json()["status"] == "queued"
    assert b.get(REFRESH, params={"symbol": "AAPL"}).json()["status"] == "idle"

    guest_process(False)
    with session() as s:
        batch = s.scalar(select(Batch))
        sandbox = s.scalar(select(GuestSandbox.id))
        assert batch.trigger == "guest" and batch.request_id.startswith(f"guest-{sandbox}-")
        assert s.scalars(select(GuestRef.kind)).all() == ["batch"]
        assert demand_priority(batch) == requests.GUEST_TIER
    owner = client()
    assert owner.get(REFRESH, params={"symbol": "AAPL"}).json()["status"] == "idle"
    assert owner.get(f"/api/v1/guest/requests/{asked['id']}").status_code == 404
    assert list_batches(view="all")["items"] == []
    # The owner's own update is not held back by the guest's cooldown.
    mine = owner.post(REFRESH, json={"symbol": "AAPL"})
    assert mine.status_code == 202 and mine.json()["accepted"] is True
    with session() as s:
        assert sorted(s.scalars(select(Batch.trigger))) == ["guest", "manual"]


def test_a_guest_reads_only_automatic_batches_and_their_own(guest_process):
    with session() as s, s.begin():
        for trigger in ("manual", "automatic", "guest"):
            s.add(Batch(request_id=f"{trigger}-1", scope_key=trigger, kind="market_history",
                        title=trigger, params={}, trigger=trigger))
    guest_process()
    ask(client(A))
    carried_out(guest_process)
    with as_guest(db.engine(), A) as s:
        assert sorted(s.scalars(select(Batch.trigger))) == ["automatic", "guest"]
    with as_guest(db.engine(), B) as s:
        assert s.scalars(select(Batch.trigger)).all() == ["automatic"]
        assert s.scalar(select(func.count()).select_from(GuestRequest)) == 0
        assert s.scalar(select(func.count()).select_from(GuestRef)) == 0
    guest_process(False)
    with session() as s:
        assert s.scalar(select(func.count()).select_from(Batch)) == 4


def test_a_guest_has_three_requests_open_at_a_time(guest_process):
    guest_process()
    a = client(A)
    for symbol in ("AAA", "BBB", "CCC")[:MAX_OPEN_REQUESTS]:
        ask(a, symbol)
    busy = a.post(REFRESH, json={"symbol": "DDD"})
    assert busy.status_code == 409 and code(busy) == "guest.busy"
    # One of a guest's requests a round; started, their batches are still open: the next waits
    # in the worker as well.
    assert [carried_out(guest_process) for _ in range(MAX_OPEN_REQUESTS)] == [1, 1, 1]
    waiting = ask(a, "DDD")
    assert carried_out(guest_process) == 0
    assert a.get(f"/api/v1/guest/requests/{waiting['id']}").json()["status"] == "queued"
    with engine().begin() as connection:
        connection.execute(update(Batch).values(status="SUCCEEDED"))
    assert carried_out(guest_process) == 1


def test_daily_limits_count_per_guest_and_us_eastern_day(guest_process):
    day = now().astimezone(ET).date()
    with session() as s, s.begin():
        s.add(GuestUsage(principal=A, day=day, kind="new_ticker",
                         count=DAILY_LIMITS["new_ticker"]))
        s.add(GuestUsage(principal=A, day=day - timedelta(days=1), kind="requests", count=99))
    guest_process()
    over = ask(client(A))
    fine = ask(client(B))
    carried_out(guest_process)
    refused = client(A).get(f"/api/v1/guest/requests/{over['id']}").json()
    assert refused["status"] == "refused"
    assert refused["message"] == {"code": "guest.daily_limit",
                                  "params": {"limit": DAILY_LIMITS["new_ticker"]}}
    assert client(B).get(f"/api/v1/guest/requests/{fine['id']}").json()["status"] == "done"
    guest_process(False)
    with session() as s:
        counts = {(row.principal, row.kind): row.count
                  for row in s.scalars(select(GuestUsage).where(GuestUsage.day == day))}
    assert counts == {(A, "new_ticker"): DAILY_LIMITS["new_ticker"], (B, "new_ticker"): 1,
                      (B, "requests"): 1}


def active_job(kind="market_history"):
    return Job(kind=kind, title=kind, target={"n": uuid.uuid4().hex},
               idempotency_key=uuid.uuid4().hex, status="QUEUED")


def test_guests_wait_while_their_jobs_fill_their_share(guest_process):
    guest_process()
    ask(client(B))
    guest_process(False)
    with session() as s, s.begin():
        sandbox = s.scalar(select(GuestSandbox.id))
        for _ in range(MAX_GUEST_JOBS):
            job = active_job()
            s.add(job)
            s.flush()
            s.add(GuestRef(sandbox_id=sandbox, kind="job", ref_id=job.id))
    guest_process()
    queued = ask(client(A))
    assert carried_out(guest_process) == 0
    assert client(A).get(f"/api/v1/guest/requests/{queued['id']}").json()["status"] == "queued"
    with engine().begin() as connection:
        connection.execute(update(Job).values(status="SUCCEEDED"))
    assert carried_out(guest_process) == 2


def test_sec_requests_go_one_at_a_time_for_all_guests(guest_process, monkeypatch):
    def lookup(_payload):
        with session() as s, s.begin():
            job = active_job("sec_identity")
            s.add(job)
            s.flush()
            return {"job_id": job.id}

    monkeypatch.setitem(requests.KINDS, "refresh", requests.Kind(lookup, "sec", sec=True))
    guest_process()
    first, second = ask(client(A)), ask(client(B))
    assert carried_out(guest_process) == 1
    assert client(B).get(f"/api/v1/guest/requests/{second['id']}").json()["status"] == "queued"
    reply = client(A).get(f"/api/v1/guest/requests/{first['id']}").json()["reply"]
    guest_process(False)
    with session() as s:
        job = s.get(Job, reply["job_id"])
        # A job a guest's request makes waits after the owner's work, kept as automatic work.
        assert (job.trigger, job.priority) == ("automatic", requests.GUEST_TIER)
    with engine().begin() as connection:
        connection.execute(update(Job).values(status="SUCCEEDED"))
    assert carried_out(guest_process) == 1


def test_the_queue_serves_guests_after_the_owner_and_the_daily_updates():
    """Manual work, then the daily quotes, then guests', then automatic backfill; a guest's
    running work holds no lane the way the owner's manual work does."""
    with session() as s, s.begin():
        jobs = {}
        for name, trigger, kind in (("backfill", "automatic", "market_history"),
                                    ("guest", "guest", "market_history"),
                                    ("daily", "automatic", "market_quotes"),
                                    ("manual", "manual", "market_history")):
            batch = Batch(request_id=name, scope_key=name, kind=kind, title=name,
                          params={"tickers": [name]}, trigger=trigger, status="QUEUED")
            s.add(batch)
            s.flush()
            scope = RequestScope(batch_id=batch.id, symbol=name.upper())
            job = jobs[name] = active_job()
            s.add_all([scope, job])
            s.flush()
            s.add(BatchJob(scope_id=scope.id, job_id=job.id, active=True))
    order = []
    for _ in range(4):
        claimed = queue.claim({"market_history"})
        order.append(next(name for name, job in jobs.items() if job.id == claimed.id))
        if order[-1] != "guest":
            with engine().begin() as connection:
                connection.execute(update(Job).where(Job.id == claimed.id)
                                   .values(status="SUCCEEDED", lease_token=None))
    assert order == ["manual", "daily", "guest", "backfill"]


@pytest.mark.parametrize("planned", [True, False])
def test_the_cleanup_cancels_then_removes_what_requests_made(guest_process, planned):
    guest_process()
    asked = ask(client(A))
    carried_out(guest_process)
    guest_process(False)
    with session() as s:
        sandbox = s.scalar(select(GuestSandbox.id))
        made = s.scalar(select(Batch.id))
    shift(sandbox, timedelta(hours=3, minutes=1))
    # Open, the batch is cancelled and the sandbox waits for the next round.
    assert cleanup.purge() == 0
    with session() as s:
        assert s.get(Batch, made).status == "CANCELLED"
        assert s.get(GuestSandbox, sandbox) is not None
    if planned:
        # The planner takes the batch's signal within a round.
        with engine().begin() as connection:
            connection.execute(text("DELETE FROM batch_plan_signal"))
    assert cleanup.purge() == 1
    with session() as s:
        left = s.get(Batch, made)
        # Not removable yet (its signal still waits): still a guest's, hidden from the owner.
        assert left is None if planned else left.trigger == "guest"
        assert s.get(GuestRequest, asked["id"]) is None
        assert s.scalar(select(func.count()).select_from(GuestRef)) == 0
    if not planned:
        assert list_batches(view="all")["items"] == []
        # Once removable and old enough, no sandbox referring to it, it goes.
        with engine().begin() as connection:
            connection.execute(text("DELETE FROM batch_plan_signal"))
            connection.execute(update(Batch).values(
                created_at=func.now() - cleanup.ORPHAN_AGE - timedelta(minutes=1)))
        assert cleanup.orphans() == 1
        with session() as s:
            assert s.get(Batch, made) is None


def guest_batch(s, name, trigger="guest", **values):
    batch = Batch(request_id=name, scope_key=name, kind="market_history", title=name,
                  params={"tickers": [name]}, trigger=trigger, status="QUEUED", **values)
    s.add(batch)
    s.flush()
    scope = RequestScope(batch_id=batch.id, symbol=name.upper())
    s.add(scope)
    s.flush()
    return batch, scope


def test_cancelling_a_guests_batch_keeps_a_job_the_owner_waits_for():
    with session() as s, s.begin():
        batch, scope = guest_batch(s, "guest-quotes")
        shared, own = active_job("market_stock_quotes"), active_job()
        s.add_all([shared, own])
        s.flush()
        s.add_all([BatchJob(scope_id=scope.id, job_id=shared.id, active=True),
                   BatchJob(scope_id=scope.id, job_id=own.id, active=True),
                   Subscription(job_id=shared.id, source="page", active=True)])
    assert cleanup.release([batch.id]) is False
    with session() as s:
        assert s.get(Batch, batch.id).status == "CANCELLED"
        # The owner's page still waits for its quotes; the guest's own work stops.
        assert (s.get(Job, shared.id).status, s.get(Job, own.id).status) == (
            "QUEUED", "CANCELLED")


def test_guests_batches_plan_within_their_share_of_jobs():
    from iirp.jobs.planner import _capacities

    with session() as s, s.begin():
        batch, _ = guest_batch(s, "guest-prices")
        owners, _ = guest_batch(s, "automatic-prices", trigger="automatic")
        s.add(GuestSandbox(id="s" * 36, principal=A, created_at=now(),
                           expires_at=now() + timedelta(hours=3)))
        s.flush()
        s.add(GuestRef(sandbox_id="s" * 36, kind="batch", ref_id=batch.id))
        assert _capacities(s, batch)[0] == [MAX_GUEST_JOBS]
        for _ in range(MAX_GUEST_JOBS - 3):
            job = active_job()
            s.add(job)
            s.flush()
            s.add(GuestRef(sandbox_id="s" * 36, kind="job", ref_id=job.id))
        s.flush()
        assert _capacities(s, batch) == ([3], [3])
        # The owner's automatic work keeps the shared places.
        assert _capacities(s, owners)[0] == [32 - MAX_GUEST_JOBS + 3]


def test_guests_take_turns_and_a_round_keeps_to_its_time(guest_process):
    guest_process()
    first = [ask(client(A), symbol)["id"] for symbol in ("AAA", "BBB")]
    other = ask(client(B), "CCC")["id"]
    assert carried_out(guest_process, limit=2) == 2
    guest_process(False)
    with session() as s:
        started = set(s.scalars(select(GuestRequest.id).where(GuestRequest.status == "done")))
    assert started == {first[0], other}
    assert requests.run(budget=0) == 0


def test_a_request_records_only_what_it_made(guest_process, monkeypatch):
    with session() as s, s.begin():
        owners, _ = guest_batch(s, "owners-batch", trigger="manual")
    monkeypatch.setitem(requests.KINDS, "refresh", requests.Kind(
        lambda _payload: {"batch_id": owners.id}, "new_ticker"))
    guest_process()
    asked = ask(client(A))
    carried_out(guest_process)
    assert client(A).get(f"/api/v1/guest/requests/{asked['id']}").json()["status"] == "done"
    with as_guest(db.engine(), A) as s:
        assert s.scalar(select(func.count()).select_from(GuestRef)) == 0
        assert s.scalars(select(Batch.id)).all() == []


def test_a_guests_batch_no_sandbox_refers_to_is_released():
    with session() as s, s.begin():
        batch, _ = guest_batch(s, "orphan", created_at=now() - cleanup.ORPHAN_AGE * 2)
        young, _ = guest_batch(s, "running-request")
    assert cleanup.orphans() == 1
    with session() as s:
        assert s.get(Batch, batch.id).status == "CANCELLED"
        assert s.get(Batch, young.id).status == "QUEUED"


def test_requests_waiting_ten_minutes_fail(guest_process):
    guest_process()
    asked = ask(client(A))
    guest_process(False)
    with engine().begin() as connection:
        connection.execute(update(GuestRequest).values(
            created_at=func.now() - cleanup.REQUEST_TIMEOUT - timedelta(seconds=1)))
    cleanup.purge()
    guest_process()
    failed = client(A).get(f"/api/v1/guest/requests/{asked['id']}").json()
    assert failed["status"] == "failed" and failed["message"]["code"] == "guest.request_timeout"
    assert carried_out(guest_process) == 0


def test_a_request_near_its_sandbox_end_is_not_started(guest_process):
    guest_process()
    asked = ask(client(A))
    guest_process(False)
    with session() as s:
        sandbox = s.scalar(select(GuestSandbox.id))
    shift(sandbox, timedelta(hours=2, minutes=59, seconds=30))
    assert carried_out(guest_process) == 0
    found = client(A).get(f"/api/v1/guest/requests/{asked['id']}").json()
    assert found["status"] == "refused" and found["message"]["code"] == "guest.sandbox_expired"
    assert owner_scalar("SELECT count(*) FROM batch") == 0


def test_the_probe_checks_requests_and_batches(guest_role):
    from sqlalchemy import create_engine

    dbroles.ensure(PASSWORD)
    guest_engine = create_engine(guest_url())
    try:
        with engine().connect() as connection:
            assert "reads another guest's requests" in dbroles.sandbox_problems(connection)
        with guest_engine.connect() as connection:
            assert dbroles.sandbox_problems(connection) == []
        with engine().begin() as connection:
            connection.execute(text("ALTER TABLE batch DISABLE ROW LEVEL SECURITY"))
        try:
            with guest_engine.connect() as connection:
                assert "no row-level security on batch" in dbroles.sandbox_problems(connection)
        finally:
            with engine().begin() as connection:
                connection.execute(text("ALTER TABLE batch ENABLE ROW LEVEL SECURITY"))
        # A policy wider than automatic and own batches shows guests the owner's.
        with session() as s, s.begin():
            guest_batch(s, "owners", trigger="manual")
        with engine().begin() as connection:
            connection.execute(text("CREATE POLICY wide ON batch FOR SELECT USING (true)"))
        try:
            with guest_engine.connect() as connection:
                assert {"batch policy shows more than guests' own rows",
                        "reads the owner's batches"} <= set(dbroles.sandbox_problems(connection))
        finally:
            with engine().begin() as connection:
                connection.execute(text("DROP POLICY wide ON batch"))
        with guest_engine.connect() as connection:
            assert dbroles.sandbox_problems(connection) == []
        with engine().connect() as connection:
            assert connection.scalar(select(func.count()).select_from(GuestRequest)) == 0
    finally:
        guest_engine.dispose()


@pytest.mark.parametrize("table", ["guest_request", "guest_ref"])
def test_guests_add_requests_and_only_read_what_was_made(guest_process, table):
    guest_process()
    ask(client(A))
    with as_guest(db.engine(), A, writable=True) as s:
        held = {privilege: s.scalar(text("SELECT has_table_privilege(current_user, :t, :p)"),
                                    {"t": table, "p": privilege})
                for privilege in ("INSERT", "UPDATE", "DELETE")}
    assert held == {"INSERT": table == "guest_request", "UPDATE": False, "DELETE": False}


def test_a_guests_request_makes_its_own_batch_in_the_background_too():
    from iirp.guest import REQUEST
    from iirp.jobs.batches import _create

    asked = {"sandbox": "s" * 36, "made": set()}
    token = REQUEST.set(asked)
    try:
        with session() as s, s.begin():
            batch, reused = _create(s, {
                "request_id": "insider-prices-x", "kind": "market_history", "tickers": ["ZQAA"],
                "start_date": "2026-01-02", "end_date": "2026-01-09",
                "purpose": "insider_window"}, trigger="automatic", policy_key="market")
    finally:
        REQUEST.reset(token)
    assert (batch.trigger, reused) == ("guest", False)
    assert batch.request_id == f"guest-{'s' * 36}-insider-prices-x"
    assert asked["made"] == {("batch", batch.id)}


def market_batch(s, name, trigger, codes, **values):
    """A batch of ``codes`` new securities (pending identities), signalled for planning."""
    from datetime import date

    from iirp.jobs.signals import signal_batch
    from iirp.models import Security

    batch = Batch(request_id=name, scope_key=name, kind="market_history", title=name,
                  params={"tickers": []}, trigger=trigger, status="QUEUED", **values)
    s.add(batch)
    s.flush()
    for index in range(codes):
        security = Security(symbol=f"{name.upper()[:4]}{index:02d}")
        s.add(security)
        s.flush()
        s.add(RequestScope(batch_id=batch.id, symbol=security.symbol, security_id=security.id,
                           start_date=date(2026, 1, 2), end_date=date(2026, 1, 9)))
    signal_batch(s, batch.id)
    return batch


def test_planning_keeps_guests_within_their_share_of_jobs():
    from iirp.jobs.planner import plan_tick

    with session() as s, s.begin():
        for guest in range(5):
            market_batch(s, f"gst{guest}", "guest", 30)
        owners = market_batch(s, "ownr", "automatic", 5)
    for _ in range(6):
        plan_tick(time_budget_seconds=5)
    with session() as s:
        assert requests.guest_jobs(s) == MAX_GUEST_JOBS
        # The owner's work is planned as ever.
        assert s.scalar(select(func.count()).select_from(BatchJob).join(
            RequestScope, RequestScope.id == BatchJob.scope_id).where(
            RequestScope.batch_id == owners.id)) == 5


def test_a_job_the_owner_waits_for_is_not_held_back_by_a_guests_batch():
    with session() as s, s.begin():
        _, scope = guest_batch(s, "guest-refresh")
        daily, daily_scope = guest_batch(s, "daily", trigger="automatic")
        daily.kind = "market_quotes"
        shared, other = active_job(), active_job()
        s.add_all([shared, other])
        s.flush()
        s.add_all([BatchJob(scope_id=scope.id, job_id=shared.id, active=True),
                   BatchJob(scope_id=daily_scope.id, job_id=other.id, active=True)])
    claimed = queue.claim({"market_history"})
    assert claimed.id == other.id
    with engine().begin() as connection:
        connection.execute(update(Job).where(Job.id == other.id)
                           .values(status="QUEUED", lease_token=None))
        # The owner's page joins the guest's job (``iirp.jobs.queue.adopt``).
        connection.execute(update(Job).where(Job.id == shared.id).values(priority=-20))
        connection.execute(insert(Subscription).values(job_id=shared.id, source="page"))
    assert queue.claim({"market_history"}).id == shared.id


def test_a_guests_batch_does_not_bring_back_cancelled_work():
    from iirp.jobs.batches import add_job

    target = {"symbol": "ZQCX", "security_id": "x"}
    with session() as s, s.begin():
        _, owners = guest_batch(s, "owners-backfill", trigger="automatic")
        job = add_job(s, owners, "market_identity", target)
        job.status, job.requested_action = "CANCELLED", "batch_cancel"
    with session() as s, s.begin():
        _, scope = guest_batch(s, "guest-asks")
        assert add_job(s, scope, "market_identity", target).status == "CANCELLED"
    with session() as s, s.begin():
        _, again = guest_batch(s, "owner-asks", trigger="manual")
        assert add_job(s, again, "market_identity", target).status == "QUEUED"


def test_orphans_that_cannot_go_yet_do_not_hold_back_the_others():
    from iirp.models import BatchPlanSignal

    old = now() - cleanup.ORPHAN_AGE * 2
    with session() as s, s.begin():
        for index in range(cleanup.BATCH + 5):
            settled, _ = guest_batch(s, f"settled-{index}", created_at=old)
            settled.status = "SUCCEEDED"
            s.add(BatchPlanSignal(batch_id=settled.id, token=str(index)))
        waiting, _ = guest_batch(s, "open-orphan", created_at=old + timedelta(minutes=1))
    assert cleanup.orphans() == 1
    with session() as s:
        assert s.get(Batch, waiting.id).status == "CANCELLED"


def test_a_waiting_request_does_not_hold_back_the_guests_others(guest_process, monkeypatch):
    with session() as s, s.begin():
        s.add(active_job("sec_identity"))
        s.flush()
    monkeypatch.setitem(requests.KINDS, "sec_probe", requests.Kind(
        lambda _payload: {}, "sec", sec=True))
    guest_process()
    a = client(A)
    ask(a, "AAA")
    guest_process(False)
    with session() as s, s.begin():
        sandbox = s.scalar(select(GuestSandbox.id))
        job = s.scalar(select(Job.id).where(Job.kind == "sec_identity"))
        s.add(GuestRef(sandbox_id=sandbox, kind="job", ref_id=job))
        # An SEC request older than the refresh, waiting for another guest's SEC work.
        s.execute(update(GuestRequest).values(created_at=func.now()))
        s.add(GuestRequest(id="r" * 36, sandbox_id=sandbox, kind="sec_probe", request_key="k",
                           payload={}, status="queued", created_at=now() - timedelta(minutes=1)))
    assert requests.run() == 1
    with session() as s:
        assert s.get(GuestRequest, "r" * 36).status == "queued"
        assert s.scalar(select(func.count()).select_from(GuestRequest).where(
            GuestRequest.kind == "refresh", GuestRequest.status == "done")) == 1


def test_turning_market_collection_off_pauses_guests_background_work_too():
    from iirp.jobs.preferences import update_strategy

    with session() as s, s.begin():
        batch, _ = guest_batch(s, "guest-background", policy_key="market")
    update_strategy("market", False)
    with session() as s:
        assert s.get(Batch, batch.id).status == "PAUSED"
    update_strategy("market", True)
    with session() as s:
        assert s.get(Batch, batch.id).status == "QUEUED"


def shared_long_job(s):
    """The owner's automatic batch and a guest's batch linking one long-history job."""
    owners, owners_scope = guest_batch(s, "owners-long", trigger="automatic")
    guests, guests_scope = guest_batch(s, "guest-refresh-long")
    shared = active_job("market_long_history")
    s.add(shared)
    s.flush()
    s.add_all([BatchJob(scope_id=owners_scope.id, job_id=shared.id, active=True),
               BatchJob(scope_id=guests_scope.id, job_id=shared.id, active=True)])
    return owners, guests, shared


@pytest.mark.parametrize("first", ["owner", "guest"])
def test_a_shared_job_pauses_with_the_owners_paused_batch_and_resumes_with_it(first):
    from iirp.jobs.batches import control_batch

    with session() as s, s.begin():
        owners, guests, shared = shared_long_job(s)
    order = [owners, guests] if first == "owner" else [guests, owners]
    control_batch(order[0].id, "pause")
    with session() as s:
        # The other batch still wants it.
        assert s.get(Job, shared.id).status == "QUEUED"
    control_batch(order[1].id, "pause")
    with session() as s:
        # Nobody runs it while the owner's collection is off, whichever paused last.
        job = s.get(Job, shared.id)
        assert (job.status, job.requested_action) == ("PAUSED", "batch_pause")
    control_batch(owners.id, "resume")
    with session() as s:
        assert s.get(Job, shared.id).status == "QUEUED"


def test_a_guests_cleanup_pauses_a_job_the_owners_paused_batch_will_want():
    from iirp.jobs.batches import control_batch

    with session() as s, s.begin():
        owners, guests, shared = shared_long_job(s)
    control_batch(owners.id, "pause")
    # The guest's sandbox goes while the owner's batch is paused: the job pauses, not stops.
    cleanup.release([guests.id])
    with session() as s:
        assert s.get(Batch, guests.id).status == "CANCELLED"
        job = s.get(Job, shared.id)
        assert (job.status, job.requested_action) == ("PAUSED", "batch_pause")
    control_batch(owners.id, "resume")
    with session() as s:
        assert s.get(Job, shared.id).status == "QUEUED"
        assert s.get(BatchJob, (s.scalar(select(RequestScope.id).where(
            RequestScope.batch_id == owners.id)), shared.id)).active


def test_a_guests_batch_leaves_a_shared_jobs_rank_to_its_link():
    from iirp.jobs.batches import add_job

    target = {"symbol": "ZQRK", "security_id": "y"}
    with session() as s, s.begin():
        _, owners = guest_batch(s, "owners-backfill-rank", trigger="automatic")
        assert add_job(s, owners, "market_identity", target).priority == 30
    with session() as s, s.begin():
        _, scope = guest_batch(s, "guest-rank")
        assert add_job(s, scope, "market_identity", target).priority == 30


def test_a_partial_guest_batch_still_counts_its_active_jobs():
    with session() as s, s.begin():
        batch, scope = guest_batch(s, "guest-partial")
        batch.status = "PARTIAL"
        job = active_job()
        s.add(job)
        s.flush()
        s.add(BatchJob(scope_id=scope.id, job_id=job.id, active=True))
        s.flush()
        assert requests.guest_jobs(s) == 1


def page_asks(principal, symbols):
    """A guest's page read asking for due quotes, then the gate's step after the read."""
    from iirp.db import PRINCIPAL
    from iirp.guest import ASKED
    from iirp.market.stock_quotes import request_stock_quotes

    tokens, asked = (PRINCIPAL.set(principal), ASKED.set(set())), None
    try:
        # The read's own transaction stays read-only.
        with session() as s, s.begin():
            assert request_stock_quotes(s, symbols) == []
        asked = ASKED.get()
        if asked:
            requests.ask_later(asked)
    finally:
        PRINCIPAL.reset(tokens[0])
        ASKED.reset(tokens[1])
    return asked


def test_a_page_asks_a_guests_quotes_as_one_request_a_minute(guest_process):
    guest_process()
    # Reading does not open a sandbox: nothing is asked before a first save.
    assert page_asks(A, ["AAPL"]) == set()
    assert client(A).post("/api/v1/watchlist", json={"ticker": "AAPL"}).status_code == 200
    for principal, symbols in ((A, ["AAPL", "MSFT"]), (A, ["MSFT", "NVDA"]),
                               (A, ["AAPL"]), (None, ["AAPL"])):
        page_asks(principal, symbols)
    guest_process(False)
    with session() as s:
        asked = [row.payload["body"]["symbols"] for row in s.scalars(
            select(GuestRequest).order_by(GuestRequest.created_at))]
    assert asked == [["AAPL", "MSFT"], ["NVDA"]]
    assert [requests.run(), requests.run()] == [1, 1]
    with session() as s:
        jobs = s.scalars(select(Job)).all()
        assert {(job.kind, job.priority) for job in jobs} == {
            ("market_stock_quotes", requests.GUEST_TIER)}
        assert set(s.scalars(select(Subscription.source))) == {"guest"}
        assert {ref.ref_id for ref in s.scalars(select(GuestRef))} == {job.id for job in jobs}
        # A guest's quotes hold no lane the way a page of the owner's does.
        assert not set(s.scalars(queue._manual_links())) & {job.id for job in jobs}
    # The owner's page asking for the same quotes makes the job the owner's.
    from iirp.market.stock_quotes import request_stock_quotes

    with session() as s, s.begin():
        joined = set(request_stock_quotes(s, ["AAPL"]))
    with session() as s:
        job = s.get(Job, joined.pop())
        assert job.priority == -20 and s.get(Subscription, (job.id, "page")).active
        assert job.id in set(s.scalars(queue._manual_links()))


def test_the_owner_takes_over_a_guests_classification_refresh(guest_process):
    guest_process()
    route = "/api/v1/securities/ZZQX/classification"
    asked = client(A).post(f"{route}/refresh")
    assert asked.status_code == 202, asked.text
    carried_out(guest_process)
    # The guest reads it on its way.
    assert client(A).get(route).json()["refresh"] == "pending"
    guest_process(False)
    with session() as s:
        job = s.scalar(select(Job).where(Job.kind == "market_identity"))
        assert job.priority == requests.GUEST_TIER
    # The owner's page reads "needed" (only a guest waits for that refresh) and asks, as the
    # page does; the asking takes the guest's job over instead of making a second one.
    owner = client()
    assert owner.get(route).json()["refresh"] == "needed"
    taken = owner.post(f"{route}/refresh")
    assert taken.status_code == 202 and taken.json()["refresh"] == "pending"
    assert owner.get(route).json()["refresh"] == "pending"
    with session() as s:
        assert s.scalars(select(Job.id).where(Job.kind == "market_identity")).all() == [job.id]
        job = s.get(Job, job.id)
        assert job.priority == -10 and s.get(Subscription, (job.id, "page")).active


def test_a_paused_guests_batch_leaves_the_owners_trade_prices_to_the_owner(guest_process):
    from iirp.jobs.batches import control_batch
    from iirp.jobs.queue import guests_only

    with session() as s, s.begin():
        batch, scope = guest_batch(s, "guest-background-prices", policy_key="market")
        job = active_job()
        s.add(job)
        s.flush()
        s.add(BatchJob(scope_id=scope.id, job_id=job.id, active=True))
    control_batch(batch.id, "pause")
    with session() as s:
        assert s.get(Job, job.id).status == "PAUSED"
        assert guests_only(s, job.id)


def test_a_guests_trade_prices_count_their_codes_and_stay_theirs(guest_process):
    guest_process()
    items = [{"ticker": f"ZQ{index:02d}", "date": "2026-01-02"} for index in range(31)]
    many = client(A).post("/api/v1/insider/prices", json={"n": 5, "items": items})
    few = client(B).post("/api/v1/insider/prices", json={"n": 5, "items": items[:2]})
    assert many.status_code == few.status_code == 202
    carried_out(guest_process)
    refused = client(A).get(f"/api/v1/guest/requests/{many.json()['id']}").json()
    assert refused["status"] == "refused" and refused["message"]["code"] == "guest.daily_limit"
    done = client(B).get(f"/api/v1/guest/requests/{few.json()['id']}").json()
    assert done["status"] == "done", done
    guest_process(False)
    with session() as s:
        assert s.scalar(select(GuestUsage.count).where(
            GuestUsage.principal == B, GuestUsage.kind == "new_ticker")) == 2


def test_a_guest_reads_only_their_own_sec_lookups(guest_process, monkeypatch):
    from iirp.jobs import providers

    monkeypatch.setattr(providers, "sec_configured", lambda: True)
    guest_process()
    asked = client(A).post("/api/v1/insider/lookup", json={"query": "Synthetic Holdings"})
    assert asked.status_code == 202, asked.text
    carried_out(guest_process)
    done = client(A).get(f"/api/v1/guest/requests/{asked.json()['id']}").json()
    assert done["status"] == "done" and done["reply"]["status"] == "QUEUED"
    job_id = done["reply"]["job_id"]
    assert client(A).get(f"/api/v1/insider/lookup/{job_id}").json()["job_id"] == job_id
    assert client(B).get(f"/api/v1/insider/lookup/{job_id}").status_code == 404
    guest_process(False)
    assert client().get(f"/api/v1/insider/lookup/{job_id}").status_code == 200
    with session() as s:
        assert s.get(Job, job_id).priority == requests.GUEST_TIER


def test_the_owner_takes_over_jobs_a_guests_refresh_planned(guest_process):
    from iirp.jobs.planner import plan_tick
    from iirp.market.classification import request_refresh
    from iirp.market.stock_quotes import KIND, request_stock_quotes
    from iirp.models import Security

    with session() as s, s.begin():
        s.add_all([Security(symbol="AAPL", status="VERIFIED"), Security(symbol="ZQID")])
    guest_process()
    ask(client(A), "AAPL")
    ask(client(A), "ZQID")
    carried_out(guest_process)
    carried_out(guest_process)
    guest_process(False)
    plan_tick(time_budget_seconds=5)
    with session() as s:
        quote = s.scalar(select(Job).where(Job.kind == KIND))
        identity = s.scalar(select(Job).where(Job.kind == "market_identity"))
        assert quote.priority == identity.priority == requests.GUEST_TIER
        assert quote.id not in set(s.scalars(queue._manual_links()))
    # The owner opens the same stock, and asks for the other's classification.
    with session() as s, s.begin():
        assert request_stock_quotes(s, ["AAPL"]) == [quote.id]
        assert request_refresh(s, "ZQID")["refresh"] == "pending"
    with session() as s:
        for job, priority in ((s.get(Job, quote.id), -20), (s.get(Job, identity.id), -10)):
            assert job.priority == priority and s.get(Subscription, (job.id, "page")).active
        assert quote.id in set(s.scalars(queue._manual_links()))
        sandbox = s.scalar(select(GuestSandbox.id))
    # The guest's sandbox goes: what the owner waits for keeps running.
    shift(sandbox, timedelta(hours=3, minutes=1))
    cleanup.purge()
    with session() as s:
        assert s.get(Job, quote.id).status == s.get(Job, identity.id).status == "QUEUED"


def test_the_owner_asks_for_trade_prices_only_guests_are_fetching(guest_process):
    from iirp.analysis.insider_windows import request_trade_prices
    from iirp.jobs.planner import plan_tick

    items = [{"ticker": "ZQTP", "date": "2026-01-02"}]
    guest_process()
    asked = client(A).post("/api/v1/insider/prices",
                           json={"n": 5, "items": items, "foreground": True})
    assert asked.status_code == 202
    carried_out(guest_process)
    guest_process(False)
    plan_tick(time_budget_seconds=5)
    with session() as s:
        assert s.scalar(select(func.count()).select_from(Job).where(
            Job.kind == "market_identity")) == 1
    keys = [{"ticker": "ZQTP", "date": "2026-01-02", "issuer_id": None}]
    with session() as s, s.begin():
        mine = request_trade_prices(s, keys, 5, foreground=True)
    assert mine["requested"] == ["ZQTP"] and len(mine["batch_ids"]) == 1
    with session() as s:
        assert s.get(Batch, mine["batch_ids"][0]).trigger == "manual"


def test_the_owner_takes_over_a_refresh_a_paused_guests_batch_holds(guest_process):
    """The owner turns market collection off while a guest's background batch plans an identity
    refresh, opens the company, the guest's sandbox goes, collection comes back on: the refresh
    runs as the owner's, as their page's own request would."""
    from iirp.jobs.preferences import update_strategy
    from iirp.models import Security

    route = "/api/v1/securities/ZQPA/classification"
    with session() as s, s.begin():
        security = Security(symbol="ZQPA")
        s.add(security)
        s.flush()
        batch, scope = guest_batch(s, "guest-background-identity", policy_key="market")
        job = Job(kind="market_identity", title="ZQPA", idempotency_key=uuid.uuid4().hex,
                  target={"symbol": "ZQPA", "security_id": security.id}, status="QUEUED",
                  priority=requests.GUEST_TIER)
        s.add(job)
        s.flush()
        s.add(BatchJob(scope_id=scope.id, job_id=job.id, active=True))
    update_strategy("market", False)
    with session() as s:
        assert s.get(Job, job.id).status == "PAUSED"
    owner = client()
    assert owner.get(route).json()["refresh"] == "needed"
    assert owner.post(f"{route}/refresh").json()["refresh"] == "pending"
    with session() as s:
        taken = s.get(Job, job.id)
        assert (taken.status, taken.requested_action, taken.priority) == ("QUEUED", None, -10)
        assert s.scalars(select(Job.id).where(Job.kind == "market_identity")).all() == [job.id]
    cleanup.release([batch.id])
    update_strategy("market", True)
    with session() as s:
        assert s.get(Batch, batch.id).status == "CANCELLED"
        assert s.get(Job, job.id).status == "QUEUED"
    assert queue.claim({"market_identity"}).id == job.id


def test_many_requests_in_one_process_are_saved(guest_process, monkeypatch):
    """The driver prepares a statement on the server after a few runs; saving a request still
    finds the open requests' index then."""
    monkeypatch.setattr(requests, "MAX_OPEN_REQUESTS", 12)
    guest_process()
    a = client(A)
    asked = {ask(a, f"CODE{number}")["id"] for number in range(12)}
    assert len(asked) == 12
