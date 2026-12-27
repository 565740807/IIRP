"""Is the system working? Current problems grouped by cause, each with a way to act.

Only present conditions count: the worker and its main loop, SEC configuration,
polling and collection progress, overdue SEC company facts, stocks whose company or share count
does not fit (``iirp.market.identity``), sources not read for several of their intervals,
collection strategies that keep failing, late daily prices, source cooldowns, disk space, its
forecast and the idle backfills it holds, backups, their run time and restore checks, and work
that failed in the last day.
Old partial history (for example latest-filing rounds from older versions) is not a
problem to act on and is not counted.
A warning standing for a day turns critical and says it needs handling. Database
incidents of the last day or week are counted beside the groups (``iirp.incidents``).
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, literal, or_, select, union_all

from iirp import incidents, stored_preferences
from iirp.access import owner_only
from iirp.api.insider_schemas import Output
from iirp.db import session
from iirp.guest import cleanup as guest_cleanup
from iirp.market import identity
from iirp.messages import decode, msg
from iirp.models import (
    ACTIVE,
    TERMINAL,
    Batch,
    BatchJob,
    CollectionStrategy,
    IndexConstituentState,
    Job,
    LongPriceSeries,
    RequestScope,
    Security,
    SourceBudget,
    SourcePoll,
    is_long_price_update,
    now,
)
from iirp.sec import ticker_table

router = APIRouter(prefix="/api/v1/system")

FAILED_WINDOW = timedelta(hours=24)
POLL_STALE = timedelta(minutes=75)
# Backups run weekly; one missed run plus a day is worth a warning.
BACKUP_STALE = timedelta(days=8)
SEC_WEEKLY_STALE = timedelta(days=8)
SEC_HISTORY_STALE = timedelta(hours=24)
PRICE_LATE = timedelta(hours=2)
# Short retries for a missing latest bar end at 20:00 Eastern; a retry queued
# just before then still finishes within this grace.
PRICE_RETRY_GRACE = timedelta(minutes=30)
# Codes of halted series named in their notice; the rest are counted.
HALTED_SHOWN = 10
USER_STOPPED = ("PAUSED", "PAUSE_REQUESTED", "CANCEL_REQUESTED")
RETRY_LIMIT = 200
# A coordinator round normally ends within seconds and startup within half a
# minute. A minute without a completed round means its main loop is stuck or
# failing on every attempt while the liveness heartbeat continues.
LOOP_STALE = timedelta(seconds=60)
# Outcomes that are answers, not faults: a filing ticker Yahoo does not know.
EXPECTED = {"market.identity_fields_missing"}
# Warn when the restore check's need is forecast to meet free space within this many days.
DISK_FORECAST_DAYS = 14
# Growth is read since the newest backup at least this old; backups run weekly.
FORECAST_BASE = timedelta(days=3)
# Each weekly backup is checked by restoring it unless one was within six days, so two checks in
# a row are under two weeks apart; past this, at least two in a row have failed.
RESTORE_CHECK_STALE = timedelta(days=15)
# A backup with its restore check stops at the maintenance limit; warn past this share of it.
BACKUP_SHARE = 0.5
# A polled source is stale once its last success is this many of its longest intervals old.
STALE_INTERVALS = 3
# A warning standing this long turns critical and asks to be handled.
ESCALATE_AFTER = timedelta(hours=24)


class HealthAction(Output):
    kind: str
    """``retry`` (POST /system/health/retry with the group key), ``tasks`` (filtered task list),
    ``sec_contact`` (the SEC contact dialog) or ``command``."""
    value: str | None = None


class HealthGroup(Output):
    key: str
    severity: str
    message: str
    count: int = 1
    since: datetime | None = None
    action: HealthAction | None = None


class HealthCount(Output):
    kind: str
    """``lock_timeouts`` or ``statement_timeouts`` of the last day, ``ownership_losses``
    (the worker losing its singleton lock) of the last week."""
    count: int
    hours: int
    complete: bool = Field(description="False when older records were already cut: a lower bound.")


class HealthOutput(Output):
    status: str
    checked_at: datetime
    groups: list[HealthGroup] = Field(default_factory=list)
    counts: list[HealthCount] = Field(default_factory=list)


class RetryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=200)


class RetryOutput(Output):
    retried: int


def _code(error: str | None) -> str:
    message = decode(error)
    if message:
        return message["code"] + ":" + str(sorted((message.get("params") or {}).items()))[:80]
    return (error or "")[:80]


def stale_source(source, last_success, interval, current):
    """A warning for a source last read successfully ``STALE_INTERVALS`` of its longest
    configured interval ago, else None.

    Optional features report their own polled sources through ``HEALTH_GROUPS`` with this.
    A source never read successfully is left to its own failure reports.
    """
    if last_success is None or current - last_success <= STALE_INTERVALS * interval:
        return None
    return {"key": f"source_stale|{source}", "severity": "warning", "since": last_success,
            "raised": last_success + STALE_INTERVALS * interval,
            "message": msg("health.source_stale", source=source, time=last_success.isoformat(),
                           hours=round(interval / timedelta(hours=1), 1)),
            "action": None}


def _stale_indices(s, current):
    """Index member lists update once a week at the configured weekday and time."""
    policy = s.get(CollectionStrategy, "market")
    if not policy or not policy.enabled:
        return []
    stale = (stale_source(f"index_{row.index_name}", row.updated_at, timedelta(days=7), current)
             for row in s.scalars(select(IndexConstituentState).order_by(IndexConstituentState.index_name)))
    return [group for group in stale if group]


def _failed(s, current):
    """Failed work of the last day by kind and reason.

    The day before is read too: a failure of a kind and reason that has repeated for a
    day is raised from its first time, so it escalates like other standing warnings.
    """
    from iirp.jobs.registry import registered_kinds

    recent = Job.updated_at > current - FAILED_WINDOW
    rows = s.execute(
        select(Job.kind, Job.error, func.count().filter(recent), func.min(Job.updated_at).filter(recent),
               func.min(Job.updated_at), func.max(Job.updated_at))
        .where(Job.status == "FAILED", Job.updated_at > current - 2 * FAILED_WINDOW,
               # Set together with updated_at when a job fails; ix_job_kind_status_finished
               # reads the last days' jobs instead of every kept failure.
               Job.finished_at > current - 2 * FAILED_WINDOW, Job.kind.in_(registered_kinds()))
        .group_by(Job.kind, Job.error)
    ).all()
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for kind, error, count, since, first, last in rows:
        if (decode(error) or {}).get("code") in EXPECTED:
            continue
        key = (kind, _code(error))
        group = groups.setdefault(key, {"count": 0, "since": since, "error": error, "first": first, "last": last})
        group["count"] += count
        group["since"] = min(filter(None, (group["since"], since)), default=None)
        group["first"], group["last"] = min(group["first"], first), max(group["last"], last)
    return [
        {"key": f"failed|{kind}|{code}", "severity": "warning",
         "message": msg("health.failed", kind=kind, count=value["count"], reason=value["error"] or msg("common.unknown")),
         "count": value["count"], "since": value["since"], "action": {"kind": "retry", "value": f"failed|{kind}|{code}"},
         "raised": value["first"] if value["last"] - value["first"] >= FAILED_WINDOW else None}
        for (kind, code), value in sorted(groups.items(), key=lambda item: -item[1]["count"])
        if value["count"]
    ]


def _escalate(groups, current):
    """A warning standing for ``ESCALATE_AFTER`` turns critical and says it needs handling.

    A group's ``raised`` is when its warning began, ``since`` when that is not given;
    groups without either (missing contact, low disk and its forecast, slow backups) are
    not escalated.
    """
    for group in groups:
        raised = group.pop("raised", group.get("since"))
        if group["severity"] == "warning" and raised and current - raised >= ESCALATE_AFTER:
            group["severity"] = "critical"
            group["message"] = msg("health.unresolved", hours=int((current - raised) / timedelta(hours=1)),
                                   message=group["message"])
    return groups


def _sec_facts(s, current):
    """More than ``overdue_warn_share`` of the companies whose SEC company facts are kept are
    overdue (``iirp.sec.xbrl_fetch.overdue_warning``); raised when the share was passed."""
    from iirp.sec import xbrl_fetch

    if not xbrl_fetch.config()["enabled"]:
        return []
    found = xbrl_fetch.overdue_warning(s, current)
    if found is None:
        return []
    overdue, covered, since = found
    return [{"key": "sec_facts_overdue", "severity": "warning", "since": since,
             "message": msg("health.sec_facts_overdue", count=overdue, covered=covered,
                            days=xbrl_fetch.config()["overdue_days"]),
             "action": None}]


def _stopped(batch):
    return batch is not None and (batch.status in USER_STOPPED or batch.requested_action)


def _user_stopped(model):
    # Literal states let a prepared statement's generic plan match the whole predicate
    # of the partial ``ix_*_user_stopped`` indexes; bound parameters cannot be matched.
    states = [literal(state, literal_execute=True) for state in USER_STOPPED]
    return or_(model.status.in_(states), model.requested_action.is_not(None))


def _history_rounds():
    # Daily-index rounds have their own pointer and never stand for the history round.
    return select(Batch).where(Batch.kind == "sec_history", Batch.policy_key == "sec",
                               Batch.trigger == "automatic",
                               Batch.params["daily_indexes"].astext.is_distinct_from("true"))


def _pending_round(s, policy):
    """The pointed history round, else the newest unfinished one."""
    pending_id = policy.options.get("history_pending_batch")
    pending = s.get(Batch, pending_id) if pending_id else None
    if pending is not None:
        return pending
    unfinished = Batch.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT", *USER_STOPPED))
    newest = (Batch.created_at.desc(), Batch.id.desc())
    return s.scalar(_history_rounds().where(unfinished).order_by(*newest).limit(1))


def _round_job(pending):
    """Whether the job being read is linked to the round.

    A round can link tens of thousands of finished tasks. Reads start from the job
    indexes (unfinished tasks, or SEC tasks finished inside the stall window) and
    probe each candidate's links; OFFSET 0 keeps the planner from reading every
    link of the round instead.
    """
    return (select(BatchJob.job_id).join(RequestScope, RequestScope.id == BatchJob.scope_id)
            .where(RequestScope.batch_id == pending.id, BatchJob.active.is_(True),
                   BatchJob.job_id == Job.id)
            .offset(0).exists())


def _weekly_since(s, policy, first):
    """When weekly reconciliation last completed, or since when it has been awaited."""
    from iirp.analysis.calendar import ET

    completed = policy.options.get("sec_weekly_completed_at")
    if completed:
        return datetime.fromisoformat(completed)
    # Legacy rounds have no completion timestamp. Combine a successful
    # weekly/initial round with the end of a legacy ISO week, newest wins.
    weekly_or_first = or_(Batch.params["intent"].astext == "refresh",
                          Batch.id == (first.id if first else ""))
    success = s.scalar(_history_rounds().where(Batch.status == "SUCCEEDED", weekly_or_first)
                       .order_by(Batch.updated_at.desc(), Batch.id.desc()).limit(1))
    since = success.updated_at if success else None
    if policy.options.get("sec_weekly"):
        year, week = policy.options["sec_weekly"].split("-W")
        legacy_week = datetime.fromisocalendar(int(year), int(week), 7).replace(tzinfo=ET)
        since = max(since, legacy_week) if since else legacy_week
    return since or (first.created_at if first else None)


def _round_progress(s, pending, current):
    """The latest sign of progress: creation, unfinished tasks, or tasks finished recently.

    Older finished tasks cannot prevent a stall, so they are not read.
    """
    from iirp.jobs.registry import CORE_LANES

    recent = (Job.kind.in_(sorted(CORE_LANES["sec"][1])) & Job.status.in_(TERMINAL)
              & (Job.finished_at >= current - SEC_HISTORY_STALE))
    stamps = select(func.max(Job.updated_at), func.max(Job.heartbeat_at), func.max(Job.finished_at))
    linked = or_(Job.status.in_(ACTIVE), recent), _round_job(pending)
    progress = s.execute(stamps.where(*linked)).one()
    return max(stamp for stamp in (pending.created_at, *progress) if stamp is not None)


def _round_paused(s, pending):
    if _stopped(pending):
        return True
    if pending is None:
        return False
    stopped = select(Job.id).where(Job.status.in_(ACTIVE), _round_job(pending), _user_stopped(Job))
    return s.scalar(stopped.limit(1)) is not None


def _sec_progress(s, policy, current):
    """Read the pending round only; latest-feed activity cannot hide stalled history."""
    saved = stored_preferences.saved(s)
    if saved and not saved.values.get("automatic_history", True):
        return []
    pending = _pending_round(s, policy)
    if _round_paused(s, pending):
        return []
    groups = []
    first = s.scalar(_history_rounds().order_by(Batch.created_at, Batch.id).limit(1))
    weekly_since = _weekly_since(s, policy, first)
    if weekly_since and current - weekly_since > SEC_WEEKLY_STALE:
        groups.append({"key": "sec_weekly_stale", "severity": "warning", "since": weekly_since,
                       "raised": weekly_since + SEC_WEEKLY_STALE,
                       "message": msg("health.sec_weekly_stale"),
                       "action": {"kind": "tasks", "value": "sec"}})
    if pending and pending.status not in ("SUCCEEDED", "CANCELLED"):
        since = _round_progress(s, pending, current)
        if current - since > SEC_HISTORY_STALE:
            groups.append({"key": "sec_history_stalled", "severity": "warning", "since": since,
                           "raised": since + SEC_HISTORY_STALE,
                           "message": msg("health.sec_history_stalled"),
                           "action": {"kind": "tasks", "value": "sec"}})
    return groups


@dataclass(frozen=True)
class JudgedSession:
    """The daily session whose missing bars count as late, for one exchange calendar."""

    day: date
    before: date
    # When the session's retries end; bars still missing afterwards are late.
    deadline: datetime
    # A later session has already closed, so missing ``day`` means two sessions behind.
    superseded: bool


def _retries_end(day, calendar):
    from iirp.analysis.calendar import session_bounds
    from iirp.market.long_prices import retry_until

    close = session_bounds(day, calendar)[1]
    return max(close + PRICE_LATE, retry_until(day) + PRICE_RETRY_GRACE)


def _judged_session(current, calendar):
    """The latest session whose retries have ended.

    From a close until its retries end, the session before is judged instead: today's
    gap is still being retried, while older gaps stay reported through the evening.
    """
    from iirp.analysis.calendar import last_completed_session, previous_session

    day = last_completed_session(current, calendar)
    deadline = _retries_end(day, calendar)
    if current >= deadline:
        return JudgedSession(day, previous_session(day, calendar), deadline, False)
    day = previous_session(day, calendar)
    return JudgedSession(day, previous_session(day, calendar), _retries_end(day, calendar), True)


def _missing(row, day):
    return row.complete_through < day or str(day) in row.details.get("missing_dates", [])


def _late_since(row, judged, calendar):
    """When a series became late for the judged session, or None while it is not."""
    from iirp.analysis.calendar import next_session

    if row.retain_from > judged.day or not _missing(row, judged.day):
        return None
    if row.complete_through < judged.before:
        first_missing = next_session(row.complete_through, calendar, inclusive=False)
        return _retries_end(first_missing, calendar)
    if judged.superseded:
        return judged.deadline
    # Only the judged session is missing: late once a fetch after its retries still
    # lacked it. Without such a fetch the series is reported when the next session
    # closes, about a day later; a stuck worker or coordinator has its own warnings.
    if row.attempted_at and row.attempted_at >= judged.deadline:
        return row.attempted_at
    return None


def _paused_price_query():
    """Scopes of open long price demands that a user stopped, directly or through a job.

    Open price demands link tens of thousands of finished jobs (a demand that ends
    PARTIAL stays open), while stopped demands and jobs are few. Each half starts from
    the stopped rows instead of reading every link: a stopped demand's scopes, and the
    scopes actively linked to a stopped long price job.
    """
    open_states = ("QUEUED", "RUNNING", "RETRY_WAIT", "PARTIAL", *USER_STOPPED)
    price_demand = (Batch.kind == "market_history",
                    is_long_price_update(Batch),
                    Batch.status.in_(open_states))
    scopes = (select(RequestScope.security_id, RequestScope.symbol)
              .join(Batch, Batch.id == RequestScope.batch_id))
    stopped_demand = scopes.where(*price_demand, _user_stopped(Batch))
    active_link = (BatchJob.scope_id == RequestScope.id) & BatchJob.active.is_(True)
    stopped_job = (scopes.join(BatchJob, active_link).join(Job, Job.id == BatchJob.job_id)
                   .where(*price_demand, Job.kind == "market_long_history", _user_stopped(Job)))
    return union_all(stopped_demand, stopped_job)


def _paused_price_scopes(s):
    """Securities whose long daily price work the user paused or asked to stop."""
    securities, symbols = set(), set()
    for security_id, symbol in s.execute(_paused_price_query()):
        securities.add(security_id)
        symbols.add(symbol)
    securities.discard(None)
    return securities, symbols


def _raising_polls(s):
    """Source polls whose runs raised ``WARN_AFTER`` times in a row (``iirp.jobs.poll_guard``);
    the warning clears with the next run that returns."""
    from iirp.jobs.poll_guard import WARN_AFTER, consecutive

    for row in s.scalars(select(SourcePoll).where(SourcePoll.failures >= WARN_AFTER)
                         .order_by(SourcePoll.source)):
        if (count := consecutive(row.last_error)) >= WARN_AFTER:
            params = decode(row.last_error)["params"]
            # When the warning began is not kept; a stale source escalates instead.
            yield {"key": f"poll_raising|{row.source}", "severity": "warning",
                   "since": row.last_success_at, "raised": None,
                   "message": msg("health.poll_raising", poll=row.source, count=count,
                                  error=params.get("error"), where=params.get("where")),
                   "action": None}


def _late_prices(s, current):
    """Series still missing a completed session after its retries.

    A late latest bar is retried until 20:00 Eastern on the session date (half
    days included), then after the normal retry delay. A series counts once a
    fetch made after the window still lacked the session, or when it is also
    missing the session before it. A ``quiet`` watched-only or former member's series
    is not counted; a current list's ``halted`` one is listed in a separate notice
    instead (its stock may have been halted or delisted).
    """
    from iirp.market.long_prices import config, halted, quiet

    policy = s.get(CollectionStrategy, "market")
    if not policy or not policy.enabled:
        return []
    # A paused scope suppresses only its own security. Other delayed members
    # must still be visible, even when both belong to the same daily demand.
    paused_ids, paused_symbols = _paused_price_scopes(s)
    late = {}
    judged = {}
    stopped = []
    initialized = LongPriceSeries.active.is_(True), LongPriceSeries.complete_through.is_not(None)
    series = select(LongPriceSeries, Security.calendar).join(Security).where(*initialized)
    for row, calendar in s.execute(series):
        if row.security_id in paused_ids or row.symbol in paused_symbols:
            continue
        calendar = calendar or "XNYS"
        if calendar not in judged:
            judged[calendar] = _judged_session(current, calendar)
        if quiet(row, judged[calendar].day, calendar):
            # A watched-only or former member's stock that stopped trading.
            continue
        if halted(row, judged[calendar].day, calendar):
            stopped.append(row.symbol)
            continue
        since = _late_since(row, judged[calendar], calendar)
        if since is None:
            continue
        group = late.setdefault(judged[calendar].day, {"count": 0, "since": since})
        group["count"] += 1
        group["since"] = min(group["since"], since)
    # ``since`` is when the series became late; the warning may follow a session later
    # (after a holiday, days later), so this group is not escalated.
    groups = [{"key": f"daily_prices_late|{day}", "severity": "warning", **group, "raised": None,
               "message": msg("health.daily_prices_late", count=group["count"], day=str(day)),
               "action": {"kind": "tasks", "value": "prices"}}
              for day, group in sorted(late.items())]
    if stopped:
        stopped.sort()
        more = len(stopped) - HALTED_SHOWN
        code = "health.prices_halted_more" if more > 0 else "health.prices_halted"
        groups.append({"key": "prices_halted", "severity": "info", "count": len(stopped),
                       "message": msg(code, count=len(stopped), symbols=stopped[:HALTED_SHOWN],
                                      more=max(more, 0), sessions=config()["halted_sessions"]),
                       "action": {"kind": "tasks", "value": "prices"}})
    return groups


def _failing_strategies(s):
    """Enabled collection strategies whose recent runs all failed; other schedules still run."""
    from iirp.jobs.strategy_failures import WARN_AFTER, StrategyFailures

    groups = []
    for strategy in s.scalars(select(CollectionStrategy).where(CollectionStrategy.enabled.is_(True))
                              .order_by(CollectionStrategy.key)):
        streak = StrategyFailures.read(strategy.options)
        if streak and streak.count >= WARN_AFTER:
            groups.append({"key": f"schedule_failing|{strategy.key}", "severity": "warning",
                           "count": streak.count, "since": streak.since,
                           # Raised at an unrecorded run; a streak spanning a day counts from its start.
                           "raised": streak.since if streak.last - streak.since >= ESCALATE_AFTER else None,
                           "message": msg("health.schedule_failing",
                                          strategy=msg(f"health.strategy.{strategy.key}"),
                                          count=streak.count, time=streak.since.isoformat()),
                           "action": None})
    return groups


def _backup_started(entry):
    """A backup directory is named by its start (``scripts/backup.py``)."""
    try:
        return datetime.strptime(entry["name"][:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except (KeyError, TypeError, ValueError):
        return None


def _disk_forecast(storage, current):
    """(days, need, free): when the restore check's need meets free space on a disk it writes
    to, at the growth since the newest backup at least ``FORECAST_BASE`` old, whose manifest
    holds the sizes then; the sooner of the runtime disk and a restore server's own disk."""
    from iirp.storage.capacity import GROWTH_KEYS, RESTORE_PARTS, days_to_low_disk, restore_need

    reserve = storage.get("min_free_bytes")
    if reserve is None or storage.get("database") is None:
        return None
    backups = [(started, entry) for entry in storage.get("backup_list", [])
               if (started := _backup_started(entry)) is not None]
    bases = [(started, entry) for started, entry in backups
             if entry.get("database_size_bytes") and started <= current - FORECAST_BASE]
    if not bases:
        return None
    started, base = max(bases, key=lambda item: item[0])
    shared = storage.get("restore_disk_shared", True)
    # (free, the check's parts written there, growth taking it, backups kept there)
    disks = [(storage.get("free_bytes"), RESTORE_PARTS if shared else ("files",), GROWTH_KEYS,
              not storage.get("backup_dir_configured"))]
    if not shared:
        disks.append((storage.get("restore_free_bytes"), ("databases",), ("dumps", "pool"),
                      bool(storage.get("backups_on_restore_disk"))))
    found = []
    for free, parts, taken, on_disk in disks:
        if free is None:
            continue
        # Kept dumps take a disk's space only while backups are kept on it.
        dumps = [(when, (entry.get("dump_bytes") or 0) * on_disk) for when, entry in backups]
        # Packs grow by the new objects each week; a base without a pack total counts none.
        pool = (storage.get("backup_pack_bytes") or 0) * on_disk
        base_pool = pool if base.get("pool_bytes") is None else base["pool_bytes"] * on_disk
        now_sizes = {"database": storage["database"], "payload": storage["bytes"],
                     "objects": storage["objects"], "dumps": sum(size for _, size in dumps),
                     "pool": pool}
        then_sizes = {"database": base["database_size_bytes"], "payload": base["object_bytes"],
                      "objects": base["object_count"], "pool": base_pool,
                      "dumps": sum(size for when, size in dumps if when < started)}
        days = days_to_low_disk(free, reserve, now_sizes, then_sizes,
                                (current - started).total_seconds(), taken, parts)
        if days is not None:
            need = restore_need(storage["database"], storage["bytes"], storage["objects"],
                                reserve, parts)
            found.append((days, need, free))
    return min(found, default=None)


