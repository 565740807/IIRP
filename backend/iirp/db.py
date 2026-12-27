import contextvars
import re
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import create_engine, event
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from iirp.config import settings

# Every session carries an application_name that says what is running on it, in the
# planner's ``iirp:<role>:<detail>`` form: ``iirp:web:<route template>`` for a request,
# ``iirp:job:<kind>`` for a job. pg_stat_activity, lock holders and server log lines
# then name the route or job behind a slow statement. Route templates carry no values.
LABEL = contextvars.ContextVar("iirp_db_label", default=None)
# What a process runs outside any labelled context, e.g. ``iirp:web`` or ``iirp:worker``.
_process_label = "iirp"
NAME_BYTES = 63  # PostgreSQL keeps NAMEDATALEN - 1 bytes.
# In a guest process (``iirp.guest``): whose sandbox the request's transactions may see, and
# whether its route saves (the guest role's transactions are read-only by default).
PRINCIPAL = contextvars.ContextVar("iirp_principal", default=None)
WRITABLE = contextvars.ContextVar("iirp_writable", default=False)
READ_ONLY = contextvars.ContextVar("iirp_read_only", default=False)
PRINCIPAL_FORM = re.compile(r"[0-9a-f]{32}")


def label():
    name = LABEL.get() or _process_label
    return name.encode()[:NAME_BYTES].decode(errors="ignore")


def set_process_label(name):
    global _process_label
    _process_label = name


@contextmanager
def labeled(name):
    """Sessions checked out inside this block run under ``name``."""
    token = LABEL.set(name)
    try:
        yield
    finally:
        LABEL.reset(token)


def _connect(_dialect, record, _args, params):
    # A new connection starts with its name: no statement needed.
    params["application_name"] = record.info["application_name"] = label()


def _checkout(dbapi_connection, record, _proxy):
    """Rename a pooled connection only when its name changes, at one statement each time."""
    name = label()
    if record.info.get("application_name") != name:
        _rename(dbapi_connection, name)
        record.info["application_name"] = name


def _rename(dbapi_connection, name):
    # Autocommit, as in the pool's own ping, keeps the setting out of the caller's
    # first transaction, whose rollback would otherwise undo it.
    autocommit = dbapi_connection.autocommit
    dbapi_connection.autocommit = True
    try:
        with dbapi_connection.cursor() as cursor:
            cursor.execute("SELECT set_config('application_name', %s, false)", (name,))
    finally:
        dbapi_connection.autocommit = autocommit


@lru_cache
def engine():
    created = create_engine(
        settings().database_url,
        pool_size=5,
        max_overflow=2,
        pool_pre_ping=True,
        connect_args={
            "connect_timeout": 3,
            "options": "-c timezone=UTC -c statement_timeout=5000 -c lock_timeout=500",
        },
    )
    event.listen(created, "do_connect", _connect)
    event.listen(created.pool, "checkout", _checkout)
    event.listen(created, "begin", begin_guest_transaction)
    event.listen(created, "handle_error", _count_timeout)
    return created


def begin_guest_transaction(connection):
    """Apply the request's access mode and guest sandbox to each new transaction.

    Row-level security shows the guest role only the sandbox ``iirp.principal`` names
    (migration ``0048_guest_sandbox``). Both settings end with the transaction, so a pooled
    connection carries nothing to the next request.
    """
    principal, writable = PRINCIPAL.get(), WRITABLE.get()
    statements = []
    if READ_ONLY.get():
        statements.append("SET TRANSACTION READ ONLY")
    elif writable:
        statements.append("SET TRANSACTION READ WRITE")
    if not principal and not statements:
        return
    if principal:
        if not PRINCIPAL_FORM.fullmatch(principal):
            raise ValueError("a guest principal is 32 lowercase hexadecimal digits")
        statements.append(f"SET LOCAL iirp.principal = '{principal}'")
    # Run through the connection, so a failure (a dropped connection) is handled like any
    # statement's: wrapped, the connection invalidated, answered 503. Without parameters the
    # statements go in one round trip.
    connection.exec_driver_sql("; ".join(statements),
                               execution_options={"no_parameters": True})


def _count_timeout(context):
    """Count lock and statement timeouts for the system health check (``iirp.incidents``).

    SQLSTATE 57014 also covers a cancel request; only the statement timeout is counted.
    """
    if READ_ONLY.get():
        return
    from iirp import incidents

    error = context.original_exception
    state = getattr(error, "sqlstate", None)
    if state == LOCK_TIMEOUT:
        incidents.record("lock_timeouts")
    elif state == "57014" and "statement timeout" in str(error):
        incidents.record("statement_timeouts")


def session() -> Session:
    return Session(engine(), expire_on_commit=False)


# A lock timeout is expected under contention and names its table well enough.
# Statement timeouts, serialization failures and deadlocks keep their traceback:
# the caller's position and the deadlock DETAIL locate the next slow query.
LOCK_TIMEOUT = "55P03"


def busy_statement(exc):
    """The verb and first table of a statement that hit the lock timeout, else None.

    The transaction rolled back as a whole and the same work runs again later,
    so callers log this one line instead of a traceback, e.g.
    ``55P03 SELECT request_scope``.
    """
    state = getattr(getattr(exc, "orig", None), "sqlstate", None)
    if not isinstance(exc, DBAPIError) or exc.connection_invalidated or state != LOCK_TIMEOUT:
        return None
    return statement_head(exc)


def statement_head(exc):
    """The SQLSTATE, verb and first table of a failed statement, without its values, e.g.
    ``57014 SELECT long_price_bar``; ``-`` stands for a part not known."""
    state = getattr(getattr(exc, "orig", None), "sqlstate", None) or "-"
    words = " ".join((getattr(exc, "statement", None) or "").split())
    verb = words.split(" ", 1)[0] or "-"
    table = re.search(r"\b(?:FROM|INTO|UPDATE)\s+(\w+)", words)
    return f"{state} {verb} {table.group(1) if table else '-'}"
