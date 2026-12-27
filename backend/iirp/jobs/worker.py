import contextlib
import contextvars
import json
import logging
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from logging.handlers import RotatingFileHandler

from sqlalchemy.dialects.postgresql import insert

from iirp.config import ROOT, settings
from iirp.db import labeled, session, set_process_label
from iirp.jobs import job_memory
from iirp.jobs.ownership import (
    OwnershipLost,
    OwnershipUnverified,
    WorkerOwnership,
    previous_leases_drained,
)
from iirp.jobs.profiles import development_budget
from iirp.jobs.queue import claim, ensure_defaults, fenced, tick
from iirp.jobs.startup_steps import StartupSteps
from iirp.jobs.timing import StepTimes
from iirp.messages import msg
from iirp.models import SourceBudget, now
from iirp.storage.objects import save_object

STOP = False
WORKER_ID = str(uuid.uuid4())

# The worker log keeps about 60 MB (6 files of 10 MB); HTTP client chatter is
# not written at INFO, so the file spans weeks of events instead of days.
LOG_BYTES, LOG_BACKUPS = 10 * 1024**2, 5
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s job=%(job)s %(message)s"
CURRENT_JOB = contextvars.ContextVar("iirp_log_job", default="-")


class WorkerLogFormatter(logging.Formatter):
    """UTC ISO timestamps, so lines match the database's times."""

    converter = time.gmtime

    def __init__(self):
        super().__init__(LOG_FORMAT, datefmt="%Y-%m-%dT%H:%M:%SZ")


def _tag_job(record):
    record.job = CURRENT_JOB.get()
    return True


@contextlib.contextmanager
def logged_job(job):
    """Lines logged while this thread runs the job carry its id; its sessions, its kind."""
    token = CURRENT_JOB.set(str(job.id))
    try:
        with labeled(f"iirp:job:{job.kind}"):
            yield
    finally:
        CURRENT_JOB.reset(token)


def worker_log_handler(logdir):
    handler = RotatingFileHandler(logdir / "worker-events.log", maxBytes=LOG_BYTES, backupCount=LOG_BACKUPS)
    handler.setFormatter(WorkerLogFormatter())
    handler.addFilter(_tag_job)
    return handler


def quiet_http_clients():
    """Every SEC and market poll would otherwise add an INFO line per request."""
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


def configure_logging(logdir):
    """Rotating, timestamped worker log; HTTP clients log only warnings and errors; each job's
    memory record."""
    logging.basicConfig(level=logging.INFO, handlers=[worker_log_handler(logdir)])
    quiet_http_clients()
    job_memory.configure(logdir)


def stop(*_):
    global STOP
    STOP = True


def provider_budget(provider):
    with session() as s, s.begin():
        s.execute(insert(SourceBudget).values(provider=provider).on_conflict_do_nothing())
        budget = s.get(SourceBudget, provider, with_for_update=True)
        if budget.next_allowed_at > now():
            return (budget.next_allowed_at - now()).total_seconds()
        # This development probe has a 60-second shared request cooldown.
        budget.next_allowed_at = now() + timedelta(
            seconds=development_budget().source_cooldown_seconds
        )
        return 0


