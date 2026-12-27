"""Elapsed time and calendar appointments around timezone folds and gaps."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from iirp.analysis.calendar import ET
from iirp.clock import elapsed, local_time
from iirp.jobs.schedule import next_maintenance_run
from iirp.market import constituents, quotes

UTC = timezone.utc


@pytest.mark.parametrize("stamp", [
    datetime(2026, 11, 1, 1, 59, 50, tzinfo=ET, fold=0),
    datetime(2026, 11, 1, 1, 22, tzinfo=ET, fold=1),
    datetime(2026, 3, 8, 1, 59, 50, tzinfo=ET),
])
@pytest.mark.parametrize("seconds", [60, 300, 3600])
def test_elapsed_and_quote_polling_advance_real_seconds(stamp, seconds):
    due = elapsed(stamp, timedelta(seconds=seconds))
    assert (due - stamp.astimezone(UTC)).total_seconds() == seconds
    assert due.tzinfo == UTC
    # Quote snapshots can carry any aware timezone. Both regular and fallback
    # refreshes must advance by the configured real duration.
    for active, key in ((True, "session_seconds"), (False, "extended_seconds")):
        due = quotes.next_quote_refresh(stamp, active, [], False)
        assert (due - stamp.astimezone(UTC)).total_seconds() == quotes.refresh()["quotes"][key]


@pytest.mark.parametrize("zone,day,clock,expected", [
    (ET, date(2026, 3, 8), time(2, 30), "2026-03-08T03:30:00-04:00"),
    (ET, date(2026, 11, 1), time(1, 30, fold=1), "2026-11-01T01:30:00-04:00"),
    (ZoneInfo("Europe/London"), date(2026, 3, 29), time(1, 30), "2026-03-29T02:30:00+01:00"),
])
def test_calendar_appointment_resolves_gap_and_chooses_first_fold(zone, day, clock, expected):
    resolved = local_time(day, clock, zone)
    assert resolved.isoformat() == expected
    assert resolved.fold == 0
    assert resolved.astimezone(UTC).astimezone(zone) == resolved


@pytest.mark.parametrize("day", [date(2026, 3, 8), date(2026, 11, 1)])
def test_maintenance_keeps_eastern_calendar_hours_from_utc(day):
    before = local_time(day, time(0), ET).astimezone(UTC)
    for key, clock in (("backup", time(3, 30)), ("maintenance", time(4, 30))):
        due = next_maintenance_run(key, before)
        assert due == local_time(day, clock, ET)
        next_due = next_maintenance_run(key, due.astimezone(UTC))
        assert next_due == local_time(day + timedelta(days=7 if key == "backup" else 1), clock, ET)


def test_weekly_slot_resolves_spring_gap_on_target_date(monkeypatch):
    monkeypatch.setattr(constituents, "schedule", lambda: (6, time(2, 30), timedelta(hours=1)))
    at = datetime(2026, 3, 8, 3, tzinfo=ET)
    assert constituents.last_slot(at) == datetime(2026, 3, 1, 2, 30, tzinfo=ET)
    due = constituents.next_slot(at)
    assert due.isoformat() == "2026-03-08T03:30:00-04:00"
    assert constituents.last_slot(due) == due
    assert constituents.next_slot(due) == datetime(2026, 3, 15, 2, 30, tzinfo=ET)


def test_weekly_slot_runs_once_in_repeated_hour(monkeypatch):
    monkeypatch.setattr(constituents, "schedule", lambda: (6, time(1, 30), timedelta(hours=1)))
    first = datetime(2026, 11, 1, 1, 30, tzinfo=ET)
    second = datetime(2026, 11, 1, 1, 10, tzinfo=ET, fold=1)
    assert constituents.last_slot(second).astimezone(UTC) == first.astimezone(UTC)
    assert constituents.next_slot(second) == datetime(2026, 11, 8, 1, 30, tzinfo=ET)
