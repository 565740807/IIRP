"""Collection health uses persisted progress, never new work or provider calls."""

import itertools
import re
from datetime import date, datetime, time, timedelta

import pytest
from iirp.analysis.calendar import ET
from iirp.api import health
from iirp.db import session
from iirp.jobs.batches import defaults
from iirp.messages import decode, msg
from iirp.models import (
    Batch,
    BatchJob,
    CollectionStrategy,
    Job,
    LongPriceSeries,
    Preferences,
    RequestScope,
    Security,
    SourcePoll,
)
from iirp.models.base import uid
from sqlalchemy import func, insert, or_, select, text
from sqlalchemy.dialects import postgresql

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

STAMP = datetime(2026, 10, 23, 18, tzinfo=ET)
OLD = STAMP - timedelta(days=10)
# The first normal retry after the 20:00 short-retry window, and a read after it.
RETRIED = datetime(2026, 10, 24, 1, 30, tzinfo=ET)
LATE = RETRIED + timedelta(minutes=30)


@pytest.fixture(autouse=True)
def healthy_services(monkeypatch, clean_lifecycle):  # noqa: F811
    monkeypatch.setattr(health, "now", lambda: STAMP)
    monkeypatch.setattr("iirp.jobs.providers.sec_configured", lambda: True)
    monkeypatch.setattr("iirp.storage.status.system_database_state",
                        lambda: ({"online": True}, {}, None))
    monkeypatch.setattr("iirp.storage.maintenance.storage_state", lambda: {})
    with session() as s, s.begin():
        defaults(s)
        s.get(CollectionStrategy, "backup").enabled = False
        s.add(SourcePoll(source="sec_latest", last_success_at=STAMP))


def groups():
    result = health.HealthOutput.model_validate(health.health())
    return {group.key: group for group in result.groups}


def history(s, *, created=OLD, status="RUNNING", intent="fetch", pending=True):
    row = Batch(request_id=f"history-{created.isoformat()}-{intent}", scope_key="history",
                kind="sec_history",
                title="synthetic", params={"intent": intent}, trigger="automatic", policy_key="sec",
                status=status, created_at=created, updated_at=created)
    s.add(row)
    s.flush()
    if pending:
        policy = s.get(CollectionStrategy, "sec")
        policy.options = {**policy.options, "history_pending_batch": row.id}
    return row


def linked(s, batch, *, status="QUEUED", stamp=OLD, heartbeat=None, symbol="SYNTH",
           security_id=None):
    scope = RequestScope(batch_id=batch.id, symbol=symbol, security_id=security_id)
    job = Job(kind="sec_discover" if batch.kind == "sec_history" else "market_long_history",
              title="synthetic", target={}, idempotency_key=symbol + batch.id, status=status,
              created_at=stamp, updated_at=stamp, heartbeat_at=heartbeat)
    s.add_all([scope, job])
    s.flush()
    s.add(BatchJob(scope_id=scope.id, job_id=job.id))
    return job


def prices(s, symbol="SYNTH", complete=date(2026, 10, 22), attempted_at=RETRIED, **overrides):
    security = Security(symbol=symbol, calendar="XNYS")
    s.add(security)
    s.flush()
    row = LongPriceSeries(symbol=symbol, security_id=security.id, retain_from=date(2016, 1, 1),
                          complete_through=complete, attempted_at=attempted_at, **overrides)
    s.add(row)
    s.flush()
    return row


def test_weekly_reconcile_stale_despite_healthy_latest_poll():
    completed = STAMP - timedelta(days=8, hours=12)
    with session() as s, s.begin():
        policy = s.get(CollectionStrategy, "sec")
        policy.last_run_at = STAMP
        policy.options = {"sec_weekly_completed_at": completed.isoformat()}
    group = groups()["sec_weekly_stale"]
    # Raised 12 hours ago, eight days after the completion: not yet escalated.
    assert group.since == completed and group.severity == "warning"
    assert decode(group.message)["code"] == "health.sec_weekly_stale"
    assert group.action.kind == "tasks" and group.action.value == "sec"


@pytest.mark.parametrize("age,stale", [(8, False), (9, True)])
def test_weekly_reconcile_uses_actual_completion_time(age, stale):
    with session() as s, s.begin():
        policy = s.get(CollectionStrategy, "sec")
        policy.options = {"sec_weekly_completed_at": (STAMP - timedelta(days=age)).isoformat(),
                          "sec_weekly": "2026-W43"}
    assert ("sec_weekly_stale" in groups()) == stale


