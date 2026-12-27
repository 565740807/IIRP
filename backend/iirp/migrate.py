"""Alembic with the revisions of every installed feature.

Use it in place of ``python -m alembic``, for example
``python -m iirp.migrate upgrade heads``: a feature keeps its revisions on its
own branch, so the database has one head per installed branch.

A downgrade that does not say what it undoes is refused before anything changes, naming the
revisions it would undo: a relative target (``<branch>@-1``) undoes one more revision each time it
runs, and an old public revision takes the optional branches above it along, each with its tables
and their rows. ``-x undo=<those revisions>`` runs it; run again, it would undo others and is
refused.
"""

import sys

from alembic import command
from alembic.config import CommandLine
from alembic.util import CommandError

from iirp.db import engine, set_process_label
from iirp.extensions import alembic_config


def undone(config, destination):
    """The revisions a downgrade to ``destination`` undoes now, newest first."""
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(config)
    with engine().connect() as connection:
        heads = MigrationContext.configure(connection).get_current_heads()
    return [step.revision for step in script._downgrade_revs(destination, heads)]


def unconfirmed(config, destination, given=()):
    """Why a downgrade must be confirmed first (``-x undo=``), or None: its target is relative or
    ``base``, or it undoes revisions of more than one branch, and ``given`` are not exactly the
    revisions it undoes."""
    revisions = undone(config, destination)
    names = [revision.revision for revision in revisions]
    branches = {tuple(sorted(revision.branch_labels)) for revision in revisions}
    relative = "@" in destination or destination[:1] in "+-" or destination == "base"
    if not names or not (relative or len(branches) > 1) or set(given) == set(names):
        return None
    return (f"Nothing was changed. A downgrade to {destination} would undo these revisions, with "
            f"the tables they made and their rows:\n  " + "\n  ".join(names)
            + "\nName the last revision to keep instead, or confirm exactly these:\n"
            f"  python -m iirp.migrate -x undo={','.join(names)} downgrade {destination}")


def confirmed(options):
    """The revisions ``-x undo=a,b`` names."""
    given = dict(item.partition("=")[::2] for item in options.x or ())
    return [name.strip() for name in given.get("undo", "").split(",") if name.strip()]


def main(argv=None):
    cli = CommandLine(prog="python -m iirp.migrate")
    options = cli.parser.parse_args(argv)
    if not hasattr(options, "cmd"):
        cli.parser.error("too few arguments")
    set_process_label("iirp:migrate")
    config = alembic_config(cmd_opts=options)
    if options.cmd[0] is command.downgrade:
        try:
            problem = unconfirmed(config, options.revision, confirmed(options))
        except CommandError as exc:
            problem = f"FAILED: {exc}"
        if problem:
            raise SystemExit(problem)
    cli.run_cmd(config, options)


if __name__ == "__main__":
    main(sys.argv[1:])