def run_probe(job, stopping=lambda: STOP):
    if stopping():
        return
    provider = "sec" if job.kind == "sec_probe" else "yfinance"
    delay = provider_budget(provider)
    if delay:
        fenced(
            job,
            status="RETRY_WAIT",
            error=msg("probe.cooldown"),
            retry_seconds=delay,
        )
        return
    args = [sys.executable, "-m", "iirp.jobs.providers", job.kind, job.target.get("ticker", "AAPL")]
    # A child process bounds libraries whose internal network calls cannot be interrupted.
    # Files avoid pipe deadlocks. The child can never write business results itself.
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        proc = subprocess.Popen(
            args,
            stdout=output,
            stderr=errors,
            start_new_session=True,
            env={**os.environ, "PYTHONPATH": str(ROOT / "backend")},
        )
        started = time.monotonic()
        try:
            while proc.poll() is None:
                if stopping() or not fenced(job, acknowledge_control=False):
                    return
                if time.monotonic() - started > development_budget().provider_deadline_seconds:
                    raise TimeoutError("source probe exceeded its time limit")
                time.sleep(0.5)
            if proc.returncode != 0:
                raise RuntimeError(f"source probe subprocess exited {proc.returncode}")
            output.seek(0)
            response = json.loads(output.read(7 * 1024**2))
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=2)
            # Only acknowledge pause/cancel after the provider has really stopped.
            fenced(job)
    if stopping():
        return
    if response.get("ok"):
        source = save_object(response.pop("payload").encode(), response.pop("media_type"))
        response["source_hash"] = source["sha256"]
        coverage = {
            "provider": provider,
            "target": job.target.get("ticker", "ownership_feed"),
            "status": "SAMPLE_ONLY",
            "message": response["message"],
            "source_hash": source["sha256"],
            "updated_at": now(),
        }
        fenced(job, done=1, result=response, source=source, coverage=coverage, status="SUCCEEDED")
    else:
        with session() as s, s.begin():
            budget = s.get(SourceBudget, provider, with_for_update=True)
            budget.failures += 1
            budget.next_allowed_at = now() + timedelta(
                seconds=response.get("cooldown", development_budget().failure_cooldown_seconds)
            )
        coverage = {
            "provider": provider,
            "target": job.target.get("ticker", "ownership_feed"),
            "status": "FAILED",
            "message": response["message"],
            "updated_at": now(),
        }
        fenced(job, coverage=coverage, status="FAILED", error=response["message"])


def execute(job, stopping=lambda: STOP):
    with logged_job(job), job_memory.measured(job):
        _execute(job, stopping)


def _execute(job, stopping):
    try:
        if job.kind == "fixture_check":
            for i in range(job.progress_done, job.progress_total):
                for _ in range(4):
                    if stopping() or not fenced(job):
                        return
                    time.sleep(0.25)
                source = save_object(
                    json.dumps({"provenance": "synthetic-test-fixture", "step": i + 1}).encode()
                )
                if not fenced(
                    job, done=i + 1, checkpoint={"last_verified_step": i + 1}, source=source
                ):
                    return
            fenced(
                job,
                status="SUCCEEDED",
                result={"message": msg("probe.fixture_done")},
            )
        else:
            run_probe(job, stopping)
    except Exception as exc:
        logging.exception("job failed id=%s type=%s", job.id, type(exc).__name__)
        fenced(
            job, status="FAILED", error=msg("job.interrupted", error=type(exc).__name__)
        )


def collect_finished(futures):
    """Release completed lanes even when a job failed outside its fenced handler."""
    for future in list(futures):
        if future.done():
            lane = futures.pop(future)
            try:
                future.result()
            except Exception as exc:
                # Its lease remains durable; recover() handles unfinished writes.
                logging.exception("completed lane failed lane=%s type=%s", lane, type(exc).__name__)



def run_labeled(name, call, *args):
    """Run ``call`` with its database sessions named ``name``, in a thread of its own."""
    with labeled(name):
        return call(*args)


def housekeeping():
    """Expired sources, price caches and results, old batches and jobs, and the daily exact
    storage check; then the heap freed meanwhile goes back to the system."""
    from iirp.jobs.memory import release_between_jobs
    from iirp.jobs.retention import prune_tick
    from iirp.market.cache import expire_price_cache
    from iirp.storage.inventory import exact_tick
    from iirp.storage.objects import expire_sources

    try:
        removed = expire_sources()
        if removed.get("objects"):
            logging.info("expired sources removed objects=%s bytes=%s", removed["objects"], removed["bytes"])
    except Exception as exc:
        logging.exception("source expiry failed type=%s", type(exc).__name__)
    try:
        removed = expire_price_cache()
        if removed.get("price_caches") or removed.get("analysis_results"):
            logging.info("expired price caches=%s results=%s", removed["price_caches"], removed["analysis_results"])
    except Exception as exc:
        logging.exception("price cache expiry failed type=%s", type(exc).__name__)
    try:
        for name, pruned in (prune_tick() or {}).items():
            if pruned and pruned["deleted"]:
                logging.info("old %s deleted count=%s seconds=%s",
                             name, pruned["deleted"], pruned["seconds"])
    except Exception as exc:
        logging.exception("job retention failed type=%s", type(exc).__name__)
    try:
        exact_tick()
    except Exception as exc:
        logging.exception("exact storage check failed type=%s", type(exc).__name__)
    try:
        release_between_jobs()
    except Exception as exc:
        logging.exception("heap release failed type=%s", type(exc).__name__)