@pytest.mark.parametrize("age,stale", [(1, False), (9, True)])
def test_first_install_has_eight_day_weekly_grace(age, stale):
    with session() as s, s.begin():
        history(s, created=STAMP - timedelta(days=age), status="SUCCEEDED")
    assert ("sec_weekly_stale" in groups()) == stale


@pytest.mark.parametrize("legacy", ["week", "weekly_batch", "initial_batch"])
def test_weekly_reconcile_reads_legacy_success_evidence(legacy):
    with session() as s, s.begin():
        if legacy == "week":
            s.get(CollectionStrategy, "sec").options = {"sec_weekly": "2026-W40"}
        else:
            intent = "refresh" if legacy == "weekly_batch" else "fetch"
            history(s, status="SUCCEEDED", intent=intent)
            # A recent range extension is not a completed weekly reconcile.
            history(s, created=STAMP - timedelta(hours=1), status="SUCCEEDED", pending=False)
    assert "sec_weekly_stale" in groups()


def test_recent_legacy_week_is_not_hidden_by_an_older_initial_success():
    with session() as s, s.begin():
        history(s, status="SUCCEEDED")
        policy = s.get(CollectionStrategy, "sec")
        policy.options = {**policy.options, "sec_weekly": "2026-W42"}
    assert "sec_weekly_stale" not in groups()


@pytest.mark.parametrize("suppressed",
                         ["disabled", "history_off", "batch_pause", "job_pause", "no_contact"])
def test_intentional_sec_inactivity_does_not_report_stall(suppressed, monkeypatch):
    with session() as s, s.begin():
        batch = history(s)
        job = linked(s, batch)
        policy = s.get(CollectionStrategy, "sec")
        policy.options = {**policy.options, "sec_weekly_completed_at": OLD.isoformat()}
        if suppressed == "disabled":
            policy.enabled = False
        elif suppressed == "history_off":
            s.get(Preferences, 1).values = {"automatic_history": False}
        elif suppressed == "batch_pause":
            batch.status = "PAUSE_REQUESTED"
        elif suppressed == "job_pause":
            job.requested_action = "pause"
    if suppressed == "no_contact":
        monkeypatch.setattr("iirp.jobs.providers.sec_configured", lambda: False)
    assert not {"sec_weekly_stale", "sec_history_stalled"} & groups().keys()


def test_history_stall_ignores_planner_timestamp_and_unrelated_feed_work():
    with session() as s, s.begin():
        batch = history(s)
        batch.updated_at = STAMP
        linked(s, batch)
        s.add(Job(kind="sec_document", title="synthetic", target={}, idempotency_key="feed",
                  status="SUCCEEDED", finished_at=STAMP, updated_at=STAMP))
    group = groups()["sec_history_stalled"]
    # Stalled for days, so it is also marked as needing handling.
    assert group.since == OLD and decode(group.message)["code"] == "health.unresolved"
    assert decode(decode(group.message)["params"]["message"])["code"] == "health.sec_history_stalled"


@pytest.mark.parametrize("progress",
                         ["heartbeat", "completion", "job_update", "new_round", "finished"])
def test_recent_history_progress_prevents_stall(progress):
    with session() as s, s.begin():
        batch = history(s, created=STAMP if progress == "new_round" else OLD)
        job = linked(s, batch, status="SUCCEEDED" if progress == "finished" else "QUEUED")
        fields = {"heartbeat": "heartbeat_at", "completion": "finished_at",
                  "finished": "finished_at"}
        setattr(job, fields.get(progress, "updated_at"), STAMP)
    assert "sec_history_stalled" not in groups()


def test_finished_round_tasks_outside_the_window_do_not_hide_a_stall():
    with session() as s, s.begin():
        batch = history(s, status="PARTIAL")
        for index in range(3):
            job = linked(s, batch, status="SUCCEEDED", symbol=f"DONE{index}")
            job.finished_at = OLD + timedelta(hours=index)
        # Recent work outside the round is not its progress.
        s.add(Job(kind="sec_discover", title="synthetic", target={}, idempotency_key="other",
                  status="SUCCEEDED", finished_at=STAMP, updated_at=STAMP))
    assert "sec_history_stalled" in groups()


def test_daily_index_rounds_are_not_taken_for_history_or_weekly_rounds():
    with session() as s, s.begin():
        batch = history(s, pending=False)
        batch.params = {"daily_indexes": True, "index_dates": ["2026-10-09"]}
        linked(s, batch)
    assert not {"sec_weekly_stale", "sec_history_stalled"} & groups().keys()


