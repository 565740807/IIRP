"""Migrations lift the statement timeout before indexing a table they did not create.

Migrations run on the application engine, whose statements time out after 5 s. An index
on an existing table reads the whole table, which on a full database takes longer, so the
migration raises the limit with ``SET LOCAL statement_timeout`` earlier in ``upgrade()``.
Tables the same migration creates are empty and need nothing.
"""

import ast
import re
from pathlib import Path

from iirp.extensions import version_locations

# Revisions that had already run on full databases when this check was added.
EXEMPT = {
    "0008_feed_group_issuer": "issuer and feed_group_current hold thousands of rows",
    "0020_job_retention": "job is a quarter of the size of transaction_event",
    "0023_user_stopped_indexes": "job and batch, a quarter of the size of transaction_event",
}
TIMEOUT = re.compile(r"\bSET\s+(LOCAL\s+)?statement_timeout\b", re.I)
CREATE_TABLE = re.compile(r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)", re.I)
CREATE_INDEX = re.compile(r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\b.*?\bON\s+(?:ONLY\s+)?(\w+)",
                          re.I | re.S)


def _op_call(node, name):
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == name and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "op")


def _tables(arg, loops, constants):
    """The table names an argument can take: a literal, or a loop over a module constant."""
    if isinstance(arg, ast.Constant):
        return [arg.value]
    for loop in loops:
        targets = loop.target.elts if isinstance(loop.target, ast.Tuple) else [loop.target]
        names = [t.id if isinstance(t, ast.Name) else None for t in targets]
        if isinstance(arg, ast.Name) and arg.id in names and isinstance(loop.iter, ast.Name):
            values = ast.literal_eval(constants[loop.iter.id])
            if isinstance(loop.target, ast.Tuple):
                return [value[names.index(arg.id)] for value in values]
            return list(values)
    return [None]


def _late_indexes(path):
    """Tables indexed in ``upgrade()`` before any statement timeout, not created there."""
    source = path.read_text()
    tree = ast.parse(source)
    constants = {target.id: node.value for node in tree.body if isinstance(node, ast.Assign)
                 for target in node.targets if isinstance(target, ast.Name)}
    upgrade = next(node for node in tree.body
                   if isinstance(node, ast.FunctionDef) and node.name == "upgrade")
    loops = [node for node in ast.walk(upgrade) if isinstance(node, ast.For)]
    calls = sorted((node for node in ast.walk(upgrade) if isinstance(node, ast.Call)),
                   key=lambda node: (node.lineno, node.col_offset))
    created, late, lifted = set(), [], False
    for call in calls:
        if _op_call(call, "execute"):
            sql = ast.get_source_segment(source, call)
            lifted = lifted or bool(TIMEOUT.search(sql))
            created.update(CREATE_TABLE.findall(sql))
            indexed = CREATE_INDEX.findall(sql)
        elif _op_call(call, "create_table"):
            created.update(_tables(call.args[0], loops, constants))
            continue
        elif _op_call(call, "create_index"):
            table = call.args[1] if len(call.args) > 1 else next(
                k.value for k in call.keywords if k.arg == "table_name")
            indexed = _tables(table, loops, constants)
        else:
            continue
        late += [table for table in indexed if table not in created and not lifted]
    return late


def _migrations():
    return sorted(path for location in version_locations()
                  for path in Path(location).glob("*.py") if path.name != "__init__.py")


def test_indexes_on_existing_tables_lift_the_statement_timeout():
    late = {path.stem: tables for path in _migrations() if (tables := _late_indexes(path))}
    assert {stem: tables for stem, tables in late.items() if stem not in EXEMPT} == {}
    assert sorted(set(EXEMPT) - set(late)) == []


def test_the_check_reads_indexes_on_existing_tables(tmp_path):
    migration = tmp_path / "x.py"
    migration.write_text(
        "from alembic import op\n"
        "TABLES = ('fresh',)\n"
        "def upgrade():\n"
        "    op.create_table('fresh')\n"
        "    for table in TABLES:\n"
        "        op.create_index('ix_fresh', table, ['a'])\n"
        "    op.execute('CREATE INDEX ix_old ON old (a)')\n"
        "    op.execute(\"SET LOCAL statement_timeout = '600s'\")\n"
        "    op.create_index('ix_big', 'big', ['a'])\n"
        "def downgrade():\n"
        "    op.create_index('ix_back', 'back', ['a'])\n")
    assert _late_indexes(migration) == ["old"]
