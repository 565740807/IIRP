"""Fail-closed, continuously verified ownership of the coordinator session."""
import collections
import faulthandler
import logging
import tempfile
import threading
import time
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from sqlalchemy import create_engine, exists, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from iirp import incidents
from iirp.db import engine, labeled, session
from iirp.jobs.memory import cgroup_memory, process_memory
from iirp.jobs.queue import LEASED, heartbeat
from iirp.models import Job, now

LOCK_KEY = 482918001
# Without a schema change, loop progress is a second worker_heartbeat row.
PROGRESS_SUFFIX = ":loop"
# A failing check repeats every 0.25 s; its warning repeats at most this often.
RETRY_LOG_SECONDS = 30.0
# A check this late, half the loss limit, records evidence while it is still
# stalled: every thread's stack, the monitor backend's activity and host
# and memory pressure, the cgroup's and the process's memory. So does a
# coordinator round that health already reports as stalled.
STALL_EVIDENCE_SECONDS = 10.0
ROUND_EVIDENCE = timedelta(seconds=60)
# Each kind of stall records at most this many times per hour; a stall once.
EVIDENCE_PER_HOUR = 4
STACK_CHARS = 64 * 1024
PRESSURE = {"io": Path("/proc/pressure/io"), "cpu": Path("/proc/pressure/cpu"),
            "memory": Path("/proc/pressure/memory")}
ACTIVITY = text("""
    SELECT state, wait_event_type, wait_event, pg_blocking_pids(pid),
           round(extract(epoch FROM clock_timestamp() - state_change)::numeric, 1),
           left(regexp_replace(query, '\\s+', ' ', 'g'), 120)
    FROM pg_stat_activity WHERE pid = :pid
""")


def progress_id(worker_id):
    return worker_id + PROGRESS_SUFFIX


class OwnershipLost(RuntimeError):
    pass


class OwnershipUnverified(RuntimeError):
    """The last check is older than the deadline, but the lock is not known to be lost."""


@lru_cache
def _diagnostic_engine():
    # Unpooled and bounded: a stall may come with a full pool or a slow server.
    return create_engine(engine().url, poolclass=NullPool, connect_args={
        "connect_timeout": 3, "application_name": "iirp:worker:stall-evidence",
        "options": "-c statement_timeout=2000 -c lock_timeout=500"})


def backend_activity(pid):
    """``state=active wait=IO:DataFileRead blocked_by=[] for=12.3s query=SELECT …``."""
    try:
        with _diagnostic_engine().connect() as connection:
            row = connection.execute(ACTIVITY, {"pid": pid}).first()
    except Exception as exc:  # Evidence never replaces the stall it describes.
        return f"unavailable:{type(exc).__name__}"
    if row is None:
        return "gone"
    state, wait_type, wait, blockers, held, query = row
    return (f"state={state} wait={wait_type}:{wait} blocked_by={blockers} for={held}s"
            f" query={query}")


def host_pressure():
    """The ``some`` line of each PSI file, e.g. ``io=avg10=31.50 avg60=… total=…``."""
    lines = []
    for name, path in PRESSURE.items():
        try:
            line = path.read_text().splitlines()[0].removeprefix("some ")
        except (OSError, IndexError):
            line = "unavailable"
        lines.append(f"{name}={line}")
    return " ".join(lines)


def thread_stacks():
    """Every thread's stack from faulthandler, which needs no lock of the stalled threads."""
    names = {thread.ident: thread.name for thread in threading.enumerate()}
    with tempfile.TemporaryFile("w+") as dump:
        faulthandler.dump_traceback(file=dump, all_threads=True)
        dump.seek(0)
        stacks = dump.read(STACK_CHARS)
    named = " ".join(f"{ident:#018x}={name}" for ident, name in names.items())
    return f"threads: {named}\n{stacks}"


