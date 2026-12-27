"""Watched companies' overview reads computed ahead: equal to a read, marked stale, scoped."""

from datetime import datetime, time, timedelta

import pytest
from dateutil.relativedelta import relativedelta
from fastapi.testclient import TestClient
from iirp import overview_snapshots as snapshots
from iirp import watchlist
from iirp.analysis.calendar import ET
from iirp.api.app import app
from iirp.db import session
from iirp.insider import entities, prices, summary
from iirp.jobs.queue import claim
from iirp.market.predecessors import issuer_rows
from iirp.models import (
    IssuerPredecessor,
    Job,
    MarketQuote,
    OverviewSnapshot,
    TransactionEvent,
    WatchlistItem,
    now,
)
from sqlalchemy import event, func, select, text

from tests.insider.test_overview import seed
from tests.insider.test_overview_prices import bar, quote
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

COMPANY = "0000000100"
BUSY = snapshots._busy


@pytest.fixture(autouse=True)
def watched(monkeypatch):
    # The synthetic filings have no source rows to page; the index and figures are compared.
    monkeypatch.setattr(entities, "_immutable_rows", lambda s, references: [])
    snapshots._last_check = 0.0
    # Reads never wait for the host's disk in tests; the rule is tested on its own.
    monkeypatch.setattr(snapshots, "_busy", lambda s: None)
    with session() as s, s.begin():
        seed(s, code="S", price="10", shares="100", day=today() - timedelta(days=10),
             accepted=now() - timedelta(days=9))
        quote(s, "TEST", "10")
        s.add(WatchlistItem(ticker="TEST", added_at=now()))


def today():
    return now().astimezone(ET).date()


def history_query(day=None):
    return snapshots.params("history", datetime.combine(day or today(), datetime.min.time(), ET)
                            + timedelta(hours=12))


def compute():
    """Queue, claim and run one company's read as the worker does; its read time."""
    with session() as s, s.begin():
        snapshots.request(COMPANY, "TEST", s)
    job = claim({snapshots.KIND})
    assert snapshots.run(job, lambda: False) is True
    with session() as s:
        return s.get(OverviewSnapshot, (COMPANY, "summary")).read_at


def get(path, **query):
    with TestClient(app) as client:
        response = client.get(path, params=query)
    assert response.status_code == 200
    return response.headers.get(snapshots.HEADER), response.json()


def history():
    return get(f"/api/v1/companies/{COMPANY}", **history_query())


def summary_read():
    return get(f"/api/v1/companies/{COMPANY}/insider-summary", months=6)


def stale_now():
    """The history and summary blocks' staleness (the price blocks' inputs are the prices)."""
    with session() as s:
        return {row.block: not snapshots.current(s, row, now())
                for row in s.scalars(select(OverviewSnapshot))
                if not snapshots.priced(row.block)}


def test_the_snapshot_is_the_read_at_its_time(monkeypatch):
    read_at = compute()
    header, saved = summary_read()
    assert header == "current" and saved["as_of"] == read_at.isoformat()
    header, saved_history = history()
    assert header == "current"
    # The same reads computed at the snapshots' times.
    monkeypatch.setattr(snapshots, "lookup", lambda *args, **kwargs: None)
    monkeypatch.setattr(summary, "now", lambda: read_at)
    assert summary_read() == (None, saved)
    frozen = datetime.fromisoformat(saved_history["data"]["as_of"])
    monkeypatch.setattr(entities, "now", lambda: frozen)
    _, live = history()
    for read in (live, saved_history):
        read["data"].pop("session_id")
    assert live == saved_history and saved_history["items"] == saved_history["data"]["items"]


