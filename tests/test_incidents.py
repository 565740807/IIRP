"""Database incidents are counted in shared runtime files, never in the database."""

from types import SimpleNamespace

import pytest
from iirp import incidents
from iirp.db import _count_timeout, session
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, OperationalError

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

DAY = 24 * 3600
AT = 2_000_000_000


def test_counts_cover_their_window_and_survive_unreadable_lines():
    for stamp in (AT - DAY - 1, AT - DAY + 1, AT - 60, AT):
        incidents.record("lock_timeouts", stamp)
    incidents.record("ownership_losses", AT - 6 * DAY)
    path = incidents._path("lock_timeouts")
    path.write_bytes(path.read_bytes() + b"torn\n")
    assert incidents.count("lock_timeouts", AT) == {"kind": "lock_timeouts", "count": 3, "hours": 24,
                                                    "complete": True}
    assert incidents.count("statement_timeouts", AT)["count"] == 0
    assert incidents.count("ownership_losses", AT) == {"kind": "ownership_losses", "count": 1,
                                                       "hours": 168, "complete": True}


def test_a_full_file_is_moved_aside_once_and_a_cut_window_is_a_lower_bound(monkeypatch):
    monkeypatch.setattr(incidents, "MAX_BYTES", 11 * 5)
    for offset in range(12):
        incidents.record("statement_timeouts", AT - 100 + offset)
    path = incidents._path("statement_timeouts")
    older = path.with_name(path.name + ".1")
    assert older.exists() and len(older.read_bytes().split()) == 6
    # The first six lines were dropped with the copy before: the day is only partly known.
    assert incidents.count("statement_timeouts", AT) == {"kind": "statement_timeouts", "count": 6,
                                                         "hours": 24, "complete": False}
    # A window that starts after the oldest kept line is known in full.
    monkeypatch.setitem(incidents.WINDOWS, "statement_timeouts", 0.01)
    assert incidents.count("statement_timeouts", AT - 30)["complete"] is True


def test_an_unwritable_directory_never_raises(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("")
    monkeypatch.setattr(incidents, "_path", lambda kind: blocker / "incidents" / f"{kind}.log")
    incidents.record("lock_timeouts")


def test_engine_counts_statement_and_lock_timeouts_only():
    with pytest.raises(OperationalError), session() as s, s.begin():
        s.execute(text("SET LOCAL statement_timeout = '20ms'"))
        s.execute(text("SELECT pg_sleep(1)"))
    with session() as holder, holder.begin():
        holder.execute(text("SELECT pg_advisory_xact_lock(4242)"))
        with pytest.raises(OperationalError), session() as s, s.begin():
            s.execute(text("SELECT pg_advisory_xact_lock(4242)"))
    with pytest.raises(DBAPIError), session() as s, s.begin():
        s.execute(text("SELECT 1/0"))
    # A cancel request shares SQLSTATE 57014 but is not a timeout.
    canceled = type("QueryCanceled", (Exception,), {"sqlstate": "57014"})
    _count_timeout(SimpleNamespace(original_exception=canceled("canceling statement due to user request")))
    assert incidents.count("statement_timeouts")["count"] == 1
    assert incidents.count("lock_timeouts")["count"] == 1
