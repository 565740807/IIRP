"""The indexes that bound a feed group refresh to one company's day step down and up on
their own.

Uses a disposable iirp_v1_test_* database.
"""

from alembic import command
from iirp.db import engine, session
from iirp.extensions import alembic_config
from sqlalchemy import inspect, text

from tests.insider.test_accepted_trades_index import stepped_down
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

GROUP_INDEXES = {"ix_event_issuer_accepted", "ix_event_issuer_regrouped"}


def indexes():
    return {item["name"] for item in inspect(engine()).get_indexes("transaction_event")}


def versions():
    with session() as s:
        return set(s.scalars(text("SELECT version_num FROM alembic_version")))


def public_head(heads):
    """The public chain's head; optional modules' revisions start with a letter."""
    return {head for head in heads if head[0].isdigit()}


def test_the_migration_steps_down_and_up():
    config = alembic_config()
    before = versions()
    # 0029 or a later public revision is the head.
    assert max(public_head(before)) >= "0029_event_issuer_accepted" and GROUP_INDEXES <= indexes()
    command.downgrade(config, "0028_event_accepted_trades")
    assert not GROUP_INDEXES & indexes()
    assert {"ix_event_issuer_date", "ix_event_accepted_trades"} <= indexes()
    assert versions() == stepped_down(before, "0028_event_accepted_trades")
    command.upgrade(config, "heads")
    assert GROUP_INDEXES <= indexes() and versions() == before
