"""The coordinator round and the status reads pages poll find their work through indexes.

These statements run every couple of seconds (or on every poll of an open page), so one that
reads a whole large table costs that table's size each time and grows with it. The small test
database makes a sequential scan cheap, so each plan is taken with sequential scans disabled:
one still chosen means no index can answer the statement. Each statement is planned for its
values and as the generic plan a prepared statement may get.

Optional features run their own probes and cover them in their own tests; this test runs the
core round only.
"""
import json
import re
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
from iirp import extensions
from iirp.db import engine, session
from iirp.jobs.batches import _create
from iirp.models import Batch, Filing, SourcePoll, now
from sqlalchemy import event

from tests.jobs.test_lifecycle import clean_lifecycle, collection, lifecycle_database  # noqa: F401

# Tables that grow with collected data or with every request; a table with one row per
# instrument, setting or source does not.
LARGE = {"transaction_event", "filing", "filing_version", "filing_owner", "long_price_bar",
         "job", "batch", "batch_job", "request_scope", "job_dependency", "source_object"}
# Indexes the round must read: the day's filing count, the newest demand of a kind, the
# newest long-term price update and the one open now.
USED = {"ix_filing_visible_date", "ix_batch_kind_created", "ix_batch_long_prices",
        "ix_batch_long_prices_open"}


@pytest.fixture(autouse=True)
def core_only(monkeypatch):
    monkeypatch.setattr(extensions, "installed", lambda: ())
    monkeypatch.setattr("iirp.jobs.auto_update.sec_configured", lambda: True)
    monkeypatch.setattr("iirp.jobs.schedule.sec_configured", lambda: True)
    monkeypatch.setattr("iirp.jobs.providers.sec_configured", lambda: True)
    monkeypatch.setattr("iirp.storage.status.system_database_state",
                        lambda: ({"online": True}, {}, None))
    monkeypatch.setattr("iirp.storage.maintenance.storage_state", lambda: {})


def busy():
    """Open SEC, quote, price and history demands, a long-term price update and today's filings."""
    from iirp.jobs.auto_update import ensure_fresh
    from iirp.jobs.planner import plan_tick

    ensure_fresh({"reason": "open", "sources": ["sec", "market"]})
    day = now().astimezone(ZoneInfo("America/New_York")).date()
    with session() as s, s.begin():
        s.merge(SourcePoll(source="sec_latest", last_polled_at=now() - timedelta(minutes=5),
                           next_poll_at=now(), updated_at=now()))
        for number in range(3):
            s.add(Filing(accession=f"0000000000-26-{number:06d}", form="4", filing_date=day,
                         accepted_at=now(), status="DISCOVERED"))
        _create(s, {**collection(tickers=["SYNTH"]), "long_prices": True},
                trigger="automatic", policy_key="market")
        _create(s, collection(tickers=["OTHER"]), trigger="manual")
        s.add(Batch(request_id="history-round", scope_key="history", kind="sec_history",
                    title="synthetic", params={"intent": "refresh", "start_date": str(day),
                                               "end_date": str(day)},
                    trigger="automatic", policy_key="sec", status="RUNNING"))
    plan_tick()


def captured(calls):
    seen = []

    def capture(conn, cursor, statement, parameters, context, many):
        if statement.lstrip().split(None, 1)[0].upper() in {"SELECT", "WITH", "UPDATE", "DELETE"}:
            seen.append((statement, parameters))

    event.listen(engine(), "before_cursor_execute", capture)
    try:
        for call in calls:
            call()
    finally:
        event.remove(engine(), "before_cursor_execute", capture)
    return seen


def round_calls():
    """One coordinator round of the worker, and the status reads that pages poll."""
    from iirp.api.health import health
    from iirp.api.refresh import long_refresh_state
    from iirp.jobs.auto_update import get_freshness
    from iirp.jobs.ownership import previous_leases_drained
    from iirp.jobs.planner import plan_tick
    from iirp.jobs.queue import claim, tick
    from iirp.jobs.registry import CORE_LANES
    from iirp.jobs.schedule import schedule_tick
    from iirp.sec.poll import poll_due

    def claims():
        for lane, (_limit, kinds) in CORE_LANES.items():
            claim(set(kinds), prefer_latest=lane == "sec")

    return [tick, lambda: plan_tick(time_budget_seconds=1.0), schedule_tick, poll_due,
            previous_leases_drained, claims, get_freshness, health, long_refresh_state]


def nodes(plan):
    yield plan
    for child in plan.get("Plans", []):
        yield from nodes(child)


def literal(value):
    value = getattr(value, "obj", value)  # a JSON parameter's wrapped value
    if value is None:
        return "NULL"
    text = json.dumps(value) if isinstance(value, dict | list) else str(value)
    return "'" + text.replace("'", "''") + "'"


def plans(statement, parameters):
    """The steps of the plan for these values and of the generic plan, sequential scans off.

    The driver prepares a statement it runs often, and the server may then plan it once for
    any values. A partial index applies to that plan only when the statement writes the
    index's condition as the same literal.
    """
    names = list(dict.fromkeys(re.findall(r"%\((\w+)\)s", statement)))
    prepared = re.sub(r"%\((\w+)\)s", lambda m: f"${names.index(m.group(1)) + 1}", statement)
    values = ", ".join(literal(parameters[name]) for name in names)
    with engine().connect() as connection:
        connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
        custom = connection.exec_driver_sql("EXPLAIN (FORMAT JSON) " + statement,
                                            parameters).scalar()
        connection.exec_driver_sql("SET LOCAL plan_cache_mode = force_generic_plan")
        connection.exec_driver_sql("PREPARE probe AS " + prepared.replace("%%", "%"))
        generic = connection.exec_driver_sql(
            "EXPLAIN (FORMAT JSON) EXECUTE probe" + (f"({values})" if names else "")).scalar()
        connection.exec_driver_sql("DEALLOCATE probe")
        connection.rollback()
    return [*nodes(custom[0]["Plan"]), *nodes(generic[0]["Plan"])]


def label(statement):
    """The statement on one line, without the column list of a row read."""
    flat = re.sub(r"\s+", " ", statement.strip())
    return re.sub(r"^SELECT (?!EXISTS)(?:(?!\bFROM\b).)*? FROM ", "SELECT … FROM ", flat)


def test_round_probes_read_large_tables_through_indexes():
    busy()
    statements = captured(round_calls())
    full, indexes = {}, set()
    for statement, parameters in statements:
        steps = plans(statement, parameters or {})
        tables = sorted(LARGE & {step["Relation Name"] for step in steps
                                 if step["Node Type"] == "Seq Scan"})
        if tables:
            full[label(statement)] = tables
        indexes |= {step["Index Name"] for step in steps if "Index Name" in step}
    assert full == {}
    assert USED <= indexes