def test_unpointed_active_history_is_checked_but_old_terminal_rounds_are_not():
    with session() as s, s.begin():
        history(s, status="PARTIAL", pending=False)
    assert "sec_history_stalled" not in groups()
    with session() as s, s.begin():
        history(s, created=OLD + timedelta(hours=1), pending=False)
    assert "sec_history_stalled" in groups()


@pytest.mark.parametrize("stamp,complete,attempted,late,day", [
    # Short retries for the missing Friday bar run until 20:00; the next normal
    # retry comes six hours after the last one.
    ("2026-10-23T18:00:00-04:00", "2026-10-22", "2026-10-23T17:30:00-04:00", False, "2026-10-23"),
    ("2026-10-23T20:29:59-04:00", "2026-10-22", "2026-10-23T20:10:00-04:00", False, "2026-10-23"),
    ("2026-10-23T20:30:00-04:00", "2026-10-22", "2026-10-23T19:30:00-04:00", False, "2026-10-23"),
    ("2026-10-24T01:00:00-04:00", "2026-10-22", "2026-10-23T19:30:00-04:00", False, "2026-10-23"),
    ("2026-10-24T02:00:00-04:00", "2026-10-22", "2026-10-24T01:30:00-04:00", True, "2026-10-23"),
    ("2026-10-24T12:00:00-04:00", "2026-10-22", None, False, "2026-10-23"),
    ("2026-10-24T12:00:00-04:00", "2026-10-21", None, True, "2026-10-23"),
    # The 13:00 half day uses the same retry window as a full day.
    ("2026-11-27T18:00:00-05:00", "2026-11-25", "2026-11-27T17:30:00-05:00", False, "2026-11-27"),
    ("2026-11-27T20:29:59-05:00", "2026-11-25", "2026-11-27T20:10:00-05:00", False, "2026-11-27"),
    ("2026-11-27T20:30:00-05:00", "2026-11-25", "2026-11-27T19:30:00-05:00", False, "2026-11-27"),
    ("2026-11-28T02:00:00-05:00", "2026-11-25", "2026-11-28T01:30:00-05:00", True, "2026-11-27"),
    ("2026-11-27T20:30:00-05:00", "2026-11-24", None, True, "2026-11-27"),
    # Until today's retries end, the session before is judged: an older gap stays
    # reported through the evening, a gap of today alone does not.
    ("2026-11-27T18:00:00-05:00", "2026-11-24", None, True, "2026-11-25"),
    ("2026-11-27T20:29:59-05:00", "2026-11-24", None, True, "2026-11-25"),
    ("2026-10-23T17:30:00-04:00", "2026-10-22", None, False, "2026-10-22"),
    ("2026-10-23T20:29:59-04:00", "2026-10-22", None, False, "2026-10-22"),
    # Thanksgiving: the Wednesday session stays the one to judge.
    ("2026-11-26T12:00:00-05:00", "2026-11-24", "2026-11-26T01:30:00-05:00", True, "2026-11-25"),
    # During a session, yesterday's complete series is current.
    ("2026-10-23T15:00:00-04:00", "2026-10-22", None, False, "2026-10-22"),
    ("2026-10-23T15:00:00-04:00", "2026-10-21", "2026-10-23T01:30:00-04:00", True, "2026-10-22"),
])
def test_daily_prices_are_late_only_after_the_retry_window(stamp, complete, attempted, late, day,
                                                          monkeypatch):
    monkeypatch.setattr(health, "now", lambda: datetime.fromisoformat(stamp))
    with session() as s, s.begin():
        prices(s, complete=date.fromisoformat(complete),
               attempted_at=datetime.fromisoformat(attempted) if attempted else None)
    found = groups()
    key = "daily_prices_late|" + day
    assert (key in found) == late
    assert not any(other.startswith("daily_prices_late") and other != key for other in found)
    if late:
        assert found[key].action.value == "prices"
        assert found[key].count == 1
        assert decode(found[key].message) == {"code": "health.daily_prices_late",
                                              "params": {"count": 1, "day": day}}


@pytest.mark.parametrize("clock,day", [("15:59", "2026-10-22"), ("16:00", "2026-10-22"),
                                       ("18:00", "2026-10-22"), ("20:29", "2026-10-22"),
                                       ("20:30", "2026-10-23")])