def _idle_disk(storage):
    """(free, need) of a disk with less free space than idle backfills leave (``disk_low`` of
    ``iirp.jobs.idle``, from the storage inventory's sizes): all of them wait until it has more."""
    from iirp.jobs.idle import at_least
    from iirp.storage.capacity import RESTORE_PARTS, restore_need

    sizes = [storage.get(key) for key in ("database", "bytes", "objects", "min_free_bytes")]
    if None in sizes:
        return None
    shared = storage.get("restore_disk_shared", True)
    disks = [(storage.get("free_bytes"),
              at_least(restore_need(*sizes, RESTORE_PARTS if shared else ("files",))))]
    if not shared:
        disks.append((storage.get("restore_free_bytes"), restore_need(*sizes, ("databases",))))
    return next(((free, need) for free, need in disks if free is not None and free < need), None)


def _restore_check_since(storage):
    """When the newest backup that passed its restore check passed it; without one, when the
    oldest backup finished."""
    def newest(key, pick):
        return pick((datetime.fromisoformat(entry[key]) for entry in storage.get("backup_list", [])
                     if entry.get(key)), default=None)

    return newest("restore_verified_at", max) or newest("completed_at", min)


def _backup_seconds(storage):
    """Run time of the newest verified backup, from its start to its restore check's end."""
    verified = [(started, entry["restore_verified_at"]) for entry in storage.get("backup_list", [])
                if entry.get("restore_verified_at") and (started := _backup_started(entry))]
    if not verified:
        return None
    started, finished = max(verified)
    return (datetime.fromisoformat(finished) - started).total_seconds()


