"""Bounded database probe for the interactive system panel."""

from datetime import datetime, timedelta, timezone

import psycopg
from sqlalchemy.engine import make_url

from iirp.config import settings
from iirp.db import READ_ONLY, label
from iirp.messages import msg


def system_database_state():
    """Worker, migration and the latest old-job deletion, off the shared SQLAlchemy pool.

    The pool is avoided because storage work or workers can saturate it.
    """
    url = make_url(settings().database_url)
    try:
        with psycopg.connect(
            host=url.host,
            port=url.port,
            dbname=url.database,
            user=url.username,
            password=url.password,
            connect_timeout=2,
            application_name=label(),
            options="-c timezone=UTC -c statement_timeout=1800 -c lock_timeout=500",
        ) as connection:
            if READ_ONLY.get():
                connection.read_only = True
            with connection.cursor() as cursor:
                # Liveness rows are named by worker id; each worker's main-loop
                # progress row adds a suffix. Progress is read for the newest worker
                # only and is null for a worker that does not publish it.
                cursor.execute(
                    "SELECT (SELECT max(last_seen) FROM worker_heartbeat "
                    "WHERE right(id, 5) <> ':loop'), "
                    "(SELECT p.last_seen FROM worker_heartbeat w LEFT JOIN worker_heartbeat p "
                    "ON p.id = w.id || ':loop' WHERE right(w.id, 5) <> ':loop' "
                    "ORDER BY w.last_seen DESC LIMIT 1), "
                    "(SELECT string_agg(version_num, ',' ORDER BY version_num) "
                    "FROM alembic_version), "
                    "(SELECT json_build_object('ran_at', created_at, "
                    "'deleted', details -> 'deleted') FROM maintenance_run "
                    "WHERE kind = 'job_prune' ORDER BY created_at DESC LIMIT 1)"
                )
                last_seen, progress, migration, pruned = cursor.fetchone()
        return (
            {"online": bool(last_seen and last_seen > datetime.now(timezone.utc) - timedelta(seconds=15)),
             "last_seen": last_seen, "progress": progress, "error": None},
            migration or msg("common.unknown"),
            pruned,
        )
    except psycopg.Error:
        return ({"online": None, "last_seen": None, "error": msg("system.database_state_failed")},
                msg("common.unknown"), None)
