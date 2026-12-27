from datetime import datetime, timezone
from unittest.mock import patch

import psycopg
from iirp.messages import msg
from iirp.storage.status import system_database_state

from tests.zh import zh


class _Cursor:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def execute(self, statement):
        assert "worker_heartbeat" in statement and "alembic_version" in statement
        assert "job_prune" in statement

    def fetchone(self):
        pruned = {"ran_at": "2026-10-27T10:00:00+00:00", "deleted": 120}
        return datetime.now(timezone.utc), datetime.now(timezone.utc), "0013", pruned


class _Connection:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def cursor(self):
        return _Cursor()


def test_system_database_state_is_bounded_and_fresh():
    with patch("iirp.storage.status.psycopg.connect", return_value=_Connection()) as connect:
        worker, migration, pruned = system_database_state()
    assert worker["online"] is True and worker["progress"] is not None
    assert migration == "0013" and pruned["deleted"] == 120
    assert connect.call_args.kwargs["connect_timeout"] == 2
    assert "statement_timeout=1800" in connect.call_args.kwargs["options"]


def test_system_database_failure_is_unknown_not_offline():
    with patch("iirp.storage.status.psycopg.connect", side_effect=psycopg.OperationalError("unavailable")):
        worker, migration, pruned = system_database_state()
    assert pruned is None
    assert worker == {"online": None, "last_seen": None, "error": msg("system.database_state_failed")}
    assert zh(migration) == "未知"
