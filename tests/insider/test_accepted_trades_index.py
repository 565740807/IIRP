"""The accepted-time index of current open-market trades steps down and up on its own.

Uses a disposable iirp_v1_test_* database.
"""

from alembic import command
from iirp.db import engine, session
from iirp.extensions import alembic_config
from sqlalchemy import inspect, text

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401


def indexes():
    return {item["name"] for item in inspect(engine()).get_indexes("transaction_event")}


def versions():
    with session() as s:
        return set(s.scalars(text("SELECT version_num FROM alembic_version")))


def public_head(heads):
    """The public chain's head; optional modules' revisions start with a letter."""
    return {head for head in heads if head[0].isdigit()}


def stepped_down(heads, target):
    """The heads once the public chain steps down to ``target``: an optional module's head goes
    back past its revisions that depend on a public revision above ``target``."""
    from alembic.script import ScriptDirectory
    from alembic.util import to_tuple

    script = ScriptDirectory.from_config(alembic_config())
    kept = {item.revision for item in script.iterate_revisions(target, "base")}
    found = {target}
    for head in heads - public_head(heads):
        revision = script.get_revision(head)
        while set(to_tuple(revision.dependencies, default=())) - kept:
            revision = script.get_revision(revision.down_revision)
        found.add(revision.revision)
    return found


def test_the_migration_steps_down_and_up():
    config = alembic_config()
    before = versions()
    assert "ix_event_accepted_trades" in indexes()
    command.downgrade(config, "0027_index_announcement")
    assert "ix_event_accepted_trades" not in indexes()
    assert "ix_event_overview" in indexes()
    assert versions() == stepped_down(before, "0027_index_announcement")
    command.upgrade(config, "heads")
    assert {"ix_event_accepted_trades", "ix_event_owner_ids"} <= indexes()
    assert versions() == before
