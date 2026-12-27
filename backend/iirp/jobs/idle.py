"""The idle window and its lease: background work that waits for an otherwise idle machine.

The window is the one a past index member's first price download waits for
(``market.long_prices.idle``, ``idle_evening`` / ``idle_morning`` in refresh.toml's
``[long_prices]``). Inside it, each participant (a backfill or recompute) also needs the
idle-window lease, which one participant holds at a time (``config/idle.toml``). The lease
lives in the ``source_poll`` row ``idle_window``: its token and expiry in ``lease_token`` /
``lease_until``; the holder, the waiting participants and the lease time each used tonight in
``catchup``; each participant's last reason to wait, with when it began, in ``last_result``.

``claim`` is asked between rounds: it waits outside the window, when the disk is short or IO
pressure is high, behind a holder, and behind a participant ranked first (a higher priority,
or a share not used yet); otherwise it takes or renews the lease and returns its token.
``hold`` renews it while a round runs, ``release`` gives it up and ``fence`` refuses a write
whose lease has moved on. Optional features register their participants as
``IDLE_PARTICIPANTS`` (``IdleParticipant``) in their extension module.
"""

import logging
import shutil
import tomllib
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from functools import cache
from pathlib import Path
from typing import Callable, NamedTuple
from uuid import uuid4

from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError

from iirp.analysis.calendar import ET
from iirp.clock import local_time
from iirp.config import ROOT, settings
from iirp.jobs.registry import CORE_LANES
from iirp.market import long_prices
from iirp.messages import UserError
from iirp.models import Batch, CollectionStrategy, Job, SourceObject, SourcePoll, now
from iirp.sec.poll import SOURCE as POLL
from iirp.storage import backup_location
from iirp.storage.capacity import RESTORE_PARTS, restore_need

KEY = "idle_window"
# The whole machine's IO pressure: read when the database server's own cannot be.
PRESSURE = Path("/proc/pressure/io")
# The database server reads its own cgroup's IO pressure: the cgroup named in /proc/self/cgroup
# (its container's, or its service's), under the cgroup v2 mount. A role without the right to
# read server files gets NULL rather than an error the server would log at every check.
SERVER_CGROUP = text(
    "SELECT CASE WHEN has_function_privilege('pg_read_file(text, boolean)', 'EXECUTE')"
    " AND pg_has_role('pg_read_server_files', 'USAGE')"
    " THEN coalesce(pg_read_file('/proc/self/cgroup', true), '') END")
SERVER_FILE = text("SELECT pg_read_file(:path, true)")
CGROUP_ROOT = "/sys/fs/cgroup"
# Other running jobs that leave the coordinator's five threads too few for new work.
BUSY_WORKERS = 3
SEC_WAIT, PRESSURE_WAIT, DISK_WAIT, LEASE_WAIT = 60, 120, 3600, 60
# The backup reads the whole database and every source file; other work waits until it ends.
BACKUP_KINDS = ("maintenance_backup",)
RUNNING = ("RUNNING", "PAUSE_REQUESTED", "CANCEL_REQUESTED")
# Reasons that hold every participant back alike: one held back by them does not count as waiting.
QUIET = ("disabled", "outside_window", "disk_low", "io_pressure")
# Why the last IO pressure read fell back to the whole machine's (None: it did not).
_fallback: str | None = None


class LeaseLost(Exception):
    """The idle-window lease has moved on; the write was not made."""


class Claim(NamedTuple):
    token: str | None
    reason: str | None = None
    wait: float = 0


@dataclass(frozen=True)
class IdleParticipant:
    """``priority``: lower first. ``share``: first claim on this part of tonight's lease time.
    ``active(s, at)``: the participant holds the window without the lease (it runs at its own
    time); while true, every other participant gives way."""
    key: str
    priority: int
    share: float | None = None
    active: Callable | None = None

    def __post_init__(self):
        if not self.key or (self.share is not None and not 0 < self.share <= 1):
            raise UserError("extensions.registration_conflict", registration="idle", key=self.key)


@cache
def config() -> dict:
    with (ROOT / "config/idle.toml").open("rb") as source:
        return tomllib.load(source)


def in_window(at: datetime) -> bool:
    """Trading days from the evening to the next morning; weekends and holidays all day."""
    return long_prices.idle(at)


def until_window(at: datetime) -> float:
    """Seconds until the window next opens (0 inside it)."""
    if in_window(at):
        return 0
    local = at.astimezone(ET)
    evening = time.fromisoformat(long_prices.config()["idle_evening"])
    opens = local_time(local.date(), evening, ET)
    return max(60.0, (opens.astimezone(timezone.utc) - at.astimezone(timezone.utc)).total_seconds())