def test_as_of_is_when_the_data_was_read_not_the_request():
    read_at = compute()
    with session() as s, s.begin():
        seed(s, code="P", price="10", shares="5", owners=("0000000300",),
             day=today() - timedelta(days=1), accepted=now())
    # A read only reads the snapshot; the scheduler's next check marks it stale.
    assert summary_read()[0] == "current"
    with session() as s, s.begin():
        snapshots.schedule(s)
    header, data = summary_read()
    # Stale: the new filing is not in it, and its time stays before the filing.
    assert header == "stale" and data["as_of"] == read_at.isoformat() and data["buy"]["trades"] == 0
    header, page = history()
    with session() as s:
        frozen = s.get(OverviewSnapshot, (COMPANY, "history")).read_at
    assert header == "stale" and page["data"]["total"] == 1
    assert datetime.fromisoformat(page["data"]["as_of"]) == frozen <= read_at + timedelta(seconds=5)
    with session() as s:
        assert s.scalar(select(Job.target).where(Job.kind == snapshots.KIND,
                                                 Job.status == "QUEUED")) == {
            "issuer_id": COMPANY, "ticker": "TEST"}


def test_a_new_filing_makes_it_stale():
    compute()
    assert stale_now() == {"history": False, "summary": False}
    with session() as s, s.begin():
        seed(s, code="S", owners=("0000000301",), day=today() - timedelta(days=30),
             accepted=now() - timedelta(days=20))
    assert stale_now() == {"history": True, "summary": True}


def old_events(s, issuer_id, at):
    """The signature's statement before it was read one issuer at a time."""
    start = datetime.combine(at.astimezone(ET).date() - relativedelta(months=6), time(), ET)
    day = func.date(func.timezone("America/New_York", TransactionEvent.accepted_at))
    newest, count = s.execute(select(func.max(TransactionEvent.accepted_at), func.count())
                              .where(issuer_rows(s, issuer_id, day=day),
                                     TransactionEvent.accepted_at >= start)).one()
    return [newest.isoformat() if newest else None, count]


def test_the_trade_signature_with_predecessors_is_the_single_statements():
    at = now()
    effective = today() - timedelta(days=40)
    with session() as s, s.begin():
        for old in ("0000000701", "0000000702"):
            for offset in (10, 38, 42, 60, 300):  # Days before now; the window is six months.
                seed(s, issuer=old, ticker=None, owners=("0000000301",),
                     day=today() - timedelta(days=offset), accepted=at - timedelta(days=offset))
            s.add(IssuerPredecessor(predecessor_id=old, successor_id=COMPANY, effective_date=effective,
                                    source="succession_filing", evidence={}, recorded_at=at))
        seed(s, issuer="0000000703", ticker=None, accepted=at - timedelta(days=1))
    with session() as s:
        s.connection(execution_options={"isolation_level": "AUTOCOMMIT"}).execute(
            text("VACUUM ANALYZE transaction_event"))
    statements = []
    with session() as s, s.begin():
        s.execute(text("SET LOCAL enable_seqscan = off"))
        listen = lambda conn, cursor, sql, params, context, many: statements.append((sql, params))  # noqa: E731
        event.listen(s.connection(), "before_cursor_execute", listen)
        try:
            found = snapshots._events(s, COMPANY, at)
        finally:
            event.remove(s.connection(), "before_cursor_execute", listen)
        assert found == old_events(s, COMPANY, at)
        # Its own row and each predecessor's rows from 41 to 60 days back, before the effective day.
        assert found[1] == 1 + 2 * 2
        reads = [(sql, params) for sql, params in statements if "transaction_event" in sql]
        assert len(reads) == 3
        for sql, params in reads:
            plan = "\n".join(s.connection().exec_driver_sql("EXPLAIN " + sql, params).scalars())
            assert "Index Only Scan using ix_event_issuer_accepted" in plan and "Bitmap" not in plan
    with session() as s:
        assert snapshots._events(s, "0000000999", at) == [None, 0]


def test_a_24_hour_price_cache_makes_it_stale():
    compute()
    with session() as s, s.begin():
        bar(s, "TEST", "10", day=today() - timedelta(days=10))
    assert stale_now() == {"history": True, "summary": True}


