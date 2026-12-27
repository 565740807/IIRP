"""A collection strategy that keeps failing is counted in its row and reported by health."""
from datetime import datetime, timedelta

from iirp.analysis.calendar import ET
from iirp.api import health
from iirp.db import session
from iirp.jobs import isolation, preferences, schedule
from iirp.jobs.batches import defaults
from iirp.jobs.strategy_failures import (
    OPTION,
    StrategyFailures,
    clear_failures,
    record_failure,
)
from iirp.messages import decode
from iirp.models import CollectionStrategy

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database

__all__ = ["lifecycle_database", "clean_lifecycle"]

INSTANT = datetime(2026, 10, 20, 11, tzinfo=ET)


def test_streak_counts_failures_in_a_row_and_one_success_clears_it():
    options = {"default_profile": "latest-first-v1"}
    assert StrategyFailures.read(options) is None and clear_failures(options) is options
    first = record_failure(options, "schedule.failed", INSTANT)
    later = record_failure(first, "sec.bad_cursor", INSTANT + timedelta(minutes=2))
    assert StrategyFailures.read(later) == StrategyFailures(
        2, "sec.bad_cursor", INSTANT, INSTANT + timedelta(minutes=2))
    assert clear_failures(later) == options
    # A value this version cannot read is treated as no streak and is replaced.
    unreadable = {**options, OPTION: {"count": "x"}}
    assert StrategyFailures.read(unreadable) is None
    assert StrategyFailures.read(record_failure(unreadable, "schedule.failed", INSTANT)).count == 1


def _strategy(key):
    with session() as s:
        return s.get(CollectionStrategy, key)


def _groups():
    return {group["key"]: group for group in health.health()["groups"]}


def test_sec_strategy_warns_after_three_failed_runs_and_clears_on_success(monkeypatch):
    clock = [INSTANT]
    monkeypatch.setattr(schedule, "now", lambda: clock[0])
    monkeypatch.setattr("iirp.jobs.auto_update.sec_configured", lambda: True)
    monkeypatch.setattr(schedule, "sec_configured", lambda: True)
    with session() as s, s.begin():
        defaults(s)
        s.get(CollectionStrategy, "market").enabled = False
        sec = s.get(CollectionStrategy, "sec")
        # A malformed saved cursor: the daily-index reconciliation cannot read it.
        sec.options = {**sec.options, "sec_daily_checked_through": "2026-10-20"}
        sec.next_run_at = INSTANT - timedelta(minutes=1)
    runs = [INSTANT]
    schedule.schedule_tick()
    for step in (31, 92):
        clock[0] = INSTANT + timedelta(seconds=step)
        # A round inside the in-process backoff runs nothing and counts nothing.
        with session() as s, s.begin():
            s.get(CollectionStrategy, "sec").next_run_at = clock[0]
        schedule.schedule_tick()
        assert StrategyFailures.read(_strategy("sec").options).count == len(runs)
        isolation.FAILURES["policy:sec"].retry_at = 0  # The in-process gate uses the real clock.
        with session() as s, s.begin():
            s.get(CollectionStrategy, "sec").next_run_at = clock[0]
        schedule.schedule_tick()
        runs.append(clock[0])
        if len(runs) < 3:
            assert "schedule_failing|sec" not in _groups()
    streak = StrategyFailures.read(_strategy("sec").options)
    assert streak == StrategyFailures(3, "schedule.failed", INSTANT, runs[-1])
    group = _groups()["schedule_failing|sec"]
    assert group["severity"] == "warning" and group["count"] == 3 and group["since"] == INSTANT
    message = decode(group["message"])
    assert message["code"] == "health.schedule_failing" and message["params"]["count"] == 3
    assert decode(message["params"]["strategy"])["code"] == "health.strategy.sec"
    # A disabled strategy is not reported.
    with session() as s, s.begin():
        s.get(CollectionStrategy, "sec").enabled = False
    assert "schedule_failing|sec" not in _groups()
    # Once the state is readable again, one successful run clears the streak.
    with session() as s, s.begin():
        sec = s.get(CollectionStrategy, "sec")
        sec.enabled, sec.next_run_at = True, clock[0]
        sec.options = {key: value for key, value in sec.options.items()
                       if key != "sec_daily_checked_through"}
    isolation.FAILURES["policy:sec"].retry_at = 0
    schedule.schedule_tick()
    sec = _strategy("sec")
    assert OPTION not in sec.options and sec.last_run_at == clock[0]
    assert "schedule_failing|sec" not in _groups()


def test_turning_a_strategy_off_or_on_clears_its_streak():
    with session() as s, s.begin():
        defaults(s)
        sec = s.get(CollectionStrategy, "sec")
        sec.options = record_failure(record_failure(sec.options, "schedule.failed", INSTANT),
                                     "schedule.failed", INSTANT + timedelta(seconds=30))
    preferences.update_strategy("sec", False)
    assert OPTION not in _strategy("sec").options
    with session() as s, s.begin():
        sec = s.get(CollectionStrategy, "sec")
        sec.options = record_failure(sec.options, "schedule.failed", INSTANT)
    preferences.update_strategy("sec", True)
    sec = _strategy("sec")
    assert sec.enabled and OPTION not in sec.options and sec.options["user_controlled"]
