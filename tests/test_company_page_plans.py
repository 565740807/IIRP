"""The company page's reads of the large SEC tables go through an index.

A read that filters ``batch``, ``transaction_event``, ``filing`` or ``filing_version`` by a field
no index holds reads the whole table on every page open. That is what the page's SEC fetch
state did (``params ->> 'cik'`` of every batch): 14 s from a cold disk, canceled at the statement
timeout, with the disk too busy for the page's other reads meanwhile. The test opens the page's
reads, as the browser asks for them, and plans each statement they ran with sequential scans
disabled: the planner then still chooses one only where no index can answer.
"""

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from iirp.analysis.calendar import ET
from iirp.api.app import app
from iirp.db import engine, session
from iirp.models import Batch, IndexConstituent, now
from sqlalchemy import event

from tests.insider.test_overview import seed
from tests.insider.test_overview_prices import bar, quote
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401
from tests.plans import generic_plans

COMPANY = "0000000100"
LARGE = {"batch", "transaction_event", "filing", "filing_version"}


@pytest.fixture(autouse=True)
def company():
    day = now().astimezone(ET).date() - timedelta(days=10)
    with session() as s, s.begin():
        seed(s, code="S", day=day, accepted=now() - timedelta(days=9))
        bar(s, "TEST", "10", day=day, issuer_id=COMPANY)
        quote(s, "TEST", "10")
        s.add(IndexConstituent(index_name="sp500", ticker="TEST", cik=COMPANY, name="Test",
                               updated_at=now()))
        s.add(Batch(request_id="sec-entity-test", scope_key="test", kind="sec_entity",
                    title="Test", params={"kind": "sec_entity", "cik": COMPANY}))
    return day


def page_reads(day):
    """The overview's reads (frontend/src/lib/companyReads.ts and the page's cards)."""
    today = now().astimezone(ET).date()
    start = str(today - timedelta(days=183))
    return [
        (f"/api/v1/companies/{COMPANY}", {"start_date": start, "end_date": str(today),
                                          "limit": 200}),
        (f"/api/v1/companies/{COMPANY}/insider-summary", {"months": 6}),
        ("/api/v1/insider/settings", {}),
        ("/api/v1/insider/windows", {"items": f"TEST|{day}|{COMPANY}", "n": 5}),
        ("/api/v1/insider/bars", {"ticker": "TEST", "start_date": start}),
        ("/api/v1/insider/quotes/TEST", {}),
        ("/api/v1/securities/TEST/classification", {}),
        ("/api/v1/securities/TEST/seasonality", {}),
        (f"/api/v1/insider/fetch/company/{COMPANY}", {}),
    ]


