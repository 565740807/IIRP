# Default strategy and preference rows: read first, insert only the missing ones. Synthetic DB only.
import threading
import time

import pytest
from iirp.db import engine, session
from iirp.jobs.batches import STRATEGY_KEYS, defaults
from iirp.models import CollectionStrategy, Preferences
from sqlalchemy import delete, event, func, select, text, update

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401


@pytest.fixture(autouse=True)
def created():
    with session() as s, s.begin():
        defaults(s)


def statements(work):
    sent = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        sent.append(statement)

    event.listen(engine(), "before_cursor_execute", capture)
    try:
        with session() as s, s.begin():
            work(s)
    finally:
        event.remove(engine(), "before_cursor_execute", capture)
    return sent


def rows():
    with session() as s:
        return {row.key: row for row in s.scalars(select(CollectionStrategy))}


def test_existing_rows_send_no_insert():
    sent = statements(defaults)
    assert sent and not [statement for statement in sent if statement.lstrip().startswith("INSERT")]


def test_missing_rows_are_created_and_existing_ones_kept():
    with session() as s, s.begin():
        s.execute(delete(CollectionStrategy)
                  .where(CollectionStrategy.key.in_(("market", "backup"))))
        s.execute(delete(Preferences))
        s.get(CollectionStrategy, "sec").options = {"user_controlled": True}
    sent = statements(defaults)
    inserts = [statement for statement in sent if "INSERT INTO collection_strategy" in statement]
    assert len(inserts) == 2
    saved = rows()
    assert set(saved) == set(STRATEGY_KEYS)
    assert saved["market"].enabled and saved["market"].next_run_at is not None
    assert not saved["backup"].enabled and saved["backup"].next_run_at is None
    assert saved["sec"].options == {"user_controlled": True}
    with session() as s:
        assert s.get(Preferences, 1).version == 1


def waiting_on_lock(pid):
    with session() as s:
        return s.scalar(text("SELECT wait_event_type = 'Lock' FROM pg_stat_activity"
                             " WHERE pid = :pid"), {"pid": pid})


def test_two_transactions_adding_the_same_row_leave_one():
    with session() as s, s.begin():
        s.execute(delete(CollectionStrategy).where(CollectionStrategy.key == "backup"))
    errors, pid = [], []

    def second():
        try:
            with session() as s, s.begin():
                s.execute(text("SET LOCAL lock_timeout = '10s'"))
                pid.append(s.scalar(text("SELECT pg_backend_pid()")))
                defaults(s)
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    with session() as first, first.begin():
        defaults(first)
        worker = threading.Thread(target=second)
        worker.start()
        deadline = time.monotonic() + 10
        # The second transaction cannot see the uncommitted row and waits on its insert.
        while not (pid and waiting_on_lock(pid[0])):
            assert time.monotonic() < deadline, "the second transaction never reached the insert"
            time.sleep(0.02)
    worker.join(10)
    assert not worker.is_alive() and not errors
    with session() as s:
        assert s.scalar(select(func.count()).select_from(CollectionStrategy)
                        .where(CollectionStrategy.key == "backup")) == 1


@pytest.mark.parametrize("held", ["strategy", "preferences"])
def test_defaults_do_not_wait_for_an_uncommitted_update(held):
    with session() as holder, holder.begin():
        if held == "strategy":
            for key in STRATEGY_KEYS:
                holder.execute(update(CollectionStrategy).where(CollectionStrategy.key == key)
                               .values(options=CollectionStrategy.options))
        else:
            holder.execute(update(Preferences).where(Preferences.id == 1)
                           .values(version=Preferences.version + 1))
        with session() as s, s.begin():
            s.execute(text("SET LOCAL lock_timeout = '100ms'"))
            defaults(s)