def test_long_stale_series_stays_reported_after_the_close(clock, day, monkeypatch):
    stamp = datetime.combine(date(2026, 10, 23), time.fromisoformat(clock), ET)
    monkeypatch.setattr(health, "now", lambda: stamp)
    with session() as s, s.begin():
        prices(s, complete=date(2026, 10, 15), attempted_at=stamp - timedelta(hours=1))
    found = groups()
    late = [key for key in found if key.startswith("daily_prices_late")]
    assert late == ["daily_prices_late|" + day]
    assert found[late[0]].since == datetime(2026, 10, 16, 20, 30, tzinfo=ET)


@pytest.mark.parametrize("reverse", [False, True])
def test_long_stale_group_keeps_the_earliest_deadline_across_weekends_and_holidays(
        reverse, monkeypatch):
    monkeypatch.setattr(health, "now", lambda: datetime(2026, 12, 4, 21, tzinfo=ET))
    members = [("FRIDAY", date(2026, 11, 27)), ("WEDNESDAY", date(2026, 11, 25))]
    with session() as s, s.begin():
        for symbol, complete in reversed(members) if reverse else members:
            prices(s, symbol=symbol, complete=complete)
    group = groups()["daily_prices_late|2026-12-04"]
    assert group.count == 2
    # Thanksgiving is closed; the half-day Friday keeps the 20:30 retry deadline.
    assert group.since == datetime(2026, 11, 27, 20, 30, tzinfo=ET)


@pytest.mark.parametrize("calendar,first_missing", [("XNYS", 19), ("XHKG", 20)])
def test_long_stale_start_uses_the_security_calendar(calendar, first_missing, monkeypatch):
    monkeypatch.setattr(health, "now", lambda: LATE)
    with session() as s, s.begin():
        row = prices(s, complete=date(2026, 10, 16))
        s.get(Security, row.security_id).calendar = calendar
    group = groups()["daily_prices_late|2026-10-23"]
    assert group.since == datetime(2026, 10, first_missing, 20, 30, tzinfo=ET)


@pytest.mark.parametrize("excluded",
                         ["disabled", "removed", "initial", "retained_later", "current"])
def test_daily_prices_exclude_non_due_series(excluded, monkeypatch):
    monkeypatch.setattr(health, "now", lambda: LATE)
    with session() as s, s.begin():
        row = prices(s)
        if excluded == "disabled":
            s.get(CollectionStrategy, "market").enabled = False
        elif excluded == "removed":
            row.active = False
        elif excluded == "initial":
            row.complete_through = None
        elif excluded == "retained_later":
            row.retain_from = date(2026, 10, 26)
        else:
            row.complete_through = date(2026, 10, 23)
    assert not any(key.startswith("daily_prices_late") for key in groups())


@pytest.mark.parametrize("complete,watched,late", [
    # Five sessions (October 19-23) without a bar: a watched stock that stopped trading.
    (date(2026, 10, 16), True, False),
    (date(2026, 10, 19), True, True),
    # An index member stays reported; it leaves its list and stops instead.
    (date(2026, 10, 16), False, True),
])
def test_a_watched_stock_that_stopped_trading_is_not_reported_late(complete, watched, late,
                                                                    monkeypatch):
    monkeypatch.setattr(health, "now", lambda: LATE)
    with session() as s, s.begin():
        prices(s, complete=complete, details={"watched": True} if watched else {})
        # Its empty answers end partial, not failed.
        s.add(Job(kind="market_long_history", title="synthetic", target={},
                  idempotency_key="empty", status="PARTIAL", error=msg("market.empty_response"),
                  updated_at=LATE))
    found = groups()
    assert any(key.startswith("daily_prices_late") for key in found) == late
    assert not any(key.startswith("failed|") for key in found)


@pytest.mark.parametrize("gap,late", [
    # Downloaded whole after it stopped trading: 50 sessions missing up to October 23.
    (50, False),
    # Still trading, one session late.
    (1, True),
])
def test_a_former_member_that_stopped_trading_is_not_reported_late(gap, late, monkeypatch):
    from iirp.market.long_prices import sessions

    monkeypatch.setattr(health, "now", lambda: LATE)
    missing = [str(day) for day in sessions(date(2026, 7, 1), date(2026, 10, 23))[-gap:]]
    with session() as s, s.begin():
        prices(s, complete=date(2026, 10, 23),
               details={"former_member": True, "missing_dates": missing})
    assert ("daily_prices_late|2026-10-23" in groups()) == late


