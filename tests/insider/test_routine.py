"""Routine and opportunistic labels: three prior calendar years of open-market trades, both
sides together, by the US Eastern month of acceptance; read where rows are shown.

Uses a disposable iirp_v1_test_* database.
"""

from datetime import datetime, timezone

from iirp.db import engine, session
from iirp.insider.entities import _with_labels
from iirp.insider.overview import overview
from iirp.insider.routine import owner_labels, trade_labels
from sqlalchemy import event, text

from tests.insider.test_overview import seed
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

STEADY, SCATTERED, SHORT, GAP, MIXED, FUND = (
    "0000000301", "0000000302", "0000000303", "0000000304", "0000000305", "0000000306")


def at(year, month, day=15, hour=16):
    return datetime(year, month, day, hour, tzinfo=timezone.utc)


def trade(s, owners, accepted, code="S", **kwargs):
    return seed(s, owners=owners if isinstance(owners, tuple) else (owners,), code=code,
                accepted=accepted, day=accepted.date(), **kwargs)


def history(s):
    """Each filer's trades before 2024 (acceptance months)."""
    for year in (2021, 2022, 2023):
        # March every year, and another month that changes.
        trade(s, STEADY, at(year, 3))
        trade(s, STEADY, at(year, 3 + year - 2020), code="P")
        # Every year, never the same month twice.
        trade(s, SCATTERED, at(year, year - 2017))
    # Only two years of history.
    trade(s, SHORT, at(2022, 6))
    trade(s, SHORT, at(2023, 6))
    # June in 2021 and 2023; nothing in 2022.
    trade(s, GAP, at(2021, 6))
    trade(s, GAP, at(2023, 6))
    # September: a purchase, a sale, a purchase.
    for year, code in ((2021, "P"), (2022, "S"), (2023, "P")):
        trade(s, MIXED, at(year, 9), code=code)


def test_three_years_label_a_filer_and_a_missing_year_does_not():
    with session() as s, s.begin():
        history(s)
        labels = owner_labels(s, {(cik, 2024) for cik in (STEADY, SCATTERED, SHORT, GAP, MIXED)})
    assert labels == {(STEADY, 2024): "routine", (SCATTERED, 2024): "opportunistic",
                      (MIXED, 2024): "routine"}


def test_the_three_years_are_the_ones_before_the_row():
    """2025 reads 2022–2024: no trades in 2024, no label; 2023 reads 2020–2022."""
    with session() as s, s.begin():
        history(s)
        labels = owner_labels(s, {(STEADY, 2025), (STEADY, 2023), (STEADY, 2024)})
        # A 2024 trade in March makes 2025 routine again.
        trade(s, STEADY, at(2024, 3))
        later = owner_labels(s, {(STEADY, 2025)})
    assert labels == {(STEADY, 2024): "routine"}
    assert later == {(STEADY, 2025): "routine"}


def test_months_and_years_are_us_eastern_acceptance():
    """Accepted 1 January 03:00 UTC is still 31 December in New York: in UTC the filer would
    have no 2023 trade, and the last row would be a 2025 row reading 2022–2024."""
    with session() as s, s.begin():
        for year in (2021, 2022):
            trade(s, GAP, at(year, 12))
        trade(s, GAP, datetime(2024, 1, 1, 3, tzinfo=timezone.utc))
        new_year = trade(s, GAP, datetime(2025, 1, 1, 3, tzinfo=timezone.utc))
        assert trade_labels(s, [((GAP,), new_year.accepted_at)]) == ["routine"]


def test_grants_and_hidden_filings_do_not_count():
    with session() as s, s.begin():
        trade(s, SHORT, at(2021, 6), code="A")
        trade(s, SHORT, at(2022, 6), visible=False)
        trade(s, SHORT, at(2023, 6))
        trade(s, GAP, at(2021, 6), status="SUPERSEDED")
        trade(s, GAP, at(2022, 6))
        trade(s, GAP, at(2023, 6))
        assert owner_labels(s, {(SHORT, 2024), (GAP, 2024)}) == {}


def test_a_joint_row_is_routine_when_one_filer_is():
    """A joint filing counts for each filer; the row is routine when one filer is, and a
    person page shows that person's own label."""
    with session() as s, s.begin():
        history(s)
        earlier = trade(s, (SCATTERED, FUND), at(2023, 12))
        joint = trade(s, (STEADY, FUND), at(2024, 5))
        alone = trade(s, (FUND, SHORT), at(2024, 5))
        mixed = trade(s, (SCATTERED, SHORT), at(2024, 6))
        assert trade_labels(s, [(joint.owner_ids, joint.accepted_at),
                                (alone.owner_ids, alone.accepted_at),
                                (mixed.owner_ids, mixed.accepted_at)]) == [
            "routine", None, "opportunistic"]
        rows = [page_row(row) for row in (earlier, joint, alone)]
        shown = _with_labels(s, FUND, rows)
        steady = _with_labels(s, STEADY, [page_row(joint)])
    assert [row["pattern"] for row in shown] == [None, None, None]
    assert steady[0]["pattern"] == "routine"