def full_avg10(content: str) -> float:
    """The "full avg10" figure of a pressure file: the share of time (percent, last 10 s) in
    which every task of the group stalled on IO."""
    for line in content.splitlines():
        if line.startswith("full "):
            return float(dict(part.split("=") for part in line.split()[1:])["avg10"])
    raise ValueError("no full line")


def machine_pressure(path: Path | None = None) -> float | None:
    """``full_avg10`` of the whole machine (every task on every disk, ``PRESSURE``), or of
    ``path``; None when unreadable."""
    path = path or PRESSURE
    try:
        return full_avg10(path.read_text())
    except (OSError, KeyError, ValueError):
        logging.debug("io pressure unavailable path=%s", path)
    return None


def server_pressure(s) -> tuple[float | None, str | None]:
    """``full_avg10`` of the database server's own tasks, as the server reads it, else None
    with why: ``unreadable`` (no right to read server files), ``no_cgroup`` (no cgroup v2
    entry, no pressure file) or ``bad_format``. Read in a savepoint, so a refusal leaves the
    caller's transaction usable."""
    try:
        with s.begin_nested():
            cgroup = s.scalar(SERVER_CGROUP)
            path = next((line[3:].strip().rstrip("/") for line in (cgroup or "").splitlines()
                         if line.startswith("0::")), None)
            content = None if path is None else s.scalar(
                SERVER_FILE, {"path": f"{CGROUP_ROOT}{path}/io.pressure"})
    except DBAPIError as error:
        if error.connection_invalidated:
            raise
        return None, "unreadable"
    if cgroup is None:
        return None, "unreadable"
    if content is None:
        return None, "no_cgroup"
    try:
        return full_avg10(content), None
    except (KeyError, ValueError):
        return None, "bad_format"


def io_pressure(s) -> float | None:
    """``full_avg10`` of the database server's tasks (its container or service cgroup): how
    much the database's own disk work stalls, not that of other disks on the machine. When
    the server cannot read it, the whole machine's, with one warning per change of cause."""
    global _fallback
    pressure, cause = server_pressure(s)
    if cause != _fallback:
        if cause:
            logging.warning("io pressure from the whole machine reason=%s", cause)
        else:
            logging.info("io pressure from the database server again")
        _fallback = cause
    return machine_pressure() if cause else pressure


def restore_required(s, parts=RESTORE_PARTS) -> int:
    """Free bytes the weekly backup's restore check needs now on a disk taking ``parts`` of
    it, by its own estimate: a restored copy of the database twice its current size, every
    source file, and the reserve kept free (``restore_need``, which the system health
    forecast also reads)."""
    database = s.scalar(select(func.pg_database_size(func.current_database())))
    count, payload = s.execute(select(func.count(), func.coalesce(
        func.sum(SourceObject.byte_size), 0)).select_from(SourceObject)).one()
    return restore_need(database, int(payload), count, settings().min_free_bytes, parts)


def required_free(s) -> int:
    """Free bytes the database's disk (where source files are kept) needs now: what the
    restore check needs there (its restored files, and its scratch databases unless a restore
    server keeps them on another disk); never less than ``min_free_gb``."""
    shared = backup_location.restore_disk_shared()
    return at_least(restore_required(s, RESTORE_PARTS if shared else ("files",)))


def at_least(restore: int) -> int:
    """``restore`` bytes, or ``min_free_gb`` when that is more (the system health check reads
    both from the storage inventory)."""
    return max(restore, int(float(config()["min_free_gb"]) * 1024**3))


def disk_low(s) -> bool:
    """Less free space on the database's disk, or on the restore server's, than the restore
    check would need there: writing more would make the weekly backup fail its check."""
    if shutil.disk_usage(settings().runtime_dir).free < required_free(s):
        return True
    return (not backup_location.restore_disk_shared()
            and shutil.disk_usage(backup_location.restore_server_dir()).free
            < restore_required(s, ("databases",)))


def pressured(s) -> tuple[str, float] | None:
    """Short disk or high IO pressure, with how long to wait."""
    if disk_low(s):
        return "disk_low", DISK_WAIT
    return under_pressure(s)


def under_pressure(s) -> tuple[str, float] | None:
    """("io_pressure", seconds) while the database server's tasks stall on IO more than
    ``io_pressure_full_avg10`` %."""
    pressure = io_pressure(s)
    if pressure is not None and pressure > float(config()["io_pressure_full_avg10"]):
        return "io_pressure", PRESSURE_WAIT
    return None