def test_a_changed_price_check_setting_makes_it_stale(monkeypatch):
    compute()
    settings = prices.overview_settings()
    monkeypatch.setattr(prices, "overview_settings",
                        lambda: {**settings, "price_mismatch_ratio": 3})
    assert stale_now() == {"history": True, "summary": True}


def test_a_snapshot_saved_before_a_response_gained_fields_is_stale(monkeypatch):
    compute()
    monkeypatch.setattr(snapshots, "SHAPE", snapshots.SHAPE + 1)
    assert stale_now() == {"history": True, "summary": True}


def test_the_next_day_moves_the_window():
    compute()
    # Just after the next midnight, US Eastern: before the 24-hour expiry.
    later = datetime.combine(today() + timedelta(days=1), time(0, 1), ET)
    with session() as s:
        row = s.get(OverviewSnapshot, (COMPANY, "summary"))
        assert snapshots.current(s, row, now()) and not snapshots.current(s, row, later)
    # The page asks for the new day's range: the history computes; the summary is stale.
    assert snapshots.lookup("history", COMPANY, history_query(later.astimezone(ET).date()),
                            at=later) is None
    assert snapshots.lookup("summary", COMPANY, {"months": 6}, at=later)[1] is True


def test_a_quote_crossing_the_check_makes_it_stale_and_a_smaller_move_does_not():
    compute()

    def move(value):
        with session() as s, s.begin():
            row = s.get(MarketQuote, "TEST")
            row.data = {**row.data, "value": value, "regular_value": value}
        return stale_now()

    # The filed 10.00 against the quote: 50 passes the 10x check, 100 fails it.
    assert move("50") == {"history": False, "summary": False}
    assert move("100") == {"history": True, "summary": True}


def test_other_parameters_and_unwatched_companies_compute():
    compute()
    assert get(f"/api/v1/companies/{COMPANY}/insider-summary", months=3)[0] is None
    query = history_query()
    assert get(f"/api/v1/companies/{COMPANY}", **{**query, "limit": 50})[0] is None
    assert get(f"/api/v1/companies/{COMPANY}", **{**query, "action": "buy"})[0] is None
    with session() as s, s.begin():
        watchlist.remove(s, "TEST")
    assert summary_read()[0] is None and history()[0] is None


def test_a_code_no_longer_watched_is_not_read_again():
    compute()
    with session() as s, s.begin():
        # Removed some other way than the watchlist's own removal, its snapshot out of date.
        s.delete(s.get(WatchlistItem, "TEST"))
        for row in s.scalars(select(OverviewSnapshot)):
            row.inputs = {**row.inputs, "day": "2000-01-01"}
    with session() as s, s.begin():
        snapshots.schedule(s)
    with session() as s:
        assert s.scalar(select(Job.id).where(Job.kind == snapshots.KIND,
                                             Job.status == "QUEUED")) is None
        assert s.scalars(select(OverviewSnapshot)).all() == []


def test_the_scheduler_queues_one_company_at_a_time():
    with session() as s, s.begin():
        seed(s, issuer="0000000101", ticker="OTHER", owners=("0000000209",),
             day=today() - timedelta(days=3), accepted=now() - timedelta(days=3))
        s.add(WatchlistItem(ticker="OTHER", added_at=now()))
    for _ in range(2):
        snapshots._last_check = 0.0
        with session() as s, s.begin():
            snapshots.schedule(s)
    with session() as s:
        jobs = s.scalars(select(Job).where(Job.kind == snapshots.KIND)).all()
    assert [job.target["ticker"] for job in jobs] == ["TEST"]


