"""Persistent schedule deadlines use UTC; SEC calendar ranges remain Eastern."""
from datetime import date, datetime, timedelta, timezone

import pytest
from freezegun import freeze_time
from iirp.analysis.calendar import ET
from iirp.db import session
from iirp.jobs import auto_update, batches, isolation, schedule
from iirp.models import Batch, CollectionStrategy
from sqlalchemy import select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database

__all__ = ["lifecycle_database", "clean_lifecycle"]
UTC = timezone.utc


@pytest.fixture
def only_sec(monkeypatch):
    # Exercise real strategy dispatch and savepoint backoff without unrelated
    # market/extension schedules or external requests.
    for name in ("_market_steps", "_long_prices", "_market_freshness"):
        monkeypatch.setattr(schedule, name, lambda s: None)
    monkeypatch.setattr("iirp.extensions.schedules", lambda: ())
    with session() as s, s.begin():
        batches.defaults(s)
        for row in s.scalars(select(CollectionStrategy)):
            row.enabled = row.key == "sec"


@pytest.mark.parametrize("stamp", [
    datetime(2026, 11, 1, 1, 59, 50, tzinfo=ET, fold=0),
    datetime(2026, 11, 1, 1, 22, tzinfo=ET, fold=1),
    datetime(2026, 3, 8, 1, 59, 50, tzinfo=ET),
])
@pytest.mark.parametrize("mode,seconds", [
    ("unconfigured", 300), ("poll", 60), ("scheduled_poll", 3600), ("failure", 30),
])
def test_strategy_deadline_advances_by_real_duration(only_sec, monkeypatch, stamp, mode, seconds):
    instant = stamp.astimezone(UTC)
    monkeypatch.setattr(schedule, "now", lambda: instant)
    monkeypatch.setattr(schedule, "sec_configured", lambda: mode != "unconfigured")
    if mode == "poll":
        monkeypatch.setattr(schedule, "sec_poll_seconds", lambda at: 60)
    monkeypatch.setattr("iirp.sec.reconcile.schedule_missing_days", lambda *args: True)

    def latest(s, values):
        if mode == "failure":
            raise RuntimeError("synthetic")
    monkeypatch.setattr(auto_update, "ensure_fresh_in_session", latest)
    with session() as s, s.begin():
        s.get(CollectionStrategy, "sec").next_run_at = instant
    schedule.schedule_tick()
    with session() as s:
        row = s.get(CollectionStrategy, "sec")
        assert (row.next_run_at - instant).total_seconds() == seconds
        assert row.last_run_at == (instant if mode in ("poll", "scheduled_poll") else None)
        if mode == "failure":
            assert row.options["schedule_failures"]["count"] == 1
    # A second coordinator tick at the same instant cannot poll or retry early.
    schedule.schedule_tick()
    with session() as s:
        assert s.get(CollectionStrategy, "sec").next_run_at == instant + timedelta(seconds=seconds)

    if mode == "failure":
        second = instant + timedelta(seconds=30)
        monkeypatch.setattr(schedule, "now", lambda: second)
        isolation.FAILURES["policy:sec"].retry_at = 0
        schedule.schedule_tick()
        with session() as s:
            row = s.get(CollectionStrategy, "sec")
            assert (row.next_run_at - second).total_seconds() == 60
            assert row.options["schedule_failures"]["count"] == 2


@pytest.mark.parametrize("day", [date(2026, 3, 8), date(2026, 11, 1)])
def test_sec_today_and_history_end_follow_eastern_midnight(only_sec, monkeypatch, day):
    from iirp.clock import local_time
    from iirp.sec.planning import _sec_recent_days
    midnight = local_time(day, datetime.min.time(), ET).astimezone(UTC)
    next_midnight = local_time(day + timedelta(days=1), datetime.min.time(), ET).astimezone(UTC)
    expected_hours = 23 if day.month == 3 else 25
    assert (next_midnight - midnight).total_seconds() == expected_hours * 3600
    monkeypatch.setattr(auto_update, "ensure_fresh_in_session", lambda *args: None)
    monkeypatch.setattr("iirp.sec.reconcile.schedule_missing_days", lambda *args: False)
    monkeypatch.setattr(schedule, "_history_candidates", lambda *args: [])
    points = [(midnight - timedelta(seconds=1), day - timedelta(days=1)), (midnight, day),
              (midnight + timedelta(minutes=90), day), (midnight + timedelta(minutes=150), day),
              (next_midnight - timedelta(seconds=1), day), (next_midnight, day + timedelta(days=1))]
    for instant, today in points:
        with freeze_time(instant):
            latest = batches.scope_range({"kind": "sec_latest"})
            assert latest == (_sec_recent_days(today, 2)[-1], today)
            with session() as s, s.begin():
                policy = s.get(CollectionStrategy, "sec")
                policy.options = {}
                schedule._sec_schedule(s, policy, instant, "dst:" + instant.isoformat())
                history = s.scalar(select(Batch).where(Batch.kind == "sec_history")
                                   .order_by(Batch.created_at.desc()).limit(1))
                end = _sec_recent_days(today - timedelta(days=1), 1)[0]
                assert history.params["end_date"] == str(end)


@pytest.mark.parametrize("day", [date(2026, 3, 8), date(2026, 11, 1)])
def test_weekly_history_does_not_advance_at_utc_midnight(only_sec, monkeypatch, day):
    from iirp.sec.planning import _sec_recent_days

    local = datetime(day.year, day.month, day.day, 23, 30, tzinfo=ET)
    instant = local.astimezone(UTC)
    assert instant.strftime("%G-W%V") != local.strftime("%G-W%V")
    monkeypatch.setattr(auto_update, "ensure_fresh_in_session", lambda *args: None)
    monkeypatch.setattr("iirp.sec.reconcile.schedule_missing_days", lambda *args: False)
    monkeypatch.setattr(schedule, "_history_candidates", lambda *args: [])
    with freeze_time(instant), session() as s, s.begin():
        first, _ = batches.scope_range({"kind": "sec_history"})
        last = _sec_recent_days(day - timedelta(days=1), 1)[0]
        policy = s.get(CollectionStrategy, "sec")
        policy.options = {"history_start": str(first), "history_end": str(last),
                          "sec_weekly": local.strftime("%G-W%V")}
        schedule._sec_schedule(s, policy, instant, "dst:weekly")
        assert s.scalar(select(Batch.id).where(Batch.kind == "sec_history").limit(1)) is None
