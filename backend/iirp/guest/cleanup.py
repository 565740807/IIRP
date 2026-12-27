"""Removing guests' expired sandboxes: a worker tick every five minutes, and the command
``python -m iirp.guest purge``.

Each sandbox goes in a transaction of its own, its rows with it (their foreign keys cascade).
Two workers overlapping during a deploy skip each other's locked rows. Usage counts are kept
two days past their own, so a guest's daily limits hold for the whole day.

First the batches its requests made (``iirp.guest.requests``) go: an open one is cancelled and
the sandbox waits for the next round; a settled one is deleted, with the analyses made in it
(their results and research tracks). Jobs others wait for stay. A
guest's batch that cannot go yet, or that no sandbox refers to any longer, stays a guest's
(hidden from the owner's list and other guests) and is released by ``orphans`` in a later
round. Requests still waiting after REQUEST_TIMEOUT fail.
"""
import logging
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, exists, func, or_, select, text, update

from iirp.db import session
from iirp.messages import NotFoundError, UserError, msg
from iirp.models import Batch, GuestRef, GuestRequest, GuestSandbox
from iirp.models.jobs import SETTLED_STATES

ET = ZoneInfo("America/New_York")
INTERVAL = 300
# Sandboxes one tick removes; the next tick goes on.
BATCH = 20
USAGE_DAYS = 2
USAGE_BATCH = 1000
# How long an expired sandbox may stay before the owner's health page says so.
BEHIND = timedelta(minutes=30)
REQUEST_TIMEOUT = timedelta(minutes=10)
ORPHAN_AGE = timedelta(minutes=30)
_last_run = None


def tick():
    """Run the cleanup once every INTERVAL seconds of the worker's rounds."""
    global _last_run
    if _last_run is not None and time.monotonic() - _last_run < INTERVAL:
        return
    _last_run = time.monotonic()
    try:
        removed = purge(limit=BATCH)
        if removed:
            logging.info("guest sandboxes removed count=%s", removed)
        if released := orphans():
            logging.info("guest batches without a sandbox released count=%s", released)
    except Exception:
        logging.exception("guest cleanup failed")


def purge(everything=False, limit=None) -> int:
    """Remove expired sandboxes, up to ``limit``, and old usage counts; fail requests waiting too
    long. Returns how many sandboxes were removed. ``everything`` ends the unexpired ones first:
    their guests stop seeing them at once, and one that still waits for a batch to be cancelled
    is expired for the next round."""
    removed, waiting = 0, []
    if everything:
        with session() as s, s.begin():
            s.execute(update(GuestSandbox).where(GuestSandbox.expires_at > func.now()).values(
                expires_at=func.now()))
    while limit is None or removed + len(waiting) < limit:
        with session() as s, s.begin():
            found = s.scalar(select(GuestSandbox.id).where(
                GuestSandbox.id.not_in(waiting), GuestSandbox.expires_at <= func.now())
                .order_by(GuestSandbox.expires_at).limit(1).with_for_update(skip_locked=True))
            if found is None:
                break
            if not _release(s, found):
                waiting.append(found)
                continue
            s.execute(delete(GuestSandbox).where(GuestSandbox.id == found))
        removed += 1
    cutoff = datetime.now(ET).date() - timedelta(days=USAGE_DAYS)
    with session() as s, s.begin():
        s.execute(text("DELETE FROM guest_usage WHERE ctid = ANY(ARRAY(SELECT ctid FROM"
                       " guest_usage WHERE day < :cutoff LIMIT :batch))"),
                  {"cutoff": cutoff, "batch": USAGE_BATCH})
        s.execute(update(GuestRequest).where(
            GuestRequest.status.in_(("queued", "running")),
            GuestRequest.created_at < func.now() - REQUEST_TIMEOUT).values(
                status="failed", message=msg("guest.request_timeout"), finished_at=func.now()))
    return removed