@pytest.mark.parametrize("gap,halted", [
    # Answered without a bar for October 21-23 while still in an index: halted or delisted.
    (3, True),
    # Two sessions: still retried and reported late.
    (2, False),
])
def test_a_current_member_that_stopped_trading_has_its_own_notice(gap, halted, monkeypatch):
    from iirp.market.long_prices import sessions

    monkeypatch.setattr(health, "now", lambda: LATE)
    missing = [str(day) for day in sessions(date(2026, 10, 1), date(2026, 10, 23))[-gap:]]
    with session() as s, s.begin():
        prices(s, complete=date(2026, 10, 23), details={"missing_dates": missing,
                                                        "accepted_missing_dates": missing})
        prices(s, symbol="TRADING", complete=date(2026, 10, 23))
    found = groups()
    assert ("daily_prices_late|2026-10-23" in found) != halted
    if halted:
        notice = found["prices_halted"]
        assert notice.severity == "info" and notice.count == 1
        assert notice.action.value == "prices"
        assert decode(notice.message) == {"code": "health.prices_halted", "params": {
            "count": 1, "symbols": ["SYNTH"], "more": 0, "sessions": 3}}
    else:
        assert found["daily_prices_late|2026-10-23"].count == 1
        assert "prices_halted" not in found


def test_the_halted_notice_names_the_first_codes_and_counts_the_rest(monkeypatch):
    monkeypatch.setattr(health, "now", lambda: LATE)
    missing = ["2026-10-21", "2026-10-22", "2026-10-23"]
    symbols = [f"H{index:02d}" for index in range(12)]
    with session() as s, s.begin():
        for symbol in reversed(symbols):
            prices(s, symbol=symbol, complete=date(2026, 10, 23),
                   details={"missing_dates": missing, "accepted_missing_dates": missing})
    found = groups()
    assert not any(key.startswith("daily_prices_late") for key in found)
    assert decode(found["prices_halted"].message) == {"code": "health.prices_halted_more",
        "params": {"count": 12, "symbols": symbols[:10], "more": 2, "sessions": 3}}


@pytest.mark.parametrize("paused", ["batch", "job"])
def test_paused_stock_does_not_hide_another_late_member(paused, monkeypatch):
    monkeypatch.setattr(health, "now", lambda: LATE)
    with session() as s, s.begin():
        first = prices(s)
        prices(s, symbol="OTHER")
        batch = Batch(request_id="daily", scope_key="daily", kind="market_history",
                      title="synthetic", params={"long_prices": True},
                      status="PAUSED" if paused == "batch" else "RUNNING")
        s.add(batch)
        s.flush()
        status = "PAUSED" if paused == "job" else "QUEUED"
        linked(s, batch, security_id=first.security_id, status=status)
    assert groups()["daily_prices_late|2026-10-23"].count == 1


def every_link_paused_scopes(s):
    """The paused scopes read through every link of every open price demand."""
    stopped = health.USER_STOPPED
    open_states = ("QUEUED", "RUNNING", "RETRY_WAIT", "PARTIAL", *stopped)
    batch_stopped = or_(Batch.status.in_(stopped), Batch.requested_action.is_not(None))
    job_stopped = (Job.kind == "market_long_history") & or_(Job.status.in_(stopped),
                                                            Job.requested_action.is_not(None))
    return set(s.execute(
        select(RequestScope.security_id, RequestScope.symbol)
        .join(Batch, Batch.id == RequestScope.batch_id)
        .outerjoin(BatchJob, (BatchJob.scope_id == RequestScope.id) & BatchJob.active.is_(True))
        .outerjoin(Job, Job.id == BatchJob.job_id)
        .where(Batch.kind == "market_history", Batch.params["long_prices"].as_boolean().is_(True),
               Batch.status.in_(open_states), or_(batch_stopped, job_stopped))).all())


DEMANDS = list(itertools.product(
    [("market_history", {"long_prices": True}), ("market_history", {}),
     ("market_history", {"long_prices": False}), ("sec_history", {"long_prices": True})],
    ["QUEUED", "RUNNING", "RETRY_WAIT", "PARTIAL", "PAUSED", "PAUSE_REQUESTED",
     "CANCEL_REQUESTED", "SUCCEEDED", "CANCELLED"],
    [None, "pause"]))
LINKS = [None, *itertools.product(
    [True, False], ["market_long_history", "market_identity"],
    ["QUEUED", "RUNNING", "PAUSED", "CANCEL_REQUESTED", "CANCELLED", "SUCCEEDED", "PARTIAL"],
    [None, "pause", "cancel"])]