def test_a_read_gives_way_to_sec_work(monkeypatch):
    with session() as s, s.begin():
        snapshots.request(COMPANY, "TEST", s)
    job = claim({snapshots.KIND})
    monkeypatch.setattr(snapshots, "_busy", lambda s: ("sec_busy", 60))
    snapshots.run(job, lambda: False)
    with session() as s:
        saved = s.get(Job, job.id)
        assert (saved.status, saved.checkpoint["reason"], saved.lease_token) == (
            "QUEUED", "sec_busy", None)
        assert saved.checkpoint[snapshots.SEC_KEY]["times"] == 1
        assert saved.available_at > now() + timedelta(seconds=50)
        assert s.scalars(select(OverviewSnapshot)).all() == []


def disk(monkeypatch, tmp_path, full):
    """The database server's IO pressure as the read sees it: its tasks stalled ``full`` %."""
    monkeypatch.setattr("iirp.jobs.idle.io_pressure", lambda s: full)


def claim_again(job_id, waited=None):
    """Claim the job once due; ``waited``: seconds its last SEC wait has lasted by then."""
    with session() as s, s.begin():
        job = s.get(Job, job_id)
        job.available_at = now()
        if waited is not None:
            saved = dict(job.checkpoint)
            saved[snapshots.SEC_KEY] = {**saved[snapshots.SEC_KEY], "since": (
                now() - timedelta(seconds=waited)).isoformat()}
            job.checkpoint = saved
    job = claim({snapshots.KIND})
    assert job.id == job_id
    return job


def saved_job(job_id):
    with session() as s:
        return s.get(Job, job_id)


def test_a_read_gives_way_to_sec_work_twice_then_reads(monkeypatch, tmp_path):
    disk(monkeypatch, tmp_path, 1)
    monkeypatch.setattr(snapshots, "_busy", lambda s: ("sec_busy", snapshots.SEC_WAIT))
    with session() as s, s.begin():
        snapshots.request(COMPANY, "TEST", s)
    job = claim({snapshots.KIND})
    assert snapshots.run(job, lambda: False)
    assert saved_job(job.id).checkpoint[snapshots.SEC_KEY]["times"] == 1
    assert snapshots.run(claim_again(job.id, waited=60), lambda: False)
    waiting = saved_job(job.id)
    assert (waiting.status, waiting.checkpoint["reason"]) == ("QUEUED", "sec_busy")
    assert waiting.checkpoint[snapshots.SEC_KEY]["times"] == 2
    assert waiting.checkpoint[snapshots.SEC_KEY]["seconds"] >= 60
    assert snapshots.run(claim_again(job.id, waited=1), lambda: False)
    done = saved_job(job.id)
    assert done.status == "SUCCEEDED" and done.result[snapshots.SEC_KEY]["times"] == 2
    with session() as s:
        assert s.get(OverviewSnapshot, (COMPANY, "summary")) is not None


def test_a_read_that_waited_over_the_limit_for_sec_work_reads(monkeypatch, tmp_path):
    disk(monkeypatch, tmp_path, 1)
    monkeypatch.setattr(snapshots, "_busy", lambda s: ("sec_busy", snapshots.SEC_WAIT))
    with session() as s, s.begin():
        snapshots.request(COMPANY, "TEST", s)
    job = claim({snapshots.KIND})
    assert snapshots.run(job, lambda: False)
    assert snapshots.run(claim_again(job.id, waited=snapshots.SEC_SECONDS + 5), lambda: False)
    done = saved_job(job.id)
    assert done.status == "SUCCEEDED"
    assert done.result[snapshots.SEC_KEY]["times"] == 1
    assert done.result[snapshots.SEC_KEY]["seconds"] > snapshots.SEC_SECONDS


