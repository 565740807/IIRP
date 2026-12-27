"""Each job's memory when it ends: which kinds leave the worker's memory higher, and which push
its cgroup's highest memory (``memory.peak``) up.

A record holds the job's kind, id, outcome and seconds, and the cgroup's and the worker
process's memory at its start and end (``start``, ``end``: the fields ``memory.cgroup_bytes``
and ``memory.process_bytes`` could read, in bytes). The worker runs up to five jobs at once and
market jobs in child processes, so the cgroup's change during a job is shared with whatever
else ran meanwhile; ``running`` counts the jobs in progress when it ended, this one included.

Records are JSON lines in ``runtime/logs/job-memory.jsonl``, on the runtime volume a redeploy
keeps, rotated at ``RECORD_BYTES`` with ``RECORD_BACKUPS`` older files (at most 30 MiB, about
three weeks at 3,100 jobs a day). A job reads a few small cgroup and /proc files at its start and
end and writes one line; it makes no database round trip. ``python -m iirp.jobs.job_memory``
sums the records by kind (see ``main``).

A job after which the worker process is at least ``TRIM_GROWTH`` larger than at its start
returns the heap freed meanwhile to the system (``memory.release_heap``), and its record keeps
the memory after that (``trimmed``). The C library keeps freed memory for the process's later
use: a long computation that ended early, before releasing its own, left the worker a few
hundred MiB larger until it restarted, under the same cgroup limit as the work that came after.
"""
import argparse
import contextlib
import contextvars
import json
import logging
import threading
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

from iirp.jobs.memory import MIB, cgroup_bytes, process_bytes, release_heap

FILE = "job-memory.jsonl"
RECORD_BYTES, RECORD_BACKUPS = 6 * MIB, 4
# Growth of the worker process during a job that returns the freed heap to the system.
TRIM_GROWTH = 32 * MIB
RECORDS = logging.getLogger("iirp.jobs.job_memory.records")
RECORDS.propagate = False
RECORDS.setLevel(logging.INFO)

# The job this thread runs, and the status its last fenced write left.
RUN = contextvars.ContextVar("iirp_job_memory_run", default=None)
_running = 0
_running_lock = threading.Lock()


def configure(logdir: Path):
    """Write records to ``logdir``; until then (tests, other processes) they are dropped."""
    for handler in list(RECORDS.handlers):
        RECORDS.removeHandler(handler)
        handler.close()
    handler = RotatingFileHandler(logdir / FILE, maxBytes=RECORD_BYTES,
                                  backupCount=RECORD_BACKUPS)
    handler.setFormatter(logging.Formatter("%(message)s"))
    RECORDS.addHandler(handler)


def note_outcome(job_id, outcome):
    """Called by the fenced write: the job's status it left, or ``LEASE_LOST``."""
    run = RUN.get()
    if run is not None and run["id"] == job_id:
        run["outcome"] = outcome


def snapshot() -> dict[str, int]:
    return {**cgroup_bytes(), **process_bytes()}


def record(job, outcome, start, end, seconds, running, trimmed=None):
    entry = {"at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "kind": job.kind,
             "id": str(job.id), "outcome": outcome, "seconds": round(seconds, 2),
             "running": running, "start": start, "end": end}
    if "peak" in start and "peak" in end:
        entry["peak_rose"] = end["peak"] > start["peak"]
    if trimmed is not None:
        entry["trimmed"] = trimmed
    return entry


def trim(start, end):
    """The memory after returning the freed heap when the process grew by ``TRIM_GROWTH``
    during the job, else None."""
    if "rss" in start and "rss" in end and end["rss"] - start["rss"] >= TRIM_GROWTH:
        if release_heap():
            return snapshot()
    return None