def sec_kinds(exclude=()) -> set[str]:
    from iirp.extensions import job_specs

    extra = {kind for kind, spec in job_specs().items() if spec.provider == "sec"}
    return (set(CORE_LANES["sec"][1]) | extra) - set(exclude)


def busy(s, job_id: str | None, exclude=()) -> str | None:
    """Why other work comes first now: SEC work (but the kinds in ``exclude``), a manual
    request, a running backup or a full worker."""
    current = now()
    waiting = Job.status.in_(("QUEUED", "RETRY_WAIT")) & (Job.available_at <= current) & (
        Job.requested_action.is_(None))
    running = Job.status.in_(RUNNING)
    if s.scalar(select(Job.id).where(Job.kind.in_(sec_kinds(exclude)), or_(waiting, running))
                .limit(1)):
        return "sec_busy"
    if s.scalar(select(SourcePoll.source).where(SourcePoll.source == POLL,
                                               SourcePoll.lease_until > current)):
        return "sec_busy"
    manual = select(Batch.id).where(Batch.trigger == "manual", Batch.requested_action.is_(None),
                                    Batch.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT")))
    if s.scalar(manual.limit(1)):
        return "manual_busy"
    if s.scalar(select(Job.id).where(Job.kind.in_(BACKUP_KINDS), running).limit(1)):
        return "backup_busy"
    others = select(Job.id).where(running, Job.lease_until > current,
                                  Job.id.is_distinct_from(job_id))
    others = s.scalar(others.offset(BUSY_WORKERS - 1).limit(1))
    return "worker_busy" if others else None


def _backup_active(s, at: datetime) -> bool:
    """The weekly backup is due within ``prepare_seconds`` (or was due less than that ago and
    the scheduler has yet to queue it), waits or runs. A due time older than that with no job
    (a schedule that stopped advancing) does not hold the window."""
    prepare = timedelta(seconds=config()["participants"]["backup"]["prepare_seconds"])
    policy = s.get(CollectionStrategy, "backup")
    due = policy.next_run_at if policy and policy.enabled else None
    if due and at - prepare <= due <= at + prepare:
        return True
    return s.scalar(select(Job.id).where(
        Job.kind.in_(BACKUP_KINDS),
        Job.status.in_(("QUEUED", "RETRY_WAIT", *RUNNING))).limit(1)) is not None


def participants() -> dict[str, IdleParticipant]:
    from iirp.extensions import provided

    public = config()["participants"]
    found = {}
    for spec in (IdleParticipant("backup", public["backup"]["priority"], active=_backup_active),
                 IdleParticipant("long_prices", public["long_prices"]["priority"],
                                 public["long_prices"].get("share")),
                 IdleParticipant("sec_xbrl_facts", public["sec_xbrl_facts"]["priority"],
                                 public["sec_xbrl_facts"].get("share")),
                 IdleParticipant("season_prior", public["season_prior"]["priority"]),
                 IdleParticipant("issuer_sic", public["issuer_sic"]["priority"]),
                 *provided("IDLE_PARTICIPANTS")):
        if spec.key in found:
            raise UserError("extensions.registration_conflict", registration="idle", key=spec.key)
        found[spec.key] = spec
    return found


def _stamp(value) -> datetime:
    return datetime.fromisoformat(value)


def _night(at: datetime) -> str:
    """Tonight's window, named by the US Eastern date it closes on (it closes at idle_morning)."""
    morning = time.fromisoformat(long_prices.config()["idle_morning"])
    local = at.astimezone(ET)
    return str(local.date() + timedelta(days=local.time() >= morning))


def _usage(state: dict, at: datetime) -> dict:
    """Tonight's lease seconds by participant, the holder's time not yet counted included."""
    used = dict(state.get("used") or {})
    holder, counted = state.get("holder"), state.get("counted")
    if holder and counted and at > _stamp(counted):
        used[holder] = used.get(holder, 0) + (at - _stamp(counted)).total_seconds()
    return used


class _Lease:
    """The locked lease row, read into plain values and written back once."""

    def __init__(self, row: SourcePoll, at: datetime):
        self.row, self.at, self.specs = row, at, participants()
        state = dict(row.catchup or {})
        if state.get("night") != _night(at):
            state = {"night": _night(at), "used": {}, "waiting": {}}
        self.state = state
        self.reasons = dict((row.last_result or {}).get("reasons") or {})
        self.changed = False
        if state.get("holder") and not (row.lease_until and row.lease_until > at):
            self._drop(min(at, row.lease_until or at))

    @property
    def holder(self) -> str | None:
        return self.state.get("holder")

    def _count(self, until: datetime):
        holder, since = self.holder, self.state.get("counted")
        if holder and since and until > _stamp(since):
            used = dict(self.state.get("used") or {})
            used[holder] = round(used.get(holder, 0) + (until - _stamp(since)).total_seconds(), 1)
            self.state["used"] = used
        self.state["counted"] = until.isoformat()
        self.changed = True

    def _drop(self, until: datetime):
        self._count(until)
        for name in ("holder", "since", "counted"):
            self.state.pop(name, None)
        self.row.lease_token = self.row.lease_until = None

    def wants(self, key: str):
        waiting = dict(self.state.get("waiting") or {})
        last = waiting.get(key)
        fresh = config()["lease"]["waiting_seconds"] / 3
        if last is None or (self.at - _stamp(last)).total_seconds() > fresh:
            waiting[key] = self.at.isoformat()
            self.state["waiting"], self.changed = waiting, True

    def done(self, key: str):
        waiting = dict(self.state.get("waiting") or {})
        if waiting.pop(key, None) is not None:
            self.state["waiting"], self.changed = waiting, True

    def over(self, key: str) -> bool:
        share = self.specs[key].share
        used = _usage(self.state, self.at)
        total = sum(used.values())
        return share is not None and total > 0 and used.get(key, 0) > share * total

    def ranked(self, s) -> list[str]:
        """Who comes first: the holder, the participants waiting and the active ones."""
        limit = config()["lease"]["waiting_seconds"]
        found = {key for key, at in (self.state.get("waiting") or {}).items()
                 if key in self.specs and (self.at - _stamp(at)).total_seconds() < limit}
        found |= {self.holder} & set(self.specs)
        found |= {key for key, spec in self.specs.items() if spec.active and spec.active(s, self.at)}
        return sorted(found, key=lambda key: (self.over(key), self.specs[key].priority, key))

    def renew(self):
        seconds = config()["lease"]["seconds"]
        if (self.row.lease_until - self.at).total_seconds() < seconds / 2:
            self._count(self.at)
            self.row.lease_until = self.at + timedelta(seconds=seconds)

    def take(self, key: str):
        self.state |= {"holder": key, "since": self.at.isoformat(), "counted": self.at.isoformat()}
        self.row.lease_token = str(uuid4())
        self.row.lease_until = self.at + timedelta(seconds=config()["lease"]["seconds"])
        self.changed = True

    def note(self, key: str, reason: str | None):
        if (self.reasons.get(key) or {}).get("reason", "") != reason:
            self.reasons[key] = {"reason": reason, "at": self.at.isoformat()}
            self.changed = True

    def save(self):
        if self.changed:
            self.row.catchup = self.state
            self.row.last_result = {"reasons": self.reasons}
            self.row.updated_at = self.at


def _locked(s, at: datetime) -> _Lease | None:
    """The lease row, locked; None while another transaction holds it (the caller asks again)."""
    if s.get(SourcePoll, KEY) is None:
        s.execute(insert(SourcePoll).values(source=KEY, next_poll_at=at, updated_at=at)
                  .on_conflict_do_nothing())
    row = s.scalar(select(SourcePoll).where(SourcePoll.source == KEY)
                   .with_for_update(skip_locked=True, key_share=True)
                   .execution_options(populate_existing=True))
    return _Lease(row, at) if row is not None else None


def _held(s, key: str, at: datetime) -> str | None:
    row = s.get(SourcePoll, KEY, populate_existing=True)
    valid = row and row.lease_token and row.lease_until and row.lease_until > at
    return row.lease_token if valid and (row.catchup or {}).get("holder") == key else None


def rules(s, at: datetime, busy: str | None = None) -> tuple[str, float] | None:
    """The common rules, with how long to wait: outside the window, the participant's own
    ``busy`` reason, short disk or high IO pressure."""
    if not in_window(at):
        return "outside_window", until_window(at)
    if busy:
        return busy, SEC_WAIT
    return pressured(s)


def claim(s, key: str, *, blocked: tuple[str, float] | None = None,
          at: datetime | None = None) -> Claim:
    """Between rounds: the lease's token when ``key`` may run its next round, else why not and
    how long to wait. ``blocked`` is what the participant's rules (``rules`` and its own) gave;
    while it is only busy (not outside the window, short of disk or under IO pressure) it still
    counts as waiting, so the holder gives way to it."""
    at = at or now()
    lease = _locked(s, at)
    if lease is None:
        token = None if blocked else _held(s, key, at)
        return Claim(token) if token else Claim(None, *(blocked or ("lease_held", LEASE_WAIT)))
    result = _claim(s, lease, key, blocked)
    lease.note(key, result.reason)
    lease.save()
    if result.reason:
        logging.info("idle lease wait key=%s reason=%s holder=%s", key, result.reason, lease.holder)
    return result


def _claim(s, lease: _Lease, key: str, blocked) -> Claim:
    at = lease.at
    if blocked:
        if lease.holder == key:
            lease._drop(at)
        if blocked[0] in QUIET:
            lease.done(key)
        else:
            lease.wants(key)
        return Claim(None, *blocked)
    lease.wants(key)
    first = lease.ranked(s)[0]
    # Behind a higher priority, or (the same or a lower one) behind another's unused share.
    ahead = lease.specs[first].priority < lease.specs[key].priority
    behind = Claim(None, "lease_queued" if ahead else "lease_share", LEASE_WAIT)
    if lease.holder == key:
        held = (at - _stamp(lease.state["since"])).total_seconds()
        if first != key and (ahead or held >= config()["lease"]["turn_seconds"]):
            lease._drop(at)
            return behind
        lease.renew()
        return Claim(lease.row.lease_token)
    if lease.holder is not None:
        return Claim(None, "lease_held", LEASE_WAIT)
    if first != key:
        return behind
    lease.take(key)
    return Claim(lease.row.lease_token)


def hold(s, key: str, at: datetime | None = None) -> str | None:
    """While ``key``'s round runs: renew its lease (never take it); its token, or None when it
    no longer holds the lease. Locks the row only when the lease is due for renewal."""
    at = at or now()
    token = _held(s, key, at)
    if token is None:
        return None
    remaining = (s.get(SourcePoll, KEY).lease_until - at).total_seconds()
    if remaining >= config()["lease"]["seconds"] / 2:
        return token
    lease = _locked(s, at)
    if lease is None:
        return token
    if lease.holder != key:
        return None
    lease.renew()
    lease.save()
    return lease.row.lease_token


def release(s, key: str, reason: str | None = None, at: datetime | None = None) -> None:
    """``key`` has nothing to do now (or stops): give up the lease and stop waiting."""
    at = at or now()
    row = s.get(SourcePoll, KEY)
    state = (row.catchup or {}) if row else {}
    if (row is None or (state.get("holder") != key and key not in (state.get("waiting") or {})
                        and reason == reason_of(row, key))):
        return
    lease = _locked(s, at)
    if lease is None:
        return
    if lease.holder == key:
        lease._drop(at)
    lease.done(key)
    lease.note(key, reason)
    lease.save()


def fence(s, token: str | None) -> None:
    """Refuse a write whose lease has moved on or ends within ``fence_margin_seconds``."""
    row = s.get(SourcePoll, KEY, populate_existing=True)
    margin = timedelta(seconds=config()["lease"]["fence_margin_seconds"])
    if not (token and row and row.lease_token == token and row.lease_until
            and row.lease_until > now() + margin):
        raise LeaseLost


def reason_of(row: SourcePoll | None, key: str) -> str | None:
    found = (((row.last_result or {}) if row else {}).get("reasons") or {}).get(key) or {}
    return found.get("reason")


def reason(s, key: str) -> str | None:
    """``key``'s last reason to wait, as its last claim recorded it."""
    return reason_of(s.get(SourcePoll, KEY), key)


def status(s) -> dict:
    """The holder and its lease, tonight's lease time by participant, who waits in which order
    and each participant's last reason to wait. A local read of one row."""
    at = now()
    row = s.get(SourcePoll, KEY)
    specs = participants()
    state = (row.catchup or {}) if row else {}
    tonight = state.get("night") == _night(at)
    reasons = ((row.last_result or {}) if row else {}).get("reasons") or {}
    valid = bool(row and row.lease_until and row.lease_until > at)
    limit = config()["lease"]["waiting_seconds"]
    waiting = {key for key, stamp in (state.get("waiting") or {}).items() if tonight
               and key in specs and (at - _stamp(stamp)).total_seconds() < limit}
    used = _usage(state if valid else {**state, "holder": None}, at) if tonight else {}
    return {
        "in_window": in_window(at),
        "holder": state.get("holder") if valid else None,
        "since": state.get("since") if valid else None,
        "lease_until": row.lease_until if valid else None,
        "participants": [
            {"key": key, "priority": spec.priority, "share": spec.share,
             "used_seconds": round(used.get(key, 0.0), 1), "waiting": key in waiting,
             "reason": (reasons.get(key) or {}).get("reason"),
             "reason_at": (reasons.get(key) or {}).get("at")}
            for key, spec in sorted(specs.items(), key=lambda item: (item[1].priority, item[0]))],
    }