def demand(number, kind, params, status, action=None):
    return Batch(id=uid(), request_id=f"demand-{number}", scope_key="daily", kind=kind,
                 title="synthetic", params=params, status=status, requested_action=action)


def price_job(number, kind="market_long_history", status="SUCCEEDED", action=None):
    return Job(id=uid(), kind=kind, title="synthetic", target={}, idempotency_key=f"k{number}",
               status=status, requested_action=action)


def add_in_order(s, rows, scopes, links):
    for group in (rows, scopes):
        s.add_all(group)
        s.flush()
    # A few hundred at a time: the trigger that keeps the batches' job counts runs once for each
    # statement. Sent row by row, each run passes the rows the ones before it left dead in this
    # transaction; thousands in one take most of the statement's time limit.
    for part in itertools.batched(links, 500):
        s.execute(insert(BatchJob).values([
            {"scope_id": link.scope_id, "job_id": link.job_id, "active": link.active is not False}
            for link in part]))


def test_paused_scopes_match_reading_every_link():
    """Every demand and link state gives the same paused scopes as reading all links."""
    batches, securities, scopes, jobs, links = [], [], [], [], []
    cases = itertools.product([(*kind, status, action) for kind, status, action in DEMANDS], LINKS)
    for number, ((kind, params, status, action), link) in enumerate(cases):
        batches.append(demand(number, kind, params, status, action))
        securities.append(Security(id=uid(), symbol=f"S{number}"))
        scopes.append(RequestScope(id=uid(), batch_id=batches[-1].id, symbol=f"S{number}",
                                   security_id=securities[-1].id))
        if link is not None:
            active, job_kind, job_status, job_action = link
            jobs.append(price_job(number, job_kind, job_status, job_action))
            links.append(BatchJob(scope_id=scopes[-1].id, job_id=jobs[-1].id, active=active))
    # One stopped job shared by an open demand and a finished one.
    jobs.append(price_job("shared", status="PAUSED", action="pause"))
    for number, status in (("open", "PARTIAL"), ("done", "SUCCEEDED")):
        batches.append(demand(number, "market_history", {"long_prices": True}, status))
        scopes.append(RequestScope(id=uid(), batch_id=batches[-1].id, symbol="SHARED"))
        links.append(BatchJob(scope_id=scopes[-1].id, job_id=jobs[-1].id))
    with session() as s, s.begin():
        add_in_order(s, batches + securities + jobs, scopes, links)
    with session() as s:
        expected = every_link_paused_scopes(s)
        assert set(s.execute(health._paused_price_query()).all()) == expected
        assert health._paused_price_scopes(s) == (
            {security for security, _ in expected} - {None}, {symbol for _, symbol in expected})
    # Both halves contribute, and most scopes are not paused.
    assert (None, "SHARED") in expected and 100 < len(expected) < len(scopes) / 2


def test_paused_scopes_start_from_stopped_rows_in_a_generic_plan():
    """A prepared statement's generic plan still reads the stopped rows through their indexes."""
    batches = [demand(number, "market_history", {"long_prices": True}, "PARTIAL")
               for number in range(200)]
    scopes = [RequestScope(id=uid(), batch_id=batch.id, symbol=f"S{number}")
              for number, batch in enumerate(batches)]
    jobs = [price_job(number) for number in range(200)]
    links = [BatchJob(scope_id=scope.id, job_id=job.id) for scope, job in zip(scopes, jobs)]
    compiled = health._paused_price_query().compile(
        dialect=postgresql.psycopg.dialect(), compile_kwargs={"render_postcompile": True})
    names = list(compiled.params)
    statement = re.sub(r"%\((\w+)\)s", lambda found: f"${names.index(found[1]) + 1}",
                       compiled.string)
    values = ", ".join(f"'{compiled.params[name]}'" for name in names)
    with session() as s, s.begin():
        add_in_order(s, batches + jobs, scopes, links)
        s.execute(text("ANALYZE job; ANALYZE batch; ANALYZE batch_job; ANALYZE request_scope"))
        s.execute(text("SET LOCAL plan_cache_mode = force_generic_plan"))
        s.execute(text("SET LOCAL enable_seqscan = off"))
        s.execute(text(f"PREPARE paused AS {statement}"))
        plan = "\n".join(s.scalars(text(f"EXPLAIN EXECUTE paused({values})")))
        s.execute(text("DEALLOCATE paused"))
    assert "ix_batch_user_stopped" in plan and "ix_job_user_stopped" in plan