def _short_line(entry):
    end, change = entry["end"], ""
    if "current" in entry["start"] and "current" in end:
        change = f"({(end['current'] - entry['start']['current']) // MIB:+d}M)"
    fields = " ".join(f"{name}={end[name] // MIB}M" for name in ("current", "peak", "rss")
                      if name in end)
    trimmed = entry.get("trimmed", {})
    released = f" trimmed_rss={trimmed['rss'] // MIB}M" if "rss" in trimmed else ""
    return (f"job memory kind={entry['kind']} outcome={entry['outcome']} "
            f"seconds={entry['seconds']:.1f} running={entry['running']} {fields} "
            f"change={change or '-'} peak_rose={entry.get('peak_rose', '-')}{released}")


@contextlib.contextmanager
def measured(job):
    """Record the job's memory however it ends: returned, raised or lost its lease."""
    global _running
    run = {"id": job.id, "outcome": None}
    token = RUN.set(run)
    with _running_lock:
        _running += 1
    start, started = snapshot(), time.monotonic()
    try:
        yield
    except BaseException as exc:
        run["outcome"] = run["outcome"] or f"raised:{type(exc).__name__}"
        raise
    finally:
        RUN.reset(token)
        with _running_lock:
            running = _running
            _running -= 1
        try:
            end = snapshot()
            # Returned without a final status: stopping, or its lease left to expire.
            entry = record(job, run["outcome"] or "UNFINISHED", start, end,
                           time.monotonic() - started, running, trim(start, end))
            RECORDS.info(json.dumps(entry, separators=(",", ":")))
            logging.getLogger(__name__).info(_short_line(entry))
        except Exception as exc:
            logging.warning("job memory record failed id=%s type=%s", job.id,
                            type(exc).__name__)


def read_records(logdir: Path, since: datetime):
    """Records at or after ``since``, oldest file first; damaged lines are skipped."""
    paths = [logdir / f"{FILE}.{n}" for n in range(RECORD_BACKUPS, 0, -1)] + [logdir / FILE]
    stamp = since.strftime("%Y-%m-%dT%H:%M:%SZ")
    for path in paths:
        if not path.exists():
            continue
        with path.open(errors="replace") as lines:
            for line in lines:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and entry.get("at", "") >= stamp:
                    yield entry


def summarize(entries):
    """Per kind: jobs, mean and largest change of the cgroup's memory in MiB, and how many
    pushed its peak up, the kinds raising the peak most often first."""
    kinds = defaultdict(lambda: {"jobs": 0, "changes": [], "peak_rose": 0})
    for entry in entries:
        row = kinds[entry.get("kind", "?")]
        row["jobs"] += 1
        start, end = entry.get("start", {}), entry.get("end", {})
        if "current" in start and "current" in end:
            row["changes"].append((end["current"] - start["current"]) / MIB)
        row["peak_rose"] += bool(entry.get("peak_rose"))
    rows = []
    for kind, row in kinds.items():
        changes = row["changes"]
        rows.append({"kind": kind, "jobs": row["jobs"], "peak_rose": row["peak_rose"],
                     "mean_change_mib": round(sum(changes) / len(changes), 1) if changes else None,
                     "max_change_mib": round(max(changes), 1) if changes else None})
    return sorted(rows, key=lambda row: (-row["peak_rose"], -(row["mean_change_mib"] or 0)))


def main(argv=None):
    """Run it outside the worker's container (a read-only mount of the runtime volume): inside,
    its own memory would count toward the cgroup the records measure."""
    parser = argparse.ArgumentParser(description="Job memory records summed by kind.")
    parser.add_argument("--days", type=float, default=7)
    parser.add_argument("--logdir", type=Path, help="default: runtime/logs")
    args = parser.parse_args(argv)
    if args.logdir is None:
        from iirp.config import settings

        args.logdir = settings().runtime_dir / "logs"
    since = datetime.now(UTC) - timedelta(days=args.days)
    print(f"{'kind':<32}{'jobs':>8}{'mean MiB':>10}{'max MiB':>10}{'peak rose':>11}")
    for row in summarize(read_records(args.logdir, since)):
        mean, largest = row["mean_change_mib"], row["max_change_mib"]
        print(f"{row['kind']:<32}{row['jobs']:>8}{'-' if mean is None else mean:>10}"
              f"{'-' if largest is None else largest:>10}{row['peak_rose']:>11}")


if __name__ == "__main__":
    main()