def _release(s, sandbox_id) -> bool:
    """Release the batches a sandbox's requests made; whether none of them was open."""
    return release(s.scalars(select(GuestRef.ref_id).where(
        GuestRef.sandbox_id == sandbox_id, GuestRef.kind == "batch")).all())


def release(batch_ids) -> bool:
    """Cancel the open guests' batches among ``batch_ids`` and delete the settled ones the batch
    retention's rules let go; whether none was open. Cancelling a guest's batch stops no job
    someone else waits for (``iirp.jobs.batches``). One not deletable yet (a job of it still
    runs for others, its planning signal still waits) stays a guest's for ``orphans``."""
    from iirp.jobs.batches import control_batch
    from iirp.jobs.retention import _delete_batch

    if not batch_ids:
        return True
    with session() as s:
        made = s.execute(select(Batch.id, Batch.status).where(
            Batch.id.in_(batch_ids), Batch.trigger == "guest")).all()
    settled = (Batch.trigger == "guest") & Batch.status.in_(SETTLED_STATES)
    for batch_id, status in made:
        if status not in SETTLED_STATES:
            try:
                control_batch(batch_id, "cancel", view=False)
            except (UserError, NotFoundError):
                logging.warning("guest batch not cancelled batch=%s status=%s", batch_id, status)
        else:
            _drop_analyses(batch_id)
            _delete_batch(batch_id, func.now(), settled)
    return all(status in SETTLED_STATES for _, status in made)


def _drop_analyses(batch_id):
    """Delete the analyses a guest's settled batch holds, with their results and the research
    tracks through them, so the batch retention's rules let the batch go."""
    from iirp.models import AnalysisRequest, AnalysisResult, ResearchTrack
    from iirp.storage.maintenance import lock_analysis_references

    with session() as s, s.begin():
        # Reads and publications of results hold the same lock.
        lock_analysis_references(s)
        made = select(AnalysisRequest.id).where(AnalysisRequest.batch_id == batch_id)
        s.execute(delete(ResearchTrack).where(or_(ResearchTrack.origin_id.in_(made),
                                                  ResearchTrack.latest_id.in_(made))))
        s.execute(delete(AnalysisResult).where(AnalysisResult.analysis_id.in_(made)))
        s.execute(delete(AnalysisRequest).where(AnalysisRequest.batch_id == batch_id))


def orphans() -> int:
    """Release guests' batches no sandbox refers to: one made while its sandbox was purged, one
    not deletable when its sandbox went, one restored from a backup (guests' tables are not
    in backups). Only after ORPHAN_AGE, so a request still running is not taken for one."""
    from iirp.jobs.retention import batch_prunable

    settled = (Batch.trigger == "guest") & Batch.status.in_(SETTLED_STATES)
    with session() as s:
        # Only those it can act on now: open and not being cancelled yet, or deletable. One that
        # cannot go yet does not hold back the others.
        found = s.scalars(select(Batch.id).where(
            Batch.trigger == "guest", Batch.created_at < func.now() - ORPHAN_AGE,
            ~exists(select(GuestRef.ref_id).where(GuestRef.kind == "batch",
                                                  GuestRef.ref_id == Batch.id)),
            # The analyses a settled one holds do not keep it: ``release`` deletes them first.
            or_(Batch.status.not_in(SETTLED_STATES) & Batch.requested_action.is_(None),
                batch_prunable(func.now(), settled, analyses=False)))
            .order_by(Batch.created_at).limit(BATCH)).all()
    release(found)
    return len(found)


def health_groups(s, current):
    """A warning while a sandbox stays more than BEHIND past its expiry."""
    oldest = s.scalar(select(func.min(GuestSandbox.expires_at)))
    if oldest is None or current - oldest <= BEHIND:
        return []
    return [{"key": "guest_cleanup_behind", "severity": "warning", "since": oldest,
             "raised": oldest + BEHIND,
             "message": msg("health.guest_cleanup_behind", time=oldest.isoformat()),
             "action": {"kind": "command", "value": "./iirp guest-purge"}}]