def test_a_busy_disk_still_makes_a_read_wait_after_the_sec_limit(monkeypatch, tmp_path):
    disk(monkeypatch, tmp_path, 1)
    monkeypatch.setattr(snapshots, "_busy", lambda s: ("sec_busy", snapshots.SEC_WAIT))
    with session() as s, s.begin():
        snapshots.request(COMPANY, "TEST", s)
    job = claim({snapshots.KIND})
    assert snapshots.run(job, lambda: False)
    assert snapshots.run(claim_again(job.id, waited=60), lambda: False)
    disk(monkeypatch, tmp_path, snapshots.PRESSURE_FULL_AVG10 + 2)
    for _ in range(3):
        assert snapshots.run(claim_again(job.id), lambda: False)
        waiting = saved_job(job.id)
        assert (waiting.status, waiting.checkpoint["reason"]) == ("QUEUED", "io_pressure")
        assert waiting.available_at > now() + timedelta(seconds=snapshots.PRESSURE_WAIT - 10)
        assert waiting.checkpoint[snapshots.SEC_KEY]["times"] == 2
    disk(monkeypatch, tmp_path, 1)
    assert snapshots.run(claim_again(job.id), lambda: False)
    assert saved_job(job.id).status == "SUCCEEDED"


def test_a_database_wait_keeps_the_sec_waits_and_is_not_counted_as_one(monkeypatch, tmp_path):
    from iirp.jobs import queue

    disk(monkeypatch, tmp_path, 1)
    busy = ["sec_busy", None]
    monkeypatch.setattr(snapshots, "_busy",
                        lambda s: (busy[0], snapshots.SEC_WAIT) if busy[0] else None)
    original = snapshots._compute

    def timeout(s, block, issuer_id, at):
        if block == "summary":
            s.execute(text("SET LOCAL statement_timeout = '1ms'"))
            s.execute(text("SELECT pg_sleep(0.2)"))
        return original(s, block, issuer_id, at)

    with session() as s, s.begin():
        snapshots.request(COMPANY, "TEST", s)
    job = claim({snapshots.KIND})
    assert snapshots.run(job, lambda: False)
    busy.pop(0)
    monkeypatch.setattr(snapshots, "_compute", timeout)
    assert snapshots.run(claim_again(job.id, waited=10), lambda: False)
    waiting = saved_job(job.id)
    assert waiting.status == "RETRY_WAIT" and waiting.available_at > now() + timedelta(seconds=100)
    assert waiting.checkpoint[queue.DB_RETRY]["count"] == 1
    assert waiting.checkpoint[snapshots.SEC_KEY]["times"] == 1
    # The time spent in the database wait is not a wait for SEC work.
    busy[0] = "sec_busy"
    assert snapshots.run(claim_again(job.id, waited=snapshots.SEC_SECONDS + 60), lambda: False)
    again = saved_job(job.id)
    assert (again.status, again.checkpoint["reason"]) == ("QUEUED", "sec_busy")
    assert again.checkpoint[snapshots.SEC_KEY]["times"] == 2
    assert again.checkpoint[queue.DB_RETRY]["count"] == 1


def test_a_lease_lost_while_reading_saves_nothing(monkeypatch):
    with session() as s, s.begin():
        snapshots.request(COMPANY, "TEST", s)
    job = claim({snapshots.KIND})
    original = snapshots._compute

    def taken_over(s, block, issuer_id, at):
        result = original(s, block, issuer_id, at)
        if block == "summary":
            with session() as other, other.begin():
                other.get(Job, job.id).lease_token = "another-worker"
        return result

    monkeypatch.setattr(snapshots, "_compute", taken_over)
    assert not snapshots.run(job, lambda: False)
    with session() as s:
        assert s.scalars(select(OverviewSnapshot)).all() == []


def test_running_sec_work_and_a_stalled_disk_are_reasons_to_wait(monkeypatch, tmp_path):
    disk(monkeypatch, tmp_path, 5)
    with session() as s, s.begin():
        assert BUSY(s) is None
        s.add(Job(kind="sec_document", title="t", idempotency_key="k", status="RUNNING",
                  lease_token="x", lease_until=now() + timedelta(seconds=30)))
    with session() as s, s.begin():
        assert BUSY(s) == ("sec_busy", snapshots.SEC_WAIT)
        s.get(Job, s.scalar(select(Job.id))).status = "SUCCEEDED"
    disk(monkeypatch, tmp_path, 12)
    with session() as s:
        assert BUSY(s) == ("io_pressure", snapshots.PRESSURE_WAIT)