def test_accepted_latest_gap_still_reports_missing_daily_price(monkeypatch):
    monkeypatch.setattr(health, "now", lambda: LATE)
    with session() as s, s.begin():
        prices(s, complete=date(2026, 10, 23), details={"missing_dates": ["2026-10-23"],
                                                    "accepted_missing_dates": ["2026-10-23"]})
    assert groups()["daily_prices_late|2026-10-23"].count == 1


def test_daily_price_deadlines_follow_each_security_calendar(monkeypatch):
    monkeypatch.setattr(health, "now", lambda: LATE)
    with session() as s, s.begin():
        prices(s)
        foreign = prices(s, symbol="FOREIGN")
        s.get(Security, foreign.security_id).calendar = "XHKG"
    group = groups()["daily_prices_late|2026-10-23"]
    assert group.count == 2 and group.since == RETRIED


def strategies(s):
    rows = s.scalars(select(CollectionStrategy).order_by(CollectionStrategy.key))
    return [(row.key, row.options, row.version, row.last_run_at, row.next_run_at) for row in rows]


def test_health_read_does_not_schedule_or_mutate_collection_state(monkeypatch):
    monkeypatch.setattr(health, "now", lambda: LATE)
    with session() as s, s.begin():
        history(s)
        prices(s)
    with session() as s:
        before = strategies(s)
        job_count = s.scalar(select(func.count()).select_from(Job))
        batch_count = s.scalar(select(func.count()).select_from(Batch))
    assert "sec_history_stalled" in groups()
    assert "daily_prices_late|2026-10-23" in groups()
    with session() as s:
        assert before == strategies(s)
        assert s.scalar(select(func.count()).select_from(Job)) == job_count
        assert s.scalar(select(func.count()).select_from(Batch)) == batch_count


def test_optional_features_add_their_own_groups_in_the_health_read(monkeypatch):
    from iirp import extensions

    seen = []
    def feature_groups(s, current):
        seen.append((s.get(SourcePoll, "sec_latest").source, current))
        return [{"key": "feature_issue|synthetic", "severity": "warning",
                 "message": msg("common.unknown"), "since": OLD, "raised": STAMP, "action": None}]
    original = extensions.provided
    monkeypatch.setattr(extensions, "provided", lambda name: (feature_groups,) if name == "HEALTH_GROUPS"
                        else original(name))
    found = groups()
    assert seen == [("sec_latest", STAMP)]
    assert found["feature_issue|synthetic"].severity == "warning"
    assert found["feature_issue|synthetic"].since == OLD


def test_a_poll_raising_three_times_in_a_row_warns_and_its_own_failures_do_not():
    from iirp.jobs.poll_guard import CODE

    def raised(count):
        return msg(CODE, poll="history", error="OperationalError", where="m.f:1", count=count)

    with session() as s, s.begin():
        s.add_all([SourcePoll(source="history", failures=2, last_error=raised(2)),
                   SourcePoll(source="feeds", failures=21,
                              last_error=msg("source.operation_failed", error="HTTPStatusError"))])
    assert not [key for key in groups() if key.startswith("poll_raising")]
    with session() as s, s.begin():
        row = s.get(SourcePoll, "history")
        row.failures, row.last_error = 3, raised(3)
    group = groups()["poll_raising|history"]
    assert group.severity == "warning" and group.action is None
    assert decode(group.message) == {"code": "health.poll_raising", "params": {
        "poll": "history", "count": 3, "error": "OperationalError", "where": "m.f:1"}}
    assert "poll_raising|feeds" not in groups()


def feature(monkeypatch, *found):
    from iirp import extensions

    original = extensions.provided
    monkeypatch.setattr(extensions, "provided", lambda name: (lambda s, current: list(found),)
                        if name == "HEALTH_GROUPS" else original(name))


def test_a_warning_standing_for_a_day_turns_critical_and_asks_for_handling(monkeypatch):
    def group(key, severity="warning", **times):
        return {"key": key, "severity": severity, "message": msg("common.unknown"), "action": None,
                **times}
    feature(monkeypatch, group("day", since=STAMP - timedelta(hours=25)),
            group("raised_late", since=OLD, raised=STAMP - timedelta(hours=23)),
            group("not_raised", since=OLD, raised=None), group("no_time"),
            group("note", "info", since=OLD))
    found = groups()
    assert found["day"].severity == "critical" and found["day"].since == STAMP - timedelta(hours=25)
    assert decode(found["day"].message) == {"code": "health.unresolved", "params": {
        "hours": 25, "message": msg("common.unknown")}}
    assert {key: found[key].severity for key in ("raised_late", "not_raised", "no_time", "note")} == {
        "raised_late": "warning", "not_raised": "warning", "no_time": "warning", "note": "info"}
    assert decode(found["raised_late"].message)["code"] == "common.unknown"


