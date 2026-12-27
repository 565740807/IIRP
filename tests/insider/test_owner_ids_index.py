"""``0055_event_owner_index`` keeps an existing ``ix_event_owner_ids`` and builds a missing one.

Uses a disposable iirp_v1_test_* database.
"""

from alembic import command
from iirp.db import engine
from iirp.extensions import alembic_config
from sqlalchemy import inspect, text

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

REVISION = "0055_event_owner_index"


def owner_index():
    return next((item for item in inspect(engine()).get_indexes("transaction_event")
                 if item["name"] == "ix_event_owner_ids"), None)


def test_an_existing_index_is_kept_and_a_missing_one_built():
    built = owner_index()
    assert built and built["column_names"] == ["owner_ids"]
    with engine().begin() as connection:
        oid = connection.scalar(text("SELECT 'ix_event_owner_ids'::regclass::oid"))
        # A database whose earlier revisions made the index has not recorded this one yet.
        connection.execute(text("UPDATE alembic_version SET version_num = '0054_guest_analysis'"
                                f" WHERE version_num = '{REVISION}'"))
    command.upgrade(alembic_config(), "heads")
    with engine().connect() as connection:
        assert connection.scalar(text("SELECT 'ix_event_owner_ids'::regclass::oid")) == oid
    command.downgrade(alembic_config(), "0054_guest_analysis")
    assert owner_index() is None
    command.upgrade(alembic_config(), "heads")
    assert owner_index() == built