def health() -> dict:
    from iirp.jobs.providers import sec_configured
    from iirp.storage.maintenance import storage_state
    from iirp.storage.status import system_database_state

    current = now()
    groups = []
    worker, *_ = system_database_state()
    if worker["online"] is False:
        groups.append({"key": "worker_offline", "severity": "critical",
                       "message": msg("health.worker_offline"), "since": worker.get("last_seen"),
                       "action": {"kind": "command", "value": "./iirp start"}})
    elif worker["online"] is None:
        groups.append({"key": "database", "severity": "critical", "message": msg("health.database_unreadable"),
                       "action": {"kind": "command", "value": "./iirp status"}})
        return {"status": "issues", "checked_at": current, "groups": groups}
    elif worker.get("progress") and current - worker["progress"] > LOOP_STALE:
        progress = worker["progress"]
        groups.append({"key": "coordinator_stalled", "severity": "critical", "since": progress,
                       "message": msg("health.coordinator_stalled", time=progress.isoformat()),
                       "action": {"kind": "command", "value": "./iirp restart"}})
    from iirp.extensions import provided, sources
    source_policies = sources()
    known_sources = {"sec", "yfinance"} | source_policies.keys()
    with session() as s:
        sec = s.get(CollectionStrategy, "sec")
        if sec is not None and sec.enabled:
            if not sec_configured():
                groups.append({"key": "sec_contact", "severity": "warning", "message": msg("health.sec_contact_missing"),
                               "action": {"kind": "sec_contact"}})
            else:
                poll = s.get(SourcePoll, "sec_latest")
                if poll is not None and poll.failures >= 3:
                    groups.append({"key": "sec_poll_failing", "severity": "warning", "since": poll.last_success_at,
                                   "message": msg("health.sec_poll_failing", count=poll.failures,
                                                  reason=poll.last_error or msg("common.unknown")),
                                   "action": {"kind": "tasks", "value": "sec"}})
                elif poll is not None and poll.last_success_at and current - poll.last_success_at > POLL_STALE:
                    groups.append({"key": "sec_poll_stale", "severity": "warning", "since": poll.last_success_at,
                                   "raised": poll.last_success_at + POLL_STALE,
                                   "message": msg("health.sec_poll_stale", time=poll.last_success_at.isoformat()),
                                   "action": {"kind": "tasks", "value": "sec"}})
                groups.extend(_sec_progress(s, sec, current))
                groups.extend(_sec_facts(s, current))
        groups.extend(_raising_polls(s))
        groups.extend(_stale_indices(s, current))
        groups.extend(_late_prices(s, current))
        for budget in s.scalars(select(SourceBudget)):
            if budget.provider not in known_sources:
                continue
            if budget.provider in source_policies and not source_policies[budget.provider].system_health:
                continue
            if budget.next_allowed_at > current + timedelta(seconds=60):
                groups.append({"key": f"cooldown|{budget.provider}", "severity": "info",
                               "message": msg("health.source_cooldown", source=budget.provider,
                                              until=budget.next_allowed_at.isoformat()),
                               "action": None})
        groups.extend(identity.health_groups(s, current))
        groups.extend(ticker_table.health_groups(s, current))
        groups.extend(_failed(s, current))
        groups.extend(_failing_strategies(s))
        groups.extend(guest_cleanup.health_groups(s, current))
        for check in provided("HEALTH_GROUPS"):
            groups.extend(check(s, current))
        backup = s.get(CollectionStrategy, "backup")
        backup_on = bool(backup and backup.enabled)
    storage = storage_state()
    if storage.get("disk_pressure"):
        groups.append({"key": "disk_low", "severity": "warning",
                       "message": msg("health.disk_low", free=storage.get("free_bytes"), minimum=storage.get("min_free_bytes")),
                       "action": None})
    forecast = _disk_forecast(storage, current)
    if forecast and forecast[0] < DISK_FORECAST_DAYS:
        groups.append({"key": "disk_forecast", "severity": "warning", "action": None,
                       "message": msg("health.disk_forecast", days=int(forecast[0]),
                                      free=forecast[2], need=forecast[1])})
    if not storage.get("disk_pressure") and (short := _idle_disk(storage)):
        groups.append({"key": "idle_disk_low", "severity": "warning", "action": None,
                       "message": msg("health.idle_disk_low", free=short[0], need=short[1])})
    if backup_on:
        from iirp.storage.maintenance import BACKUP_MAX_SECONDS

        seconds = _backup_seconds(storage)
        if seconds is not None and seconds > BACKUP_SHARE * BACKUP_MAX_SECONDS:
            groups.append({"key": "backup_slow", "severity": "warning", "action": None,
                           "message": msg("health.backup_slow", minutes=round(seconds / 60),
                                          limit=BACKUP_MAX_SECONDS // 3600)})
        completed = [entry.get("completed_at") for entry in storage.get("backup_list", []) if entry.get("completed_at")]
        latest = max((datetime.fromisoformat(value) for value in completed), default=None)
        stale = latest is None or current - latest > BACKUP_STALE
        if stale and not _listing_predates(storage, latest):
            groups.append({"key": "backup_stale", "severity": "warning", "since": latest,
                           "raised": latest + BACKUP_STALE if latest else None,
                           "message": msg("health.backup_stale", time=latest.isoformat()) if latest else msg("health.backup_none"),
                           "action": {"kind": "command", "value": "./iirp backup"}})
        checked = _restore_check_since(storage)
        if not stale and checked and current - checked > RESTORE_CHECK_STALE:
            groups.append({"key": "restore_check_stale", "severity": "warning", "since": checked,
                           "raised": checked + RESTORE_CHECK_STALE,
                           "message": msg("health.restore_check_stale", time=checked.isoformat()),
                           "action": {"kind": "tasks", "value": "maintenance"}})
    groups.extend(_backup_location(storage))
    counts = [incidents.count(kind, current.timestamp()) for kind in incidents.WINDOWS]
    return {"status": "ok" if not groups else "issues", "checked_at": current,
            "groups": _escalate(groups, current), "counts": counts}


def _listing_predates(storage, latest) -> bool:
    """Whether the backup listing was read before its newest backup became stale, so a newer
    backup may be missing from it. The listing is read again in the background when a page asks
    for it (this read started it), so the next read answers; a listing that failed to be read
    again is trusted as it is."""
    measured = storage.get("inventory_measured_at")
    if latest is None or not measured or storage.get("inventory_status") == "failed":
        return False
    return datetime.fromisoformat(measured) < latest + BACKUP_STALE


def _backup_location(storage):
    """The configured backup directory cannot take a backup (each backup fails until it can),
    or its backups near IIRP_BACKUP_MAX_BYTES. Unconfigured, backups stay on the runtime disk
    and ``disk_low`` covers them."""
    from iirp.storage import backup_location

    reason = backup_location.problem()
    if reason:
        return [{"key": "backup_location", "severity": "warning", "action": None,
                 "message": msg("health.backup_location_" + reason)}]
    limit, used = storage.get("backup_max_bytes"), storage.get("backups")
    if limit and used is not None and used >= backup_location.NEAR_LIMIT * limit:
        return [{"key": "backup_space", "severity": "warning", "action": None,
                 "message": msg("health.backup_space", used=used, limit=limit)}]
    return []


class SourceRequestCount(Output):
    source: str
    day: date
    requests: int
    bytes: int
    status_2xx: int
    status_4xx: int
    status_5xx: int
    timeouts: int
    # Connection and other transport errors that were not timeouts.
    failures: int


class SourceRequestsOutput(Output):
    """Outbound requests per source and US Eastern day; days without requests have no row."""
    days: list[date] = Field(description="The last 14 Eastern days, newest first.")
    items: list[SourceRequestCount]


@router.get("/requests", response_model=SourceRequestsOutput)
@owner_only
def source_requests_view():
    from iirp.source_requests import recent

    with session() as s:
        return recent(s)


@router.get("/health", response_model=HealthOutput)
@owner_only
def health_view():
    return health()


@router.post("/health/retry", response_model=RetryOutput)
def retry(body: RetryInput):
    """Retry the failed jobs of one group (at most 200, oldest first)."""
    from iirp.jobs.queue import control

    parts = body.key.split("|", 2)
    if len(parts) != 3 or parts[0] != "failed":
        return {"retried": 0}
    kind, code = parts[1], parts[2]
    from iirp.jobs.registry import registered_kinds
    if kind not in registered_kinds():
        return {"retried": 0}
    current = now()
    with session() as s:
        jobs = [
            job.id for job in s.scalars(
                select(Job).where(Job.status == "FAILED", Job.kind == kind,
                                  Job.finished_at > current - FAILED_WINDOW,
                                  Job.updated_at > current - FAILED_WINDOW).order_by(Job.updated_at))
            if _code(job.error) == code
        ][:RETRY_LIMIT]
    for identifier in jobs:
        control(identifier, "retry")
    return {"retried": len(jobs)}
