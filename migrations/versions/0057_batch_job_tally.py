"""Each batch's job counts, kept as the jobs and links change: ``batch_job_tally``.

The task list shows how many of a batch's linked jobs exist and how many succeeded. Counting
them reads every linked job, a random read per job on a cold disk; a history round links tens
of thousands. Triggers on ``batch``, ``request_scope``, ``batch_job`` and ``job`` add a row of
differences in the same transaction as each change, so every writer is covered.

The rows are only ever inserted, never updated in place: a job's completion never waits for
another transaction on a shared count. A trigger then folds the batch's rows into one, but only
when no other transaction holds them (an advisory try-lock and ``SKIP LOCKED``), so the read
sums one row or a few.

A batch made after this revision starts with a ``baseline`` row and its rows are complete.
A batch made before has only the differences since, and readers count its links as before
until ``iirp.jobs.tallies.backfill`` recounts it, outside the migration.

A later revision that changes the type of ``job.status``, ``request_scope.batch_id`` or
``batch_job.scope_id`` / ``job_id`` must drop the triggers that name them first and create them
again afterwards: PostgreSQL refuses to alter a column used in a trigger definition (0A000).
"""
import sqlalchemy as sa
from alembic import op

revision = "0057_batch_job_tally"
down_revision = "0056_issuer_sic"
branch_labels = None
depends_on = None

# Advisory keys (two numbers, apart from the application's one-number keys): a batch's merge or
# recount holds ``(KEY, hash of its id)``; every merge also holds ``(WHOLE, 0)`` shared, which a
# recount of many batches takes alone (``iirp.jobs.tallies``).
KEY = "hashtext('batch_job_tally')"
WHOLE = "hashtext('batch_job_tally_all')"

FUNCTIONS = [
    f"""
CREATE FUNCTION batch_job_tally_merge(target varchar) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    -- One at a time, so no advisory lock is taken for a batch with nothing to merge.
    IF (SELECT count(*) FROM batch_job_tally WHERE batch_id = target) < 2 THEN
        RETURN;
    END IF;
    IF NOT pg_try_advisory_xact_lock_shared({WHOLE}, 0) THEN
        RETURN;
    END IF;
    IF NOT pg_try_advisory_xact_lock({KEY}, hashtext(target)) THEN
        RETURN;
    END IF;
    WITH gone AS (
        DELETE FROM batch_job_tally WHERE id IN (
            SELECT id FROM batch_job_tally WHERE batch_id = target FOR UPDATE SKIP LOCKED)
        RETURNING jobs_total, jobs_done, baseline)
    INSERT INTO batch_job_tally (batch_id, jobs_total, jobs_done, baseline)
    SELECT target, sum(jobs_total), sum(jobs_done), bool_or(baseline) FROM gone
    HAVING count(*) > 0;
END
$$
""",
    """
CREATE FUNCTION batch_job_tally_add(target varchar, total bigint, done bigint)
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF target IS NULL OR (total = 0 AND done = 0) THEN
        RETURN;
    END IF;
    INSERT INTO batch_job_tally (batch_id, jobs_total, jobs_done, baseline)
    VALUES (target, total, done, false);
    PERFORM batch_job_tally_merge(target);
END
$$
""",
    # Links added or removed by one statement, grouped by batch. A removed link is counted as
    # done from its job's state when removed, without locking the job: today only retention
    # removes links, of finished jobs it holds or of batches with no active job. A writer that
    # removes the link of an unfinished job must lock the job row first (as ``fenced`` does),
    # or a completion committing meanwhile still sees the link and counts it as done.
    """
CREATE FUNCTION batch_job_tally_links() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    item record;
BEGIN
    IF TG_OP = 'INSERT' THEN
        FOR item IN
            SELECT s.batch_id, count(*) AS total,
                   count(*) FILTER (WHERE j.status = 'SUCCEEDED') AS done
            FROM new_rows l JOIN request_scope s ON s.id = l.scope_id JOIN job j ON j.id = l.job_id
            GROUP BY s.batch_id ORDER BY s.batch_id
        LOOP
            PERFORM batch_job_tally_add(item.batch_id, item.total, item.done);
        END LOOP;
    ELSE
        FOR item IN
            SELECT s.batch_id, count(*) AS total,
                   count(*) FILTER (WHERE j.status = 'SUCCEEDED') AS done
            FROM old_rows l JOIN request_scope s ON s.id = l.scope_id JOIN job j ON j.id = l.job_id
            GROUP BY s.batch_id ORDER BY s.batch_id
        LOOP
            PERFORM batch_job_tally_add(item.batch_id, -item.total, -item.done);
        END LOOP;
    END IF;
    RETURN NULL;
END
$$
""",
    # A link moved to another scope or job; no writer does this, and it stays counted if one does.
    """
CREATE FUNCTION batch_job_tally_relink() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM batch_job_tally_add(
        (SELECT batch_id FROM request_scope WHERE id = OLD.scope_id), -1,
        -(SELECT count(*) FROM job WHERE id = OLD.job_id AND status = 'SUCCEEDED'));
    PERFORM batch_job_tally_add(
        (SELECT batch_id FROM request_scope WHERE id = NEW.scope_id), 1,
        (SELECT count(*) FROM job WHERE id = NEW.job_id AND status = 'SUCCEEDED'));
    RETURN NULL;
END
$$
""",
    # A job entering or leaving SUCCEEDED, for every batch linking it. A new link holds the
    # job's key (its foreign key) until it commits, and its trigger reads the job's committed
    # state; the job's row lock waits for such a link, so the read of the links that follows
    # sees it, and a link made later waits for this transaction. A completion already holds
    # that lock (``iirp.jobs.queue.fenced``) except a shared computation's: that one now waits
    # for a new link not yet committed, and fails at the 500 ms lock timeout if the linking
    # transaction stays open longer. A planner sends its link's INSERT when its scope
    # transaction commits (``iirp.jobs.batches.add_job`` adds it last), so the wait is short.
    """
CREATE FUNCTION batch_job_tally_job() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    item record;
BEGIN
    PERFORM 1 FROM job WHERE id = NEW.id FOR UPDATE;
    FOR item IN
        SELECT s.batch_id, count(*) AS links
        FROM batch_job l JOIN request_scope s ON s.id = l.scope_id
        WHERE l.job_id = NEW.id
        GROUP BY s.batch_id ORDER BY s.batch_id
    LOOP
        PERFORM batch_job_tally_add(item.batch_id, 0,
            CASE WHEN NEW.status = 'SUCCEEDED' THEN item.links ELSE -item.links END);
    END LOOP;
    RETURN NULL;
END
$$
""",
    # A scope moved to another batch; no writer does this either.
    """
CREATE FUNCTION batch_job_tally_scope() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    total bigint;
    done bigint;
BEGIN
    SELECT count(*), count(*) FILTER (WHERE j.status = 'SUCCEEDED') INTO total, done
    FROM batch_job l JOIN job j ON j.id = l.job_id WHERE l.scope_id = NEW.id;
    PERFORM batch_job_tally_add(OLD.batch_id, -total, -done);
    PERFORM batch_job_tally_add(NEW.batch_id, total, done);
    RETURN NULL;
END
$$
""",
    # A batch's rows go when its deletion commits (a deferred trigger), so rows another
    # transaction committed meanwhile, such as a recount's baseline, go with them.
    """
CREATE FUNCTION batch_job_tally_batch() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        INSERT INTO batch_job_tally (batch_id, jobs_total, jobs_done, baseline)
        VALUES (NEW.id, 0, 0, true);
    ELSE
        DELETE FROM batch_job_tally WHERE batch_id = OLD.id;
    END IF;
    RETURN NULL;
END
$$
""",
]

