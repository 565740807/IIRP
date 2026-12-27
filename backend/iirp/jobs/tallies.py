"""Each batch's linked and succeeded job counts, from ``batch_job_tally``.

Database triggers (revision ``0057_batch_job_tally``) add a row of differences whenever a link
is added or removed or a linked job enters or leaves SUCCEEDED, so the counts cost one small
read instead of a read of every linked job. A batch made before that revision has no
``baseline`` row until ``backfill`` recounts it; until then ``job_counts`` counts its links.

``python -m iirp.jobs.tallies`` runs the recount once; it is safe to run again.
"""

import logging
import time

from sqlalchemy import func, select, text

from iirp.db import session
from iirp.models import BatchJob, BatchJobTally, Job, RequestScope


def tallied(s, ids):
    """``{batch_id: (total, done)}`` of the batches whose tally is whole (holds a baseline)."""
    if not ids:
        return {}
    return {
        batch_id: (int(total), int(done))
        for batch_id, total, done in s.execute(
            select(BatchJobTally.batch_id, func.sum(BatchJobTally.jobs_total),
                   func.sum(BatchJobTally.jobs_done))
            .where(BatchJobTally.batch_id.in_(ids))
            .group_by(BatchJobTally.batch_id)
            .having(func.bool_or(BatchJobTally.baseline))
        )
    }


def linked(s, ids):
    """``{batch_id: (total, done)}`` counted from the links and their jobs."""
    if not ids:
        return {}
    return {
        batch_id: (total, done)
        for batch_id, total, done in s.execute(
            select(RequestScope.batch_id, func.count(),
                   func.count().filter(Job.status == "SUCCEEDED"))
            .select_from(BatchJob)
            .join(RequestScope, RequestScope.id == BatchJob.scope_id)
            .join(Job, Job.id == BatchJob.job_id)
            .where(RequestScope.batch_id.in_(ids))
            .group_by(RequestScope.batch_id)
        )
    }


def job_counts(s, ids):
    """``{batch_id: (total, done)}``: the tally where it is whole, else the links counted."""
    counts = tallied(s, ids)
    counts.update(linked(s, [identifier for identifier in ids if identifier not in counts]))
    return counts


# One statement, so one snapshot: the differences it deletes are exactly those its count already
# includes, and any committed later stay and add to the baseline. The join reads the three tables
# in one pass each instead of one random read per linked job.
RECOUNT = """
WITH targets AS MATERIALIZED (
    SELECT b.id FROM batch b
    WHERE NOT EXISTS (SELECT 1 FROM batch_job_tally t WHERE t.batch_id = b.id AND t.baseline)
), gone AS (
    DELETE FROM batch_job_tally t USING targets WHERE t.batch_id = targets.id
), links AS (
    SELECT s.batch_id, count(*) AS total, count(*) FILTER (WHERE j.status = 'SUCCEEDED') AS done
    FROM batch_job l JOIN request_scope s ON s.id = l.scope_id JOIN job j ON j.id = l.job_id
    WHERE s.batch_id IN (SELECT id FROM targets)
    GROUP BY s.batch_id
)
INSERT INTO batch_job_tally (batch_id, jobs_total, jobs_done, baseline)
SELECT targets.id, coalesce(links.total, 0), coalesce(links.done, 0), true
FROM targets LEFT JOIN links ON links.batch_id = targets.id
"""


def recount(s):
    """Recount, in ``s``'s transaction, every batch without a baseline; returns how many.

    Merges hold the whole-tally advisory key shared and give way when it is taken, so no
    batch's rows change under the recount except by new differences, which it keeps. The
    statement reads all links once (about half a minute on a full, cold database); it holds no
    lock another writer waits for, only the rows of differences it replaces.
    """
    s.execute(text("SET LOCAL statement_timeout = '600s'"))
    s.execute(text("SET LOCAL lock_timeout = '5s'"))
    s.execute(text("SELECT pg_advisory_xact_lock(hashtext('batch_job_tally_all'), 0)"))
    return s.execute(text(RECOUNT)).rowcount


# A batch deleted after the recount's snapshot and before it committed: the deletion's trigger
# ran before the baseline was visible to it. Rows of a batch whose deletion is not committed yet
# are not touched here; that deletion's own trigger, at its commit, removes them.
ORPHANS = """
DELETE FROM batch_job_tally t WHERE NOT EXISTS (SELECT 1 FROM batch b WHERE b.id = t.batch_id)
"""


def remove_orphans():
    """Delete rows of batches that no longer exist; returns how many."""
    with session() as s, s.begin():
        return s.execute(text(ORPHANS)).rowcount


def backfill():
    """Recount every batch without a baseline, then remove rows of batches deleted meanwhile;
    returns how many batches it recounted. Safe to run again."""
    started = time.monotonic()
    with session() as s, s.begin():
        recounted = recount(s)
    removed = remove_orphans()
    logging.info("batch job tallies recounted batches=%s orphans_removed=%s seconds=%.1f",
                 recounted, removed, time.monotonic() - started)
    return recounted


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    backfill()