def claim_lane(lane, kinds):
    """A failed source lane must not prevent independent market/compute work."""
    try:
        return claim(kinds, prefer_latest=lane == "sec")
    except Exception as exc:
        logging.exception("task claim failed lane=%s type=%s", lane, type(exc).__name__)
        return None


def feed_index_repair():
    from iirp.insider.feed_index import ensure_cluster, reconcile

    with session() as s, s.begin():
        ensure_cluster(s)
        # Revisions published by an older worker during an upgrade get pointers.
        reconcile(s)


def main():
    from iirp.extensions import validate_runtime_dependencies

    validate_runtime_dependencies()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    logdir = settings().runtime_dir / "logs"
    logdir.mkdir(parents=True, exist_ok=True)
    configure_logging(logdir)
    set_process_label("iirp:worker")
    ensure_defaults()
    # Own the coordinator and its independent liveness monitor before startup
    # recovery or planning can spend time scanning restored durable work.
    with WorkerOwnership(worker_id=WORKER_ID) as owner:
        from iirp.extensions import startup

        boot = StepTimes()
        # A failed step is logged and runs again from the loop; the worker still starts.
        steps = StartupSteps(boot)
        steps.run("extensions", startup)
        steps.run("feed_index", feed_index_repair)
        from iirp.jobs.auto_update import ensure_fresh

        steps.run("freshness",
                  lambda: ensure_fresh({"reason": "startup", "sources": ["sec", "market"]}))
        from iirp import overview_snapshots, page_snapshots
        from iirp.guest import cleanup as guest_cleanup
        from iirp.guest import requests as guest_requests
        from iirp.jobs.handlers import execute_business
        from iirp.jobs.planner import plan_tick
        from iirp.jobs.registry import CORE_LANES
        from iirp.jobs.schedule import schedule_tick
        from iirp.storage.maintenance import operational_log_tick
        lanes = {lane: (limit, set(kinds)) for lane, (limit, kinds) in CORE_LANES.items()}
        from iirp.extensions import jobs as extension_jobs

        # Installed optional features run their own job kinds, one at a time per lane.
        extension_handlers = {}
        core_kinds = {kind for _slots, kinds in lanes.values() for kind in kinds}
        from iirp.extensions import JobSpec, WorkerTicks
        for kind, registration in extension_jobs(core_kinds).items():
            lane, handler, _title = registration
            lanes.setdefault(lane, (1, set()))[1].add(kind)
            if not isinstance(registration, JobSpec) or handler is not None:
                extension_handlers[kind] = handler
        extension_ticks = WorkerTicks()
        from iirp.analysis.season_prior import POLL as season_prior
        from iirp.extensions import polls
        from iirp.insider.sic import POLL as issuer_sic
        from iirp.jobs.poll_guard import Guard
        from iirp.sec import successor_filings, ticker_table
        from iirp.sec.poll import poll_due, poll_once, release_stale_lease
        from iirp.sec.xbrl_fetch import POLL as sec_xbrl_facts

        extension_polls = {spec.key: [spec, None] for spec in polls((
            sec_xbrl_facts, season_prior, issuer_sic, ticker_table.POLL,
            successor_filings.POLL))}
        # A poll that raises waits before its next run instead of running again at once.
        poll_guard = Guard(extension_polls)
        def release_leases():
            release_stale_lease()
            for spec, _future in extension_polls.values():
                spec.release()
        # A lease left behind expires on its own; retrying later could clear a running poll's.
        steps.run("sec_lease", release_leases, retries=False)
        logging.info("coordinator started seconds=%.1f", boot.log_if_slow("coordinator startup"))
        futures = {}
        last_plan = 0.0
        poll_future = None
        chores, last_chores = None, 0.0
        from iirp.jobs.operation_pool import OperationPool
        operations = OperationPool()
        def stopping():
            return STOP or owner.stopping()
        drained = False
        def business(job):
            with logged_job(job), job_memory.measured(job):
                return run_business(job)
        def run_business(job):
            if job.kind in extension_handlers:
                return extension_handlers[job.kind](job, stopping)
            if job.kind == overview_snapshots.KIND:
                return overview_snapshots.run(job, stopping)
            if job.kind == page_snapshots.KIND:
                return page_snapshots.run(job, stopping)
            try:
                return execute_business(job, stopping, runner=operations if job.kind.startswith("market_") or job.kind == "research_compute" else None)
            finally:
                from iirp.jobs.planner import plan_job_scopes
                if not stopping():
                    plan_job_scopes(job.id)
        try:
            with ThreadPoolExecutor(max_workers=5, thread_name_prefix="iirp") as pool:
                while not stopping():
                    try:
                        owner.require()
                        collect_finished(futures)
                        round_times = StepTimes()
                        if time.monotonic() - last_plan >= 2:
                            last_plan = time.monotonic()
                            for name, call in (
                                ("tick", tick),
                                ("plan_tick", lambda: plan_tick(time_budget_seconds=1.0)),
                                ("schedule_tick", schedule_tick),
                                ("extension_ticks", extension_ticks.run),
                                ("operational_log", operational_log_tick),
                                ("guest_cleanup", guest_cleanup.tick),
                                ("startup_retry", steps.retry),
                                ("guest_requests", guest_requests.tick),
                                ("operation_children", operations.close_idle),
                            ):
                                with round_times.step(name), labeled(f"iirp:tick:{name}"):
                                    call()
                            if (drained and (poll_future is None or poll_future.done())
                                    and len(futures) < 5
                                    and sum(value == "sec" for value in futures.values()) < lanes["sec"][0]
                                    and poll_due()):
                                # The SEC latest poll uses an SEC lane slot, not a job.
                                poll_future = pool.submit(run_labeled, "iirp:poll:sec", poll_once,
                                                          stopping)
                                futures[poll_future] = "sec"
                            # Optional polls come after it and take a slot of their lane (one
                            # at a time in a lane of their own).
                            for entry in extension_polls.values():
                                spec, running = entry
                                limit = lanes[spec.lane][0] if spec.lane in lanes else 1
                                if (drained and (running is None or running.done())
                                        and len(futures) < 5
                                        and sum(value == spec.lane for value in futures.values())
                                        < limit
                                        and poll_guard.ready(spec.key)
                                        and spec.due()):
                                    entry[1] = pool.submit(run_labeled, f"iirp:poll:{spec.key}",
                                                           poll_guard.run, spec, stopping)
                                    futures[entry[1]] = spec.lane
                            if (chores is None or not chores.is_alive()) and time.monotonic() - last_chores >= 600:
                                last_chores = time.monotonic()
                                chores = threading.Thread(
                                    target=run_labeled, args=("iirp:worker:housekeeping", housekeeping),
                                    name="housekeeping", daemon=True)
                                chores.start()
                        if not drained:
                            with round_times.step("drain"):
                                drained = previous_leases_drained()
                            if not drained:
                                round_times.log_if_slow("coordinator round")
                                owner.advance()
                                time.sleep(0.25)
                                continue
                        for lane, (limit, kinds) in lanes.items():
                            owner.require()
                            if (
                                len(futures) >= 5
                                or sum(value == lane for value in futures.values()) >= limit
                            ):
                                continue
                            with round_times.step(f"claim:{lane}"):
                                job = claim_lane(lane, kinds)
                            if job:
                                # The claim began under a fresh check; only a loss abandons it.
                                owner.require(fresh=False)
                                future = (
                                    pool.submit(execute, job, stopping)
                                    if lane == "diagnostic"
                                    else pool.submit(business, job)
                                )
                                futures[future] = lane
                        round_times.log_if_slow("coordinator round")
                        owner.advance()
                        time.sleep(0.5)
                    except OwnershipLost:
                        break
                    except OwnershipUnverified:
                        # A late check pauses planning and claims; running work continues.
                        time.sleep(0.25)
                    except Exception as exc:
                        logging.exception("worker loop failed type=%s", type(exc).__name__)
                        time.sleep(2)
        finally:
            operations.close()
        owner.require(fresh=False)



if __name__ == "__main__":
    main()