TRIGGERS = [
    ("batch_job_tally_insert", "batch_job",
     "AFTER INSERT ON batch_job REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT",
     "batch_job_tally_links"),
    ("batch_job_tally_delete", "batch_job",
     "AFTER DELETE ON batch_job REFERENCING OLD TABLE AS old_rows FOR EACH STATEMENT",
     "batch_job_tally_links"),
    ("batch_job_tally_relink", "batch_job",
     "AFTER UPDATE ON batch_job FOR EACH ROW WHEN (OLD.scope_id IS DISTINCT FROM NEW.scope_id"
     " OR OLD.job_id IS DISTINCT FROM NEW.job_id)", "batch_job_tally_relink"),
    ("batch_job_tally_job", "job",
     "AFTER UPDATE OF status ON job FOR EACH ROW"
     " WHEN ((OLD.status = 'SUCCEEDED') IS DISTINCT FROM (NEW.status = 'SUCCEEDED'))",
     "batch_job_tally_job"),
    ("batch_job_tally_scope", "request_scope",
     "AFTER UPDATE OF batch_id ON request_scope FOR EACH ROW"
     " WHEN (OLD.batch_id IS DISTINCT FROM NEW.batch_id)", "batch_job_tally_scope"),
    ("batch_job_tally_batch_insert", "batch", "AFTER INSERT ON batch FOR EACH ROW",
     "batch_job_tally_batch"),
    ("batch_job_tally_batch_delete", "batch",
     "AFTER DELETE ON batch DEFERRABLE INITIALLY DEFERRED FOR EACH ROW",
     "batch_job_tally_batch"),
]


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "batch_job_tally",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("batch_id", sa.String(36), nullable=False),
        sa.Column("jobs_total", sa.BigInteger(), nullable=False),
        sa.Column("jobs_done", sa.BigInteger(), nullable=False),
        sa.Column("baseline", sa.Boolean(), nullable=False),
    )
    op.create_index("ix_batch_job_tally_batch_id", "batch_job_tally", ["batch_id"])
    for function in FUNCTIONS:
        op.execute(function)
    for name, _table, timing, function in TRIGGERS:
        kind = "CONSTRAINT TRIGGER" if "DEFERRABLE" in timing else "TRIGGER"
        op.execute(f"CREATE {kind} {name} {timing} EXECUTE FUNCTION {function}()")


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    for name, table, _timing, _function in TRIGGERS:
        op.execute(f"DROP TRIGGER {name} ON {table}")
    for function in ("batch_job_tally_batch()", "batch_job_tally_scope()",
                     "batch_job_tally_job()", "batch_job_tally_relink()",
                     "batch_job_tally_links()", "batch_job_tally_add(varchar, bigint, bigint)",
                     "batch_job_tally_merge(varchar)"):
        op.execute(f"DROP FUNCTION {function}")
    op.drop_table("batch_job_tally")
