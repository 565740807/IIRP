"""``python -m iirp.migrate downgrade`` undoes only revisions it was told to undo.

Uses a disposable iirp_v1_test_* database.
"""

import pytest
from iirp import migrate
from iirp.db import engine
from iirp.extensions import alembic_config, migration_heads
from sqlalchemy import text

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401


def recorded():
    with engine().connect() as connection:
        return set(connection.scalars(text("SELECT version_num FROM alembic_version")))


def public_head():
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(alembic_config())
    head = next(name for name in migration_heads() if not script.get_revision(name).branch_labels)
    return head, script.get_revision(head).down_revision


def test_a_relative_downgrade_runs_only_with_the_revisions_it_undoes():
    head, before = public_head()
    target = f"{head}@-1"
    with pytest.raises(SystemExit, match=f"(?s)would undo.*{head}.*-x undo={head} "
                       f"downgrade {target}"):
        migrate.main(["downgrade", target])
    with pytest.raises(SystemExit, match="Nothing was changed"):
        migrate.main(["-x", f"undo={before}", "downgrade", target])
    assert recorded() == migration_heads()
    try:
        migrate.main(["-x", f"undo={head}", "downgrade", target])
        assert before in recorded() and head not in recorded()
        # Run again, it would undo the revision before: refused.
        with pytest.raises(SystemExit):
            migrate.main(["-x", f"undo={head}", "downgrade", target])
        assert before in recorded()
    finally:
        migrate.main(["upgrade", "heads"])
    assert recorded() == migration_heads()


def test_a_downgrade_to_a_named_revision_of_its_own_branch_needs_no_confirmation():
    head, before = public_head()
    try:
        migrate.main(["downgrade", before])
        migrate.main(["downgrade", before])  # nothing left to undo
        assert before in recorded() and head not in recorded()
    finally:
        migrate.main(["upgrade", "heads"])


def test_base_is_refused_and_an_unknown_revision_is_named():
    with pytest.raises(SystemExit, match="Nothing was changed"):
        migrate.main(["downgrade", "base"])
    with pytest.raises(SystemExit, match="no_such_revision"):
        migrate.main(["downgrade", "no_such_revision"])
    assert recorded() == migration_heads()
