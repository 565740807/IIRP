"""The predecessor table steps down and up on its own.

Uses a disposable iirp_v1_test_* database.
"""

from alembic import command
from iirp.db import engine
from iirp.extensions import alembic_config
from sqlalchemy import inspect

from tests.insider.test_accepted_trades_index import stepped_down
from tests.insider.test_issuer_accepted_index import versions
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401


def tables():
    return set(inspect(engine()).get_table_names())


def test_the_migration_steps_down_and_up():
    config = alembic_config()
    before = versions()
    # 0034 or a later public revision is the head.
    assert "issuer_predecessor" in tables()
    command.downgrade(config, "0033_sparse_bar_splits")
    assert "issuer_predecessor" not in tables() and "issuer" in tables()
    assert versions() == stepped_down(before, "0033_sparse_bar_splits")
    command.upgrade(config, "heads")
    assert "issuer_predecessor" in tables() and versions() == before