def page_row(row, table="I"):
    """A person page's row as the history read returns it (the fields the label reads)."""
    return {"id": row.id, "table": table, "code": row.transaction_code,
            "accepted_at": row.accepted_at.isoformat(), "owner_ids": row.owner_ids}


def test_person_page_labels_open_market_rows_only():
    with session() as s, s.begin():
        history(s)
        sale = trade(s, STEADY, at(2024, 5))
        grant = trade(s, STEADY, at(2024, 5), code="A")
        option = trade(s, STEADY, at(2024, 5), code="S")
        old = trade(s, STEADY, at(2023, 5))
        rows = [page_row(sale), page_row(grant), page_row(option, table="II"), page_row(old)]
        shown = _with_labels(s, STEADY, rows)
    assert [row["pattern"] for row in shown] == ["routine", None, None, None]
    assert [row["id"] for row in shown] == [row["id"] for row in rows]


def test_overview_trades_carry_labels_in_one_statement():
    with session() as s, s.begin():
        history(s)
        steady = trade(s, STEADY, at(2026, 10, 7), code="P")
        scattered = trade(s, SCATTERED, at(2026, 10, 7), code="P")
        newcomer = trade(s, "0000000399", at(2026, 10, 7), code="P")
    statements = []

    def record(conn, cursor, statement, parameters, context, many):
        statements.append(statement)

    event.listen(engine(), "before_cursor_execute", record)
    try:
        with session() as s:
            result = overview(s, at=at(2026, 10, 8, 20))
    finally:
        event.remove(engine(), "before_cursor_execute", record)
    labels = {row["id"]: row["pattern"] for row in result["large_buys"]["items"]}
    assert labels == {steady.id: None, scattered.id: None, newcomer.id: None}, (
        "2026 reads 2023–2025, and nobody traded in 2024–2025")
    assert len([statement for statement in statements if "trade_owner" in statement]) == 1


def test_overview_labels_this_years_trades():
    with session() as s, s.begin():
        history(s)
        steady = trade(s, STEADY, at(2024, 10, 7), code="P")
        scattered = trade(s, SCATTERED, at(2024, 10, 7), code="S")
    with session() as s:
        result = overview(s, at=at(2024, 10, 8, 20))
    rows = result["large_buys"]["items"] + result["large_sales"]["items"]
    assert {row["id"]: row["pattern"] for row in rows} == {
        steady.id: "routine", scattered.id: "opportunistic"}


def test_the_read_is_one_index_range_per_filer():
    """Thousands of another filer's rows: the label read stays on a B-tree on the filer and
    the time (ix_trade_owner_trades, or ix_trade_owner_filings, which holds all it reads)."""
    with session() as s, s.begin():
        history(s)
        for number in range(1500):
            trade(s, "0000000398", at(2021 + number % 3, 1 + number % 12, 1 + number % 28))
    with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        for table in ("transaction_event", "trade_owner", "filing"):
            connection.execute(text(f"VACUUM (ANALYZE) {table}"))
    statements = []

    def record(conn, cursor, statement, parameters, context, many):
        statements.append((statement, parameters))

    event.listen(engine(), "before_cursor_execute", record)
    try:
        with session() as s:
            owner_labels(s, {(STEADY, 2024), (SCATTERED, 2024)})
    finally:
        event.remove(engine(), "before_cursor_execute", record)
    [(statement, parameters)] = statements
    with engine().connect() as connection:
        plan = connection.exec_driver_sql("EXPLAIN " + statement, parameters).scalars().all()
    plan = "\n".join(plan)
    assert ("ix_trade_owner_trades" in plan or "ix_trade_owner_filings" in plan), plan
    assert "Seq Scan on trade_owner" not in plan, plan


def test_many_filers_are_read_forty_a_statement():
    """Eighty-five filers: three statements, and the same labels as one filer at a time."""
    filers = [f"{500 + number:010d}" for number in range(85)]
    with session() as s, s.begin():
        for number, cik in enumerate(filers):
            for year in (2021, 2022, 2023):
                trade(s, cik, at(year, 1 + (number + (year if number % 2 else 0)) % 12))
    statements = []

    def record(conn, cursor, statement, parameters, context, many):
        statements.append(statement)

    event.listen(engine(), "before_cursor_execute", record)
    try:
        with session() as s:
            together = owner_labels(s, {(cik, 2024) for cik in filers})
    finally:
        event.remove(engine(), "before_cursor_execute", record)
    assert len(statements) == 3
    with session() as s:
        apart = {pair: label for cik in filers for pair, label in owner_labels(s, {(cik, 2024)}).items()}
    assert together == apart and set(together.values()) == {"routine", "opportunistic"}