class WorkerOwnership:
    def __init__(self, *, interval=0.25, max_silence=2.0, max_unverified=20.0, worker_id=None,
                 stall_evidence=STALL_EVIDENCE_SECONDS, round_evidence=ROUND_EVIDENCE):
        self.worker_id = worker_id
        self.heartbeat_at = 0.0
        self.interval = interval
        self.max_silence = max_silence
        # Shorter than the 30-second job lease: a worker that cannot complete a
        # check for this long, including on a connection that never answers,
        # stops its work and exits before a successor may start source work.
        self.max_unverified = max_unverified
        self.lost = threading.Event()
        self.closed = threading.Event()
        self.expiring = threading.Lock()
        self.verified_at = 0.0
        self.publish_seconds = 0.0
        # The step the monitor is in, and the one that last failed since a check completed.
        self.stage = "check"
        self.last_failure = None
        # The current run of failed attempts (step, error type), when its line was logged.
        self.failing = None
        self.failures = 0
        self.failure_logged_at = 0.0
        # Wall-clock end of the last completed coordinator round. Acquiring
        # ownership counts as the first, so startup must finish within the limit.
        self.progress_at = now()
        self.stall_evidence = stall_evidence
        self.round_evidence = round_evidence
        # The stall each kind last recorded, by the time it started, and when it recorded.
        self.evidence_for = {}
        self.evidence_at = collections.defaultdict(collections.deque)
        # A check that completed past the evidence limit before the watcher saw it.
        self.missed_stall = None

    def __enter__(self):
        with labeled("iirp:worker:ownership"):
            self.connection = engine().connect()
        try:
            if not self.connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_KEY}):
                raise RuntimeError("This database already has an IIRP worker.")
            self.pid = self.connection.scalar(text("SELECT pg_backend_pid()"))
            self.connection.commit()
            self.verified_at = time.monotonic()
            self._heartbeat()
            self.connection.commit()
            self.thread = threading.Thread(target=self._monitor, name="worker-ownership", daemon=True)
            self.thread.start()
            self.watcher = threading.Thread(target=self._watch, name="worker-stall-watch",
                                            daemon=True)
            self.watcher.start()
            return self
        except BaseException:
            # A failed initial heartbeat must not leave a session lock pooled.
            self.connection.invalidate()
            self.connection.close()
            raise

    def _heartbeat(self):
        # Use the singleton's reserved connection: provider sessions can fill
        # the shared pool, and planning transactions can outlast health checks.
        # Only verified ownership may publish liveness, including during startup.
        self.require(fresh=False)
        if self.worker_id and self.verified() and time.monotonic() - self.heartbeat_at >= 0.5:
            # Liveness rows need no flush: a commit waiting on WAL fsync behind
            # backup or checkpoint I/O must not delay the next ownership check.
            self.connection.execute(text("SET LOCAL synchronous_commit = off"))
            heartbeat(self.worker_id, connection=self.connection)
            # Liveness alone hides a stuck or failing main loop; publish its progress too.
            heartbeat(progress_id(self.worker_id), connection=self.connection,
                      seen=self.progress_at)
            self.heartbeat_at = time.monotonic()

    def advance(self):
        """The main loop completed a round; the monitor publishes it with the next heartbeat."""
        self.progress_at = now()

    def _owns_lock(self):
        # Read-only, so its commit never waits for a WAL flush.
        held = self.connection.scalar(text("""
            SELECT pg_backend_pid() = :pid AND EXISTS (
                SELECT 1 FROM pg_locks WHERE locktype = 'advisory'
                AND pid = pg_backend_pid() AND classid = 0
                AND objid = :key AND objsubid = 1 AND granted)
        """), {"pid": self.pid, "key": LOCK_KEY})
        self.connection.commit()
        return held

    def _monitor(self):
        try:
            while not self.closed.wait(self.interval):
                started = time.monotonic()
                try:
                    self.stage = "check"
                    # Never reacquire: a replacement connection is not our session.
                    if self.connection.invalidated or not self._owns_lock():
                        raise OwnershipLost("Worker singleton session no longer owns its lock")
                    # A check that returns after the limit has already stopped the work.
                    self.require(fresh=False)
                    self._mark_verified(started)
                    self.stage = "heartbeat"
                    published = time.monotonic()
                    self._heartbeat()
                    self.connection.commit()
                    self.publish_seconds = time.monotonic() - published
                    self._recovered()
                except DBAPIError as exc:
                    # A session lock lives as long as its backend. A disconnect
                    # ends both; a cancelled or timed-out statement ends neither.
                    if exc.connection_invalidated or self.connection.invalidated:
                        raise
                    self.connection.rollback()
                    self._retrying(type(exc.orig).__name__, time.monotonic() - started)
                    self.require(fresh=False)
        except Exception:
            with self.expiring:
                self._lose()
            logging.exception("worker ownership lost; stopping claims and supervised operations")

    def _retrying(self, error, seconds):
        """Log a failed attempt when the failing step or error changes, then every 30 s."""
        self.last_failure = self.stage
        self.failures += 1
        failing = (self.stage, error)
        repeated = time.monotonic() - self.failure_logged_at < RETRY_LOG_SECONDS
        if failing != self.failing or not repeated:
            logging.warning(
                "worker ownership check failed; retrying stage=%s type=%s seconds=%.1f"
                " failures=%d",
                self.stage, error, seconds, self.failures,
            )
            self.failing, self.failure_logged_at = failing, time.monotonic()

    def _recovered(self):
        if self.failing:
            logging.warning("worker ownership check recovered failures=%d", self.failures)
            self.failing, self.failures = None, 0

    def _mark_verified(self, started):
        checked = time.monotonic()
        overdue = checked - self.verified_at
        if overdue > self.stall_evidence and self.evidence_for.get("check") != self.verified_at:
            self.missed_stall = (self.verified_at, overdue)
        self.verified_at = checked
        if overdue > self.max_silence:
            # Tells a slow check or heartbeat write apart from a starved monitor thread.
            logging.warning(
                "worker ownership check overdue seconds=%.1f query=%.1f heartbeat=%.1f"
                " last_failure=%s",
                overdue, checked - started, self.publish_seconds, self.last_failure,
            )
        self.last_failure = None

    def _watch(self):
        """Record evidence once per stall, from a thread that waits on nothing else."""
        rested = time.monotonic()
        while not self.closed.wait(1.0):
            # A watcher that wakes late was starved itself, as by a held interpreter lock.
            woke = time.monotonic()
            late = woke - rested - 1.0
            since = self.verified_at
            if woke - since > self.stall_evidence:
                self._record("check", since, woke - since, late, ended=False)
            elif self.missed_stall:
                (since, seconds), self.missed_stall = self.missed_stall, None
                self._record("check", since, seconds, late, ended=True)
            progress = self.progress_at
            if now() - progress > self.round_evidence:
                self._record("round", progress, (now() - progress).total_seconds(), late,
                             ended=False)
            rested = time.monotonic()

    def _record(self, kind, since, seconds, late, *, ended):
        if self.evidence_for.get(kind) == since:
            return
        self.evidence_for[kind] = since
        recent = self.evidence_at[kind]
        while recent and time.monotonic() - recent[0] > 3600:
            recent.popleft()
        if len(recent) >= EVIDENCE_PER_HOUR:
            return
        recent.append(time.monotonic())
        logging.warning(
            "worker %s stalled seconds=%.1f ended=%s stage=%s watch_late=%.1f"
            " monitor_backend=%s pressure=%s cgroup_memory=%s process_memory=%s\n%s",
            kind, seconds, ended, self.stage, late, backend_activity(self.pid), host_pressure(),
            cgroup_memory(), process_memory(), thread_stacks(),
        )

    def _expired(self):
        """Any thread treats a check that has not completed for max_unverified as a loss.

        The monitor cannot notice this itself while its query never returns.
        """
        if not self.lost.is_set() and time.monotonic() - self.verified_at > self.max_unverified:
            with self.expiring:
                if not self.lost.is_set():
                    logging.error(
                        "worker ownership unverified seconds=%.1f; stopping as lost"
                        " stage=%s last_failure=%s",
                        time.monotonic() - self.verified_at, self.stage, self.last_failure,
                    )
                    self._lose()
        return self.lost.is_set()

    def _lose(self):
        """Mark ownership lost once, counted for the system health check; hold ``expiring``."""
        if not self.lost.is_set():
            incidents.record("ownership_losses")
            self.lost.set()

    def verified(self):
        return not self._expired() and time.monotonic() - self.verified_at <= self.max_silence

    def stopping(self):
        # A confirmed loss, or a check that has not completed within the limit,
        # stops supervised work. While a check is merely late the backend still
        # holds the session lock, so no successor can start.
        return self._expired()

    def require(self, *, fresh=True):
        """Raise once ownership is lost, or, when fresh, while its check is overdue."""
        if self._expired():
            raise OwnershipLost("Worker singleton ownership lost")
        if fresh and not self.verified():
            raise OwnershipUnverified("Worker singleton ownership check is overdue")

    def __exit__(self, *_):
        self.closed.set()
        self.thread.join(timeout=6)
        self.watcher.join(timeout=6)
        # The monitor uses a bounded database statement timeout. Do not return a
        # still-owned lock to the pool: pooled session locks survive close().
        if self.thread.is_alive():
            self.connection.invalidate()
        else:
            try:
                if not self.connection.invalidated:
                    self.connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})
                    self.connection.commit()
            except Exception:
                self.connection.invalidate()
        self.connection.close()


def previous_leases_drained():
    """A successor must not add provider capacity during predecessor shutdown.

    The lock frees only when the old backend ends, which closes the old
    monitor's connection; its children stop at that monitor's next check, or,
    when that connection hangs, once the check is 20 seconds old. Their durable
    30-second job leases outlive either interval, and ordinary queue recovery
    expires those leases before this gate permits new source work.

    The states a leased job can be in let the check read the few unfinished jobs through an
    index. On a disk just started, reading the whole job table outlasts the statement timeout,
    and until one check returns the worker claims nothing.
    """
    with session() as s:
        return not s.scalar(select(exists().where(
            Job.status.in_(LEASED), Job.lease_token.is_not(None), Job.lease_until > now())))