def statements(day):
    """Every SELECT the page's reads ran, with its parameters."""
    seen = []

    def keep(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith(("SELECT", "WITH")):
            seen.append((statement, parameters))

    event.listen(engine(), "before_cursor_execute", keep)
    try:
        with TestClient(app) as client:
            for path, query in page_reads(day):
                assert client.get(path, params=query).status_code < 500, path
    finally:
        event.remove(engine(), "before_cursor_execute", keep)
    return seen


def scanned(plan):
    """The tables a plan reads with a sequential scan."""
    found = {plan["Relation Name"]} if plan["Node Type"] == "Seq Scan" else set()
    for child in plan.get("Plans", ()):
        found |= scanned(child)
    return found


def test_the_page_reads_no_large_table_whole(company):
    ran = statements(company)
    touched, full = set(), []
    with engine().connect() as connection:
        connection.exec_driver_sql("SET enable_seqscan = off")
        for statement, parameters in ran:
            plan = connection.exec_driver_sql("EXPLAIN (FORMAT JSON) " + statement,
                                              parameters).scalar()
            plan = (plan if isinstance(plan, list) else json.loads(plan))[0]["Plan"]
            touched |= {name for name in LARGE if name in statement}
            if scanned(plan) & LARGE:
                full.append(statement)
    # The reads did reach the tables the rule is about.
    assert touched == LARGE
    assert full == []


def test_the_fetch_state_reads_only_its_companys_batches():
    # Once the driver prepares the statement, a generic plan uses the partial index only when
    # the kind is written as its literal; with a bound kind it would read every sec_entity
    # batch through ix_batch_kind_created.
    from iirp.insider.lookup import entity_fetch_state

    def read():
        with session() as s:
            assert entity_fetch_state(s, "company", COMPANY) is not None

    plans = generic_plans(read, "batch")
    assert any("ix_batch_sec_entity_cik" in plan for plan in plans), plans


def test_one_companys_summary_reads_its_own_range_of_trades():
    # Through ix_event_issuer_date the summary fetched every table row of the company in the
    # window (awards, derivatives) to keep its open-market trades: over a thousand rows for a
    # company with many filings, past the statement timeout from a cold disk.
    from iirp.insider.summary import insider_summary

    def read():
        with session() as s:
            insider_summary(s, COMPANY, months=6)

    plans = generic_plans(read, "transaction_event")
    assert any("Index Only Scan using ix_event_overview_issuer" in plan for plan in plans), plans


def test_the_history_names_the_newest_filings_ticker_from_one_index_entry():
    # Read through ix_filing_issuer_id, every filing of the company was fetched and sorted on
    # each page of its history.
    from iirp.insider.entities import _company_ticker
    from iirp.models import Issuer

    def read():
        with session() as s:
            _company_ticker(s, s.get(Issuer, COMPANY))

    plans = generic_plans(read, "filing")
    assert any("ix_filing_issuer_newest" in plan for plan in plans), plans


def test_the_history_reads_its_window_of_trade_dates_not_the_companys_whole_history():
    # The history filters on its sort date, an expression no index holds: without a plain
    # trade-date range beside it every row of the company was read (all its years once
    # backfilled). With it the read is a range of ix_event_issuer_date (on the replica: 1,962
    # candidate rows for CrowdStrike's window instead of its 2,437).
    today = now().astimezone(ET).date()
    query = {"start_date": str(today - timedelta(days=183)), "end_date": str(today),
             "limit": 200}
    ran = []

    def keep(conn, cursor, statement, parameters, context, executemany):
        if "selected_facts" in statement:
            ran.append(" ".join(statement.split()))

    event.listen(engine(), "before_cursor_execute", keep)
    try:
        with TestClient(app) as client:
            # The seeded trade has no source row to page (409 after the freeze ran).
            assert client.get(f"/api/v1/companies/{COMPANY}", params=query).status_code < 500
    finally:
        event.remove(engine(), "before_cursor_execute", keep)
    assert ran and all("transaction_event.transaction_date BETWEEN" in sql for sql in ran)


def test_one_companys_memberships_are_those_of_the_whole_list():
    from iirp.market.classification import Memberships

    with session() as s, s.begin():
        s.add_all([IndexConstituent(index_name="nasdaq100", ticker="BRK.B", cik="0000000300",
                                    name="Dotted", updated_at=now()),
                   IndexConstituent(index_name="sp500", ticker="BRK-B", cik=None, name="Dashed",
                                    updated_at=now())])
    with session() as s:
        whole = Memberships(s)
        for cik, ticker in [(COMPANY, "TEST"), (COMPANY, None), (None, "test"),
                            ("0000000300", None), (None, "BRK.B"), (None, "brk-b"),
                            ("0000000999", "NONE"), (None, None)]:
            assert Memberships.one(s, cik, ticker) == whole.of(cik, ticker), (cik, ticker)
        assert Memberships.one(s, None, "BRK.B") == ["sp500", "nasdaq100"]


def test_the_cold_read_indexes_step_down_and_up():
    from alembic import command
    from alembic.script import ScriptDirectory
    from iirp.extensions import alembic_config
    from sqlalchemy import inspect

    def names():
        found = inspect(engine())
        return {item["name"] for table in ("transaction_event", "filing")
                for item in found.get_indexes(table)}

    added = {"ix_event_overview_issuer", "ix_filing_issuer_newest"}
    assert added <= names()
    config = alembic_config()
    parent = ScriptDirectory.from_config(config).get_revision("0039_company_cold_reads")
    command.downgrade(config, parent.down_revision)
    assert not added & names()
    command.upgrade(config, "heads")
    assert added <= names()


def test_the_indexes_step_down_and_up():
    from alembic import command
    from alembic.script import ScriptDirectory
    from iirp.extensions import alembic_config
    from sqlalchemy import inspect

    def names():
        found = inspect(engine())
        return {item["name"] for table in ("batch", "index_constituent")
                for item in found.get_indexes(table)}

    added = {"ix_batch_sec_entity_cik", "ix_index_constituent_symbol"}
    assert added <= names()
    config = alembic_config()
    parent = ScriptDirectory.from_config(config).get_revision("0035_company_read_indexes")
    command.downgrade(config, parent.down_revision)
    assert not added & names()
    command.upgrade(config, "heads")
    assert added <= names()