def test_a_cache_saved_while_reading_leaves_it_stale_until_read_again(monkeypatch):
    compute()
    original = snapshots._compute

    def cache_meanwhile(s, block, issuer_id, at):
        result = original(s, block, issuer_id, at)
        with session() as other, other.begin():
            bar(other, "TEST", "10", day=today() - timedelta(days=10))
        return result

    monkeypatch.setattr(snapshots, "_compute", cache_meanwhile)
    [row] = snapshots._read("summary", COMPANY, "TEST", ["TEST"])
    assert row["stale_at"] is not None and row["inputs"]["caches"] == []
    monkeypatch.setattr(snapshots, "_compute", original)
    assert snapshots._read("summary", COMPANY, "TEST", ["TEST"])[0]["stale_at"] is None


def test_later_history_pages_come_from_the_snapshots_reading_session(monkeypatch):
    original = snapshots.params
    monkeypatch.setattr(snapshots, "params", lambda block, at: {
        **original(block, at), **({"limit": 1} if block == "history" else {})})
    with session() as s, s.begin():
        seed(s, code="P", owners=("0000000302",), day=today() - timedelta(days=5),
             accepted=now() - timedelta(days=5))
    compute()
    query = {**history_query(), "limit": 1}
    header, first = get(f"/api/v1/companies/{COMPANY}", **query)
    cursor = first["data"]["next_cursor"]
    assert header == "current" and cursor.startswith(first["data"]["session_id"] + ":")
    header, second = get(f"/api/v1/companies/{COMPANY}", **query, cursor=cursor)
    assert header == "current" and second["data"]["next_cursor"] is None
    # Another reading session's cursor is read from that session.
    assert snapshots.lookup("history", COMPANY, query, cursor="another:1") is None
    monkeypatch.setattr(snapshots, "lookup", lambda *args, **kwargs: None)
    assert get(f"/api/v1/companies/{COMPANY}", **query, cursor=cursor) == (None, second)


def test_an_unclassified_error_fails_and_the_next_company_goes_first(monkeypatch):
    from sqlalchemy.exc import OperationalError

    with session() as s, s.begin():
        seed(s, issuer="0000000101", ticker="OTHER", owners=("0000000209",),
             day=today() - timedelta(days=3), accepted=now() - timedelta(days=3))
        s.add(WatchlistItem(ticker="OTHER", added_at=now() + timedelta(seconds=1)))
    original = snapshots._compute

    def canceled(s, block, issuer_id, at):
        if issuer_id == COMPANY:
            raise OperationalError("SELECT", {}, Exception("canceling statement"))
        return original(s, block, issuer_id, at)

    monkeypatch.setattr(snapshots, "_compute", canceled)
    snapshots._last_check = 0.0
    with session() as s, s.begin():
        snapshots.schedule(s)
    job = claim({snapshots.KIND})
    assert job.target["ticker"] == "TEST" and snapshots.run(job, lambda: False) is True
    with session() as s:
        assert s.get(Job, job.id).status == "FAILED"
        assert s.scalars(select(OverviewSnapshot)).all() == []
    snapshots._last_check = 0.0
    with session() as s, s.begin():
        snapshots.schedule(s)
    assert claim({snapshots.KIND}).target["ticker"] == "OTHER"


def test_the_snapshot_table_steps_down_and_up():
    from alembic import command
    from iirp.db import engine
    from iirp.extensions import alembic_config
    from sqlalchemy import inspect

    config = alembic_config()
    command.downgrade(config, "0029_event_issuer_accepted")
    assert "overview_snapshot" not in inspect(engine()).get_table_names()
    command.upgrade(config, "heads")
    assert "overview_snapshot" in inspect(engine()).get_table_names()


