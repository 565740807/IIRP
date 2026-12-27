"""Sequential header verification with per-document durable, fenced checkpoints."""
import time
from types import SimpleNamespace

from sqlalchemy import select

from iirp.db import session
from iirp.events.collection import persist, update_progress
from iirp.jobs.batches import advisory
from iirp.jobs.handlers import ManualPriorityYield, scope_links, should_yield_to_manual
from iirp.jobs.operation_pool import OperationChild, OperationInterrupted
from iirp.jobs.queue import fenced, lease_valid
from iirp.messages import msg
from iirp.models import EarningsSource, Job, SourceObservation, now
from iirp.storage.objects import register_object, save_object


def run_documents(job, stopping, runner=None):
    # Keep a child only for this task; SEC concurrency and the transport's shared
    # reservation slots are unchanged. Each operation retains its own deadline.
    # The task yields after 90 seconds and closes this child on exit. Keep its
    # connection for that bounded task instead of recycling it every 32 headers.
    child = None if runner else OperationChild(max_jobs=len(job.target["documents"]), poll_seconds=0.02)
    runner = runner or child
    started = time.monotonic()
    errors = dict(job.checkpoint.get("header_errors", {}))
    attempts = (dict(job.checkpoint.get("header_attempts", {}))
                if job.checkpoint.get("header_attempt_control_version", job.control_version) == job.control_version else {})

    def retry_response():
        pending = [attempts.get(key, 0) for key in errors if attempts.get(key, 0) < 3]
        return ({"ok": False, "error": msg("events.dates.header_retry", count=len(pending)),
                 "retry_attempt": max(1, min(pending))} if pending else None)

    last_heartbeat = 0
    measured = False

    def checkpoint():
        nonlocal last_heartbeat
        if stopping():
            return False
        stamp = time.monotonic()
        # Keep the existing disposable SEC supervisor's half-second heartbeat.
        # Other polls still verify the token and durable control immediately.
        if stamp - last_heartbeat >= 0.5:
            if not fenced(job, acknowledge_control=False):
                return False
            if should_yield_to_manual(job):
                raise ManualPriorityYield
            last_heartbeat = stamp
            return True
        return lease_valid(job)

    try:
        admitted = False
        saved = set()

        def admit(s, current):
            nonlocal admitted, saved
            # Retries and expanded ranges can have different group identities.
            # Overlapping originals share a lease; disjoint groups retain the
            # existing SEC lane concurrency and shared request budget.
            advisory(s, ["earnings-headers", job.target["symbol"]])
            current.checkpoint = {**current.checkpoint, "headers_active": False,
                                  "header_attempts": attempts,
                                  "header_attempt_control_version": job.control_version}
            others = s.scalars(select(Job.target).where(
                Job.id != current.id, Job.kind == "sec_earnings_document",
                Job.target["symbol"].astext == job.target["symbol"],
                Job.status.in_(("RUNNING", "PAUSE_REQUESTED", "CANCEL_REQUESTED")),
                Job.lease_until > now(), Job.checkpoint["headers_active"].as_boolean().is_(True),
            ))
            accessions = {target["accession"] for target in job.target["documents"]}
            if any(accessions.intersection(target["accession"] for target in other.get("documents", [other]))
                   for other in others):
                return
            admitted = True
            current.checkpoint = {**current.checkpoint, "headers_active": True}
            current.progress_total = len(job.target["documents"])
            saved = set(s.scalars(select(EarningsSource.key).where(
                EarningsSource.symbol == job.target["symbol"], EarningsSource.provider == "sec_document")))
            current.progress_done = sum(target["accession"] in saved for target in job.target["documents"])

        if not fenced(job, business_write=admit):
            raise OperationInterrupted
        if not admitted:
            return {"ok": True, "data": {"remaining": True, "waiting": True}}
        last_heartbeat = time.monotonic()
        # New originals precede earlier failures when a bounded unit resumes.
        targets = sorted(job.target["documents"], key=lambda target: bool(attempts.get(target["accession"])))
        new_originals = any(d["accession"] not in saved and not attempts.get(d["accession"]) for d in targets)
        for index, target in enumerate(targets):
            if not checkpoint():
                raise OperationInterrupted
            with session() as s:
                if s.get(EarningsSource, (job.target["symbol"], "sec_document", target["accession"])):
                    errors.pop(target["accession"], None)
                    continue
            if attempts.get(target["accession"], 0) >= 3:
                continue
            # A continuation drains new work, then schedules the old failures'
            # normal backoff rather than retrying them in this immediate claim.
            if new_originals and attempts.get(target["accession"]):
                continue
            # Yield at a document boundary before the existing 110-second unit
            # limit. A later claim skips every already-committed original.
            if time.monotonic() - started >= 90:
                if any(d["accession"] not in saved and not attempts.get(d["accession"])
                       for d in targets[index:]):
                    return {"ok": True, "data": {"remaining": True}}
                return retry_response() or {"ok": True, "data": {"header_errors": errors}}
            before = time.monotonic()
            item_target = {"symbol": job.target["symbol"], **target}
            response = (runner.run("sec_earnings_document", item_target, checkpoint,
                                   deadline=110 - (time.monotonic() - started)) if child
                        else runner.run("sec_earnings_document", item_target, checkpoint))
            if not response.get("ok"):
                # Shared provider cooldown, or a busy database of our own, is a deferred
                # attempt, not a failed original. Leave failure accounting for terminal
                # fetch errors.
                if response.get("source_wait") or response.get("database_busy"):
                    def waiting(s, current):
                        current.checkpoint = {**current.checkpoint, "header_waiting": target["accession"],
                                              "header_errors": errors}
                    if not fenced(job, business_write=waiting):
                        raise OperationInterrupted
                    return response
                error = response.get("error") or msg("source.no_result")
                errors[target["accession"]] = error
                attempts[target["accession"]] = attempts.get(target["accession"], 0) + 1
                def failed(s, current):
                    current.checkpoint = {**current.checkpoint, "header_errors": errors, "header_attempts": attempts}
                if not fenced(job, business_write=failed):
                    raise OperationInterrupted
                continue
            errors.pop(target["accession"], None)
            data = response["data"]
            sources = {d["url"]: save_object(d["payload"].encode(), d["media_type"])
                       for d in data["source_documents"]}
            source = next(iter(sources.values()))

            def commit(s, current):
                if stopping():
                    raise OperationInterrupted
                for value in sources.values():
                    register_object(s, value)
                persist(s, SimpleNamespace(kind=job.kind, target=item_target), data, sources, source)
                s.add(SourceObservation(job_id=current.id, source_hash=source["sha256"],
                                        provider="sec", params=item_target))
                current.progress_total = len(job.target["documents"])
                current.progress_done += 1
                current.checkpoint = {**current.checkpoint,
                    "header_waiting": None,
                    "header_errors": errors,
                    "header_seconds": current.checkpoint.get("header_seconds", 0) + time.monotonic() - before,
                    "header_count": current.checkpoint.get("header_count", 0) + 1,
                    "header_provider_seconds": current.checkpoint.get("header_provider_seconds", 0)
                                               + response.get("operation_seconds", 0),
                    "header_pace_seconds": current.checkpoint.get("header_pace_seconds", 0)
                                           + (time.monotonic() - before if measured else 0),
                    "header_pace_count": current.checkpoint.get("header_pace_count", 0) + int(measured)}
                s.flush()
                for scope in scope_links(s, current.id):
                    update_progress(s, scope)
            if not fenced(job, business_write=commit):
                raise OperationInterrupted
            # Exclude the first successful operation of every child/claim,
            # including restarts, because it includes process startup.
            measured = True
        # The retry budget belongs to each original, including across bounded
        # yields or shared source cooldowns. Saved originals are never fetched again.
        return retry_response() or {"ok": True, "data": {"header_errors": errors}}
    finally:
        if child:
            child.close()
        # Control is acknowledged only after the provider has stopped.
        fenced(job)