def failed(s, kind, *hours, error=None):
    for hour in hours:
        stamp = STAMP - timedelta(hours=hour)
        s.add(Job(kind=kind, title="synthetic", target={}, idempotency_key=f"{kind}-{hour}",
                  status="FAILED", error=error or msg("job.interrupted", error="OperationalError"),
                  finished_at=stamp, updated_at=stamp))


def test_failures_repeating_for_a_day_escalate_and_a_short_burst_does_not():
    with session() as s, s.begin():
        failed(s, "sec_discover", 30, 2)
        failed(s, "sec_document", 30, 23)
        failed(s, "market_long_history", 47, 30)
    found = {key.split("|")[1]: group for key, group in groups().items() if key.startswith("failed|")}
    # Only the last day's failures are listed and counted; the day before shows they repeat.
    assert set(found) == {"sec_discover", "sec_document"}
    assert found["sec_discover"].severity == "critical" and found["sec_discover"].count == 1
    assert found["sec_discover"].since == STAMP - timedelta(hours=2)
    assert decode(found["sec_discover"].message)["params"]["hours"] == 30
    assert found["sec_document"].severity == "warning" and found["sec_document"].count == 1


def test_index_member_lists_unread_for_three_weekly_updates_are_stale(monkeypatch):
    from iirp.models import IndexConstituentState

    read = STAMP - timedelta(days=21, hours=1)
    with session() as s, s.begin():
        s.add_all([IndexConstituentState(index_name="sp500", updated_at=read),
                   IndexConstituentState(index_name="nasdaq100", updated_at=STAMP - timedelta(days=20))])
    found = groups()
    assert "source_stale|index_nasdaq100" not in found
    group = found["source_stale|index_sp500"]
    assert group.severity == "warning" and group.since == read and group.action is None
    message = decode(group.message)
    assert message["code"] == "health.source_stale" and message["params"]["hours"] == 168.0
    assert message["params"]["source"] == "index_sp500"
    assert datetime.fromisoformat(message["params"]["time"]) == read
    # A day after it was raised it needs handling.
    monkeypatch.setattr(health, "now", lambda: STAMP + timedelta(days=1))
    assert groups()["source_stale|index_sp500"].severity == "critical"
    with session() as s, s.begin():
        s.get(CollectionStrategy, "market").enabled = False
    assert not [key for key in groups() if key.startswith("source_stale")]


def test_stale_source_reads_three_of_the_longest_intervals():
    hour = timedelta(hours=1)
    assert health.stale_source("feed", None, hour, STAMP) is None
    assert health.stale_source("feed", STAMP - 3 * hour, hour, STAMP) is None
    group = health.stale_source("feed", STAMP - 3 * hour - timedelta(seconds=1), hour, STAMP)
    assert group["key"] == "source_stale|feed" and group["raised"] == STAMP - timedelta(seconds=1)


def test_database_incidents_are_counted_beside_the_groups():
    from iirp import incidents

    incidents.record("lock_timeouts", (STAMP - timedelta(hours=1)).timestamp())
    incidents.record("lock_timeouts", (STAMP - timedelta(hours=25)).timestamp())
    incidents.record("ownership_losses", (STAMP - timedelta(days=6)).timestamp())
    result = health.HealthOutput.model_validate(health.health())
    assert result.status == "ok"
    assert [(item.kind, item.count, item.hours, item.complete) for item in result.counts] == [
        ("lock_timeouts", 1, 24, True), ("statement_timeouts", 0, 24, True),
        ("ownership_losses", 1, 168, True)]


def test_a_failing_schedule_escalates_only_once_its_streak_spans_a_day():
    from iirp.jobs.strategy_failures import OPTION, StrategyFailures

    def streak(first, last):
        with session() as s, s.begin():
            market = s.get(CollectionStrategy, "market")
            stored = StrategyFailures(3, "schedule.failed", first, last).stored()
            market.options = {**(market.options or {}), OPTION: stored}
        return groups()["schedule_failing|market"]

    # Raised at an unrecorded run: three failures within minutes, days ago, stay a warning.
    assert streak(OLD, OLD + timedelta(minutes=5)).severity == "warning"
    group = streak(OLD, OLD + timedelta(days=1))
    assert group.severity == "critical" and decode(group.message)["code"] == "health.unresolved"