def test_a_database_wait_reserves_only_its_issuer_and_retries_all_blocks(monkeypatch):
    from iirp.jobs import queue

    before = compute()
    with session() as s, s.begin():
        seed(s, issuer="0000000101", ticker="OTHER", owners=("0000000209",),
             day=today() - timedelta(days=3), accepted=now() - timedelta(days=3))
        s.add(WatchlistItem(ticker="OTHER", added_at=now() + timedelta(seconds=1)))
        s.get(OverviewSnapshot, (COMPANY, "summary")).stale_at = now()
        snapshots.request(COMPANY, "TEST", s)
    job = claim({snapshots.KIND})
    original = snapshots._compute
    reads = []

    def slow(s, block, issuer_id, at):
        if issuer_id == COMPANY:
            reads.append(block)
            if block == "summary" and reads.count(block) == 1:
                s.execute(text("SET LOCAL statement_timeout = '1ms'"))
                s.execute(text("SELECT pg_sleep(0.2)"))
        return original(s, block, issuer_id, at)

    monkeypatch.setattr(snapshots, "_compute", slow)
    snapshots.run(job, lambda: False)
    assert summary_read()[0] == "stale"
    for _ in range(2):
        snapshots._last_check = 0
        with session() as s, s.begin():
            snapshots.schedule(s)
    with session() as s:
        waiting = s.get(Job, job.id)
        assert waiting.status == "RETRY_WAIT" and waiting.available_at > now()
        assert s.get(OverviewSnapshot, (COMPANY, "summary")).read_at == before
        jobs = s.scalars(select(Job).where(Job.kind == snapshots.KIND)).all()
        assert len(jobs) == 3
    other = claim({snapshots.KIND})
    assert other.target["ticker"] == "OTHER"
    assert snapshots.run(other, lambda: False)
    assert claim({snapshots.KIND}) is None
    queue.control(job.id, "retry")
    retry = claim({snapshots.KIND})
    assert retry.id == job.id and retry.checkpoint[queue.DB_RETRY]["count"] == 1
    assert snapshots.run(retry, lambda: False)
    assert reads.count("history") >= 2
    with session() as s:
        assert s.get(Job, job.id).status == "SUCCEEDED"
        assert s.get(OverviewSnapshot, (COMPANY, "summary")).read_at > before


def test_a_timeout_after_the_company_write_rolls_back_all_blocks(monkeypatch):
    from iirp.jobs import queue

    compute()

    def times():
        with session() as s:
            return dict(s.execute(select(OverviewSnapshot.block, OverviewSnapshot.read_at)).all())

    before = times()
    snapshots.request(COMPANY, "TEST")
    job = claim({snapshots.KIND})
    real = queue.fenced

    def interrupt(job, **kwargs):
        if kwargs.get("business_write"):
            write = kwargs["business_write"]

            def fail(s, current):
                write(s, current)
                s.execute(text("SET LOCAL statement_timeout = '1ms'"))
                s.execute(text("SELECT pg_sleep(0.2)"))

            kwargs["business_write"] = fail
        return real(job, **kwargs)

    monkeypatch.setattr(queue, "fenced", interrupt)
    snapshots.run(job, lambda: False)
    assert times() == before
    with session() as s:
        assert s.get(Job, job.id).status == "RETRY_WAIT"
    monkeypatch.setattr(queue, "fenced", real)
    queue.control(job.id, "retry")
    retry = claim({snapshots.KIND})
    assert retry.id == job.id and snapshots.run(retry, lambda: False)
    after = times()
    assert all(after[block] > at for block, at in before.items())


def test_racing_company_requests_create_one_job(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    barrier = Barrier(2)
    queue = snapshots._queue

    def together(*args):
        barrier.wait(timeout=10)
        return queue(*args)

    monkeypatch.setattr(snapshots, "_queue", together)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: snapshots.request(COMPANY, "TEST"), range(2)))
    with session() as s:
        assert s.scalar(select(func.count(Job.id)).where(Job.kind == snapshots.KIND)) == 1
