"""The plans of the statements a call runs on one table, as a prepared statement gets them.

The driver prepares a statement it runs often, and the server may then plan it once for
any values (a generic plan). A partial index applies to such a plan only when the query
writes the index's condition as the same literal; a bound value is unknown there, and
the read falls back to every row of its key range. ``generic_plans`` runs ``call``, keeps
the ORM statements that read ``table`` and returns each one's generic plan, sequential
scans off so that a small test table still shows which index the read can use.
"""
from iirp.db import session
from sqlalchemy import event, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session


def statements(call, table):
    """The ORM statements ``call`` runs whose FROM names ``table``."""
    found = []

    def keep(state):
        if state.is_select and f"FROM {table}" in str(state.statement):
            found.append(state.statement)

    event.listen(Session, "do_orm_execute", keep)
    try:
        call()
    finally:
        event.remove(Session, "do_orm_execute", keep)
    return found


def generic_plan(statement):
    compiled = statement.compile(dialect=postgresql.dialect(paramstyle="numeric_dollar"))
    expanded = compiled.construct_expanded_state()
    values = ", ".join(f"'{value}'" for value in expanded.positional_parameters)
    arguments = f"({values})" if values else ""
    with session() as s, s.begin():
        s.execute(text("SET LOCAL plan_cache_mode = force_generic_plan"))
        s.execute(text("SET LOCAL enable_seqscan = off"))
        connection = s.connection()
        connection.exec_driver_sql("PREPARE probe AS " + expanded.statement)
        plan = "\n".join(connection.exec_driver_sql(f"EXPLAIN EXECUTE probe{arguments}")
                         .scalars())
        connection.exec_driver_sql("DEALLOCATE probe")
    return plan


def generic_plans(call, table):
    found = statements(call, table)
    assert found, f"no statement read {table}"
    return [generic_plan(statement) for statement in found]
