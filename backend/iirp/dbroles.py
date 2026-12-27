"""The guest entry's read-only database role (``iirp.access``).

``python -m iirp.dbroles ensure`` runs in the owner's web start after the migrations. With
``IIRP_GUEST_DB_PASSWORD`` set (the guest entry is on) it makes ``iirp_guest`` a login role whose
transactions are read-only by default and that may:

- read every table the models declare, except private ones: ``user_preferences``,
  ``watchlist_item`` (the owner's watchlist), ``price_cache`` and ``price_cache_bar`` (the
  owner's 24-hour price caches), the ``sec_xbrl_*`` company facts (their companies include the
  watched ones), each feature's
  ``GUEST_PRIVATE_TABLES``, and every table of a feature that has not declared them
  (``iirp.extensions.guest_private_tables``); a table no model declares is not read either,
  except Alembic's revision table, which readiness reads;
- insert into and update ``feed_session``, the reading sessions a guest's Insider feed and
  company or person histories open (in a transaction they set to read-write; a history saves
  its session, then completes the row's filters);
- open a sandbox (insert into ``guest_sandbox``) and read, add, change and remove the rows of
  the sandbox tables (``SANDBOX_TABLES`` and each feature's ``GUEST_SANDBOX_TABLES``); add
  requests for work and read what the worker made for them (``REQUEST_TABLES``). Their
  row-level security limits all of it to the guest's own unexpired sandbox (``iirp.guest``);
  ``guest_usage`` is not read, and of ``batch`` only automatic ones and their own, of the
  analyses (``analysis_request``, ``analysis_result``, ``research_track``) only those of a
  batch it sees, and of each feature's ``GUEST_SECURED_TABLES`` only its own rows, which it
  may change as each one's ``writes`` says;
- read ``guest.preferences``: ``user_preferences`` with the same columns, its JSON keeping only
  the whitelisted top-level sections (``PREFERENCE_SECTIONS`` and each feature's
  ``GUEST_PREFERENCE_SECTIONS``); a section left out is absent, and readers use its default.

It holds nothing else: privileges it should not have are revoked, and roles it was made a
member of are taken away. Without the password the role, if any, becomes NOLOGIN.

Grants are not migrations: backups and restores leave privileges out
(``pg_dump --no-acl``), and each new table needs its grant, so every start applies them again.
Each run changes only what differs, so a second run changes nothing. A guest process checks its
own connection before serving (``refuse_writable_role``), with a probe of the sandboxes'
row-level security that it rolls back.
"""

import argparse
import hashlib
import logging
import secrets

from psycopg import sql
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from iirp.config import settings
from iirp.db import engine, labeled

log = logging.getLogger(__name__)

ROLE = "iirp_guest"
SCHEMA = "guest"
VIEW = "preferences"
# Pool size plus overflow is 7 (``iirp.db``); a few more for a restart's overlap.
CONNECTION_LIMIT = 10
# The public part of the declarations: the owner's settings row is read through the view only,
# and the owner's watchlist not at all (a guest's own is in their sandbox), nor the owner's
# 24-hour price caches (a guest's are ``guest_price_cache``), nor the SEC company facts kept for
# the covered companies, the watched ones among them (``iirp.models.sec_facts``): a read that
# still reaches them fails (42501) instead of telling a guest which codes the owner watches or
# read lately. Nor the owner's edited prompts (a guest reads the built-in ones), export
# manifests (written by no route) and event lists (a guest's own are ``guest_event_set``).
PRIVATE_TABLES = ("user_preferences", "guest_usage", "watchlist_item", "price_cache",
                  "price_cache_bar", "sec_xbrl_concept", "sec_xbrl_filing", "sec_xbrl_fact",
                  "sec_xbrl_issuer", "sec_xbrl_state", "prompt_template", "export_manifest",
                  "event_set")
# Which supplement data counts (``iirp.supplement.kinds``) is shared data, not a personal
# choice; ``guest_access`` is the owner's pause of guests' saving (``iirp.guest.owner``), which a
# guest process checks. Colors, the market strip, the watchlist and the SEC contact are the
# owner's own.
PREFERENCE_SECTIONS = ("supplement", "guest_access")
# Tables a guest may write, and how; it reads them too.
WRITABLE_TABLES = {"feed_session": ("INSERT", "UPDATE"), "guest_sandbox": ("INSERT",)}
# The public sandbox tables: a ``sandbox_id`` column referencing ``guest_sandbox`` with
# ``ON DELETE CASCADE``, and row-level security showing the rows of the guest's own sandbox.
SANDBOX_TABLES = ("guest_watchlist_item", "guest_preferences", "guest_event_set")
SANDBOX_PRIVILEGES = ("INSERT", "UPDATE", "DELETE")
# Sandbox tables a guest does not change freely: their requests for work, which only the worker
# changes, and what the worker made for them (``iirp.guest.requests``), which a guest only reads.
REQUEST_TABLES = {"guest_request": ("INSERT",), "guest_ref": ()}
# Shared tables whose row-level security hides the owner's rows from guests: each one's only
# policy, and words its condition holds (automatic and own batches; analyses, their results and
# tracks only as their batch or analysis shows).
SHARED_SECURED = {
    "batch": ("batch_guest", ("'automatic'", "guest_ref")),
    "analysis_request": ("analysis_request_guest", ("batch",)),
    "analysis_result": ("analysis_result_guest", ("analysis_request",)),
    "research_track": ("research_track_guest", ("analysis_request",)),
}
# Readiness compares it with the code's migration heads.
VERSION_TABLE = "alembic_version"
TABLE_KINDS = ("r", "p")
# What the startup check looks for writes on: tables, views (``guest.preferences`` is owned by
# the owner, so writing through it would write the owner's settings), materialized views and
# foreign tables, in every schema but the system's.
WRITABLE_KINDS = ("r", "p", "v", "m", "f")
# Serializes concurrent runs (two starts) on the cluster-wide role.
LOCK_KEY = 0x6775657374


def guest_tables():
    """``(readable, private)`` table names of the declared models."""
    from iirp.extensions import guest_private_tables, load_models
    from iirp.models import Base

    load_models()
    private = {*PRIVATE_TABLES, *guest_private_tables()}
    return {*Base.metadata.tables, VERSION_TABLE} - private, private


def secured_tables():
    """Shared table -> its only policy and words its condition holds: the public ones
    (``SHARED_SECURED``) and each feature's (``GUEST_SECURED_TABLES``)."""
    from iirp.extensions import guest_secured_tables

    return {**SHARED_SECURED, **{item.key: (item.policy, item.words)
                                 for item in guest_secured_tables()}}


def sandbox_tables():
    from iirp.extensions import guest_sandbox_tables

    return (*SANDBOX_TABLES, *guest_sandbox_tables())


def owned_tables():
    """Every table whose rows belong to a sandbox and go with it."""
    return (*sandbox_tables(), *REQUEST_TABLES)


def writable_tables():
    """Table -> what the role may do besides reading it."""
    from iirp.extensions import guest_secured_tables

    return {**WRITABLE_TABLES, **REQUEST_TABLES,
            **{item.key: item.writes for item in guest_secured_tables() if item.writes},
            **dict.fromkeys(sandbox_tables(), SANDBOX_PRIVILEGES)}


def preference_sections():
    from iirp.extensions import guest_preference_sections

    return tuple(sorted({*PREFERENCE_SECTIONS, *guest_preference_sections()}))


def view_definition(sections):
    """``guest.preferences``: the columns of ``user_preferences``, JSON cut to ``sections``."""
    from iirp.models import Preferences

    columns = []
    for column in Preferences.__table__.columns:
        name = sql.Identifier(column.name)
        if column.name == "values":
            columns.append(sql.SQL(
                "COALESCE((SELECT jsonb_object_agg(item.key, item.value)"
                " FROM jsonb_each(p.{name}) AS item WHERE item.key = ANY({sections})),"
                " '{{}}'::jsonb) AS {name}").format(
                    name=name, sections=sql.SQL("ARRAY[{}]::text[]").format(
                        sql.SQL(", ").join(map(sql.Literal, sections)))))
        else:
            columns.append(sql.SQL("p.{}").format(name))
    return sql.SQL("CREATE OR REPLACE VIEW {schema}.{view} AS SELECT {columns}"
                   " FROM public.{table} AS p").format(
        schema=sql.Identifier(SCHEMA), view=sql.Identifier(VIEW),
        columns=sql.SQL(", ").join(columns), table=sql.Identifier(Preferences.__tablename__))


def ensure(password=None):
    """Apply the role for the current database; ``password`` defaults to the setting.

    Returns a summary: ``{"login": False}`` when off, else the counts of readable and private
    tables and of privileges changed this run.
    """
    password = settings().guest_db_password if password is None else password
    with labeled("iirp:dbroles"), engine().begin() as connection:
        connection.execute(text("SET LOCAL lock_timeout = '5s'"))
        connection.execute(text("SET LOCAL statement_timeout = '60s'"))
        connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK_KEY})
        cursor = connection.connection.driver_connection.cursor()
        if not password:
            return _close(cursor)
        return _open(cursor, password)


def _close(cursor):
    cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,))
    if cursor.fetchone():
        cursor.execute(sql.SQL("ALTER ROLE {} NOLOGIN").format(sql.Identifier(ROLE)))
    return {"login": False}


def _open(cursor, password):
    role = sql.Identifier(ROLE)
    cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,))
    if not cursor.fetchone():
        cursor.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(role))
    cursor.execute(sql.SQL(
        "ALTER ROLE {} LOGIN PASSWORD {} CONNECTION LIMIT {} NOSUPERUSER NOCREATEDB"
        " NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS").format(
            role, sql.Literal(password), sql.Literal(CONNECTION_LIMIT)))
    cursor.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(role))
    cursor.execute("SELECT r.rolname FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.roleid"
                   " WHERE m.member = (SELECT oid FROM pg_roles WHERE rolname = %s)", (ROLE,))
    for (granted,) in cursor.fetchall():
        cursor.execute(sql.SQL("REVOKE {} FROM {}").format(sql.Identifier(granted), role))
    cursor.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
        sql.Identifier(cursor.connection.info.dbname), role))
    _preferences_view(cursor)
    for schema in ("public", SCHEMA):
        cursor.execute(sql.SQL("REVOKE CREATE ON SCHEMA {} FROM {}").format(
            sql.Identifier(schema), role))
        cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
            sql.Identifier(schema), role))
    readable, private = guest_tables()
    changed = _apply(cursor, _wanted(cursor, readable))
    return {"login": True, "readable": len(readable & _tables(cursor)), "private": len(private),
            "changed": changed}


def _preferences_view(cursor):
    """Replace the view only when its definition changed: replacing waits for its readers."""
    statement = view_definition(preference_sections()).as_string(cursor.connection)
    digest = hashlib.sha256(statement.encode()).hexdigest()
    cursor.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(SCHEMA)))
    cursor.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM PUBLIC").format(sql.Identifier(SCHEMA)))
    cursor.execute("SELECT obj_description(to_regclass(%s), 'pg_class')", (f"{SCHEMA}.{VIEW}",))
    if cursor.fetchone()[0] != digest:
        cursor.execute(statement)
        cursor.execute(sql.SQL("COMMENT ON VIEW {}.{} IS {}").format(
            sql.Identifier(SCHEMA), sql.Identifier(VIEW), sql.Literal(digest)))


def _tables(cursor):
    cursor.execute("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
                   " WHERE n.nspname = 'public' AND c.relkind = ANY(%s)", (list(TABLE_KINDS),))
    return {name for (name,) in cursor.fetchall()}


def _wanted(cursor, readable):
    """``(schema, relation, kind) -> privileges`` the role should hold.

    Sequences go with their table: read with a readable one (a standalone sequence, such as
    the feed's watermark, is read as well) and used with a writable one.
    """
    wanted = {("public", name, "r"): {"SELECT"} for name in readable & _tables(cursor)}
    writable = writable_tables()
    for name, privileges in writable.items():
        wanted[("public", name, "r")] = {"SELECT", *privileges}
    wanted[(SCHEMA, VIEW, "v")] = {"SELECT"}
    cursor.execute(
        "SELECT s.relname, t.relname FROM pg_class s"
        " JOIN pg_namespace n ON n.oid = s.relnamespace"
        " LEFT JOIN pg_depend d ON d.classid = 'pg_class'::regclass AND d.objid = s.oid"
        "  AND d.refclassid = 'pg_class'::regclass AND d.deptype IN ('a', 'i')"
        " LEFT JOIN pg_class t ON t.oid = d.refobjid"
        " WHERE n.nspname = 'public' AND s.relkind = 'S'")
    for sequence, table in cursor.fetchall():
        if table is None or table in readable:
            wanted[("public", sequence, "S")] = {"SELECT"}
        if table in writable:
            wanted[("public", sequence, "S")] = {"SELECT", "USAGE"}
    return wanted


def _held(cursor):
    cursor.execute(
        "SELECT n.nspname, c.relname, c.relkind, a.privilege_type FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) AS a"
        " WHERE a.grantee = (SELECT oid FROM pg_roles WHERE rolname = %s)", (ROLE,))
    held = {}
    for schema, name, kind, privilege in cursor.fetchall():
        held.setdefault((schema, name, "S" if kind == "S" else "v" if kind == "v" else "r"),
                        set()).add(privilege)
    return held


def _apply(cursor, wanted):
    held, changed = _held(cursor), 0
    for key in sorted({*wanted, *held}):
        schema, name, kind = key
        target = sql.SQL("{} {}.{}").format(sql.SQL("SEQUENCE" if kind == "S" else "TABLE"),
                                            sql.Identifier(schema), sql.Identifier(name))
        extra = sorted(held.get(key, set()) - wanted.get(key, set()))
        missing = sorted(wanted.get(key, set()) - held.get(key, set()))
        for verb, privileges, direction in (("REVOKE", extra, "FROM"), ("GRANT", missing, "TO")):
            if privileges:
                cursor.execute(sql.SQL("{} {} ON {} {} {}").format(
                    sql.SQL(verb), sql.SQL(", ").join(map(sql.SQL, privileges)), target,
                    sql.SQL(direction), sql.Identifier(ROLE)))
                changed += len(privileges)
    return changed


def connection_problems(connection):
    """What makes the current database role unfit for a guest process: it could write jobs,
    its transactions are not read-only by default, or it could read the owner's settings or
    watchlist."""
    can_write, read_only, can_read, can_watch = connection.execute(text(
        "SELECT has_table_privilege(current_user, 'public.job', 'INSERT'),"
        " current_setting('default_transaction_read_only'),"
        " has_table_privilege(current_user, 'public.user_preferences', 'SELECT'),"
        " has_table_privilege(current_user, 'public.watchlist_item', 'SELECT')")).one()
    return [problem for problem, found in (
        ("inserts into job", can_write), ("transactions are not read-only by default",
                                          read_only != "on"),
        ("reads user_preferences", can_read), ("reads watchlist_item", can_watch)) if found]


def sandbox_problems(connection):
    """What lets the role reach beyond a guest's own sandbox: a table it may write that is not
    declared writable, a sandbox table without row-level security, or a failed probe; and what
    keeps it from its sandbox tables: a privilege on one it lacks."""
    allowed = {f"public.{name}": privileges for name, privileges in writable_tables().items()}
    problems = [f"{privilege.lower()} on {name.removeprefix('public.')}"
                for name, privilege in connection.execute(text(
                    "SELECT n.nspname || '.' || c.relname, p.privilege FROM pg_class c"
                    " JOIN pg_namespace n ON n.oid = c.relnamespace CROSS JOIN"
                    " unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE']) AS p(privilege)"
                    " WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')"
                    " AND n.nspname NOT LIKE 'pg\\_%' AND c.relkind = ANY(:kinds)"
                    " AND has_table_privilege(current_user, c.oid, p.privilege) ORDER BY 1, 2"),
                    {"kinds": list(WRITABLE_KINDS)})
                if privilege not in allowed.get(name, ())]
    shared = secured_tables()
    secured = ("guest_sandbox", *owned_tables(), *shared)
    found = set(connection.scalars(text(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'public' AND c.relname = ANY(:names) AND c.relrowsecurity"
        " AND EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid)"),
        {"names": list(secured)}))
    problems += [f"no row-level security on {name}" for name in secured if name not in found]
    # A second permissive policy, or one wider than automatic and own batches (or than the
    # analyses of those), would show guests the owner's rows even with none to probe.
    for table, (policy, words) in shared.items():
        policies = connection.execute(text(
            "SELECT polname, pg_get_expr(polqual, polrelid) FROM pg_policy"
            " WHERE polrelid = to_regclass(:table)"), {"table": f"public.{table}"}).all()
        if [name for name, _ in policies] != [policy] or not all(
                word in (policies[0][1] or "") for word in words):
            problems.append(f"{table} policy shows more than guests' own rows")
    # A sandbox table the role cannot fully use would fail guests' saves.
    problems += [f"missing {privilege.lower()} on {name}" for name, privilege in connection.execute(
        text("SELECT t, p FROM unnest(CAST(:names AS text[])) AS t,"
             " unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE']) AS p"
             " WHERE CASE WHEN to_regclass('public.' || t) IS NULL THEN true"
             " ELSE NOT has_table_privilege(current_user, 'public.' || t, p) END ORDER BY 1, 2"),
        {"names": list(sandbox_tables())})]
    from iirp.extensions import guest_secured_tables

    problems += [f"missing {privilege.lower()} on {item.key}" for item in guest_secured_tables()
                 for privilege in item.writes if connection.scalar(text(
                     "SELECT to_regclass(:name) IS NULL"
                     " OR NOT has_table_privilege(current_user, to_regclass(:name), :privilege)"),
                     {"name": f"public.{item.key}", "privilege": privilege})]
    return problems + _probe(connection)


# Without RETURNING: returning a row also checks the read policy, which would hide a write
# policy that lets the row in.
OPEN = ("INSERT INTO guest_sandbox (id, principal, created_at, expires_at)"
        " VALUES (:id, :principal, now() - CAST(:age AS interval),"
        " now() - CAST(:age AS interval) + CAST(:life AS interval))")


WATCH = "INSERT INTO watchlist_item (ticker, added_at) VALUES ('IIRP-PROBE', now())"
GUEST_WATCH = ("INSERT INTO guest_watchlist_item (sandbox_id, ticker, added_at)"
               " VALUES (:sandbox, :ticker, now())")
# An analysis, result or track whose batch or analysis the guest does not see.
HIDDEN_ANALYSES = (
    "SELECT EXISTS (SELECT 1 FROM analysis_request r WHERE NOT EXISTS"
    " (SELECT 1 FROM batch b WHERE b.id = r.batch_id))"
    " OR EXISTS (SELECT 1 FROM analysis_result x WHERE NOT EXISTS"
    " (SELECT 1 FROM analysis_request r WHERE r.id = x.analysis_id))"
    " OR EXISTS (SELECT 1 FROM research_track t WHERE NOT EXISTS"
    " (SELECT 1 FROM analysis_request r WHERE r.id = t.origin_id))")
ASK = ("INSERT INTO guest_request (id, sandbox_id, kind, request_key, payload)"
       " VALUES (:id, :sandbox, 'probe', :id, '{}')")


def _probe(connection):
    """In a transaction it rolls back: guest A opens a sandbox, watches a code and asks for work
    in it; guest B sees none of it, cannot open a sandbox in A's name or watch a code in A's,
    and sees no analysis of a batch it does not see, nor a row of a feature's secured table
    that is not its own;
    nobody opens one that started hours ago or lasts longer than three hours, or writes the
    owner's watchlist."""
    a, b, opened = (secrets.token_hex(16) for _ in range(3))
    young = {"id": opened, "age": "0 minutes", "life": "3 hours"}
    # Each insert has its own id: on a role the probe finds unfit, earlier inserts succeed.
    old = {**young, "id": secrets.token_hex(16), "age": "4 hours"}
    long = {**young, "id": secrets.token_hex(16), "life": "4 hours"}
    problems = []

    def refused(problem, statement, params):
        try:
            with connection.begin_nested():
                connection.execute(text(statement), params)
        except DBAPIError as error:
            state = getattr(error.orig, "sqlstate", None)
            return [] if state == "42501" else [f"{problem} fails with {state}"]
        return [problem]

    connection.rollback()
    try:
        connection.exec_driver_sql("SET TRANSACTION READ WRITE")
        connection.execute(text("SELECT set_config('iirp.principal', :p, true)"), {"p": a})
        try:
            with connection.begin_nested():
                connection.execute(text(OPEN), {"principal": a, **young})
        except DBAPIError as error:
            return [f"cannot open a sandbox: {getattr(error.orig, 'sqlstate', None)}"]
        try:
            with connection.begin_nested():
                connection.execute(text(GUEST_WATCH), {"sandbox": opened, "ticker": "IIRP-A"})
        except DBAPIError as error:
            return [f"cannot watch a code in its sandbox: {getattr(error.orig, 'sqlstate', None)}"]
        asked = secrets.token_hex(16)
        try:
            with connection.begin_nested():
                connection.execute(text(ASK), {"id": asked, "sandbox": opened})
        except DBAPIError as error:
            return [f"cannot ask for work: {getattr(error.orig, 'sqlstate', None)}"]
        from iirp.extensions import guest_secured_tables

        # With a sandbox of its own, still not into rows that are not in it.
        for item in guest_secured_tables():
            for statement in item.refused:
                problems += refused(f"writes the owner's {item.key}", statement, {})
        connection.execute(text("SELECT set_config('iirp.principal', :p, true)"), {"p": b})
        if connection.scalar(text("SELECT count(*) FROM guest_sandbox WHERE id = :id"),
                             {"id": opened}):
            problems.append("reads another guest's sandbox")
        if connection.scalar(text("SELECT count(*) FROM guest_watchlist_item"
                                  " WHERE sandbox_id = :id"), {"id": opened}):
            problems.append("reads another guest's watchlist")
        if connection.scalar(text("SELECT count(*) FROM guest_request WHERE id = :id"),
                             {"id": asked}):
            problems.append("reads another guest's requests")
        if connection.scalar(text(
                "SELECT EXISTS (SELECT 1 FROM batch WHERE trigger <> 'automatic')")):
            problems.append("reads the owner's batches")
        if connection.scalar(text(HIDDEN_ANALYSES)):
            problems.append("reads the owner's analyses")
        problems += [f"reads the owner's {item.key}" for item in guest_secured_tables()
                     if connection.scalar(text(item.hidden))]
        problems += refused("watches a code in another guest's sandbox", GUEST_WATCH,
                            {"sandbox": opened, "ticker": "IIRP-B"})
        problems += refused("opens a sandbox in another guest's name", OPEN,
                            {"principal": a, **young, "id": b})
        problems += refused("opens a sandbox that started hours ago", OPEN,
                            {"principal": b, **old})
        problems += refused("opens a sandbox for more than three hours", OPEN,
                            {"principal": b, **long})
        problems += refused("writes watchlist_item", WATCH, {})
    finally:
        connection.rollback()
    return problems


def refuse_writable_role():
    """Stop a guest process that connects with more than the guest role's rights.

    Raised before the process serves: a database URL naming the owner's role, or a grant or
    policy that lets guests reach beyond their own sandbox, keeps the guest entry down instead
    of serving it.
    """
    with engine().connect() as connection:
        problems = connection_problems(connection) + sandbox_problems(connection)
    if problems:
        log.error("guest process refused to start: its database role %s", "; ".join(problems))
        raise RuntimeError("guest process connects with a writable database role")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m iirp.dbroles")
    parser.add_argument("action", choices=["ensure"])
    parser.parse_args(argv)
    summary = ensure()
    if summary["login"]:
        print(f"{ROLE}: login, {summary['readable']} tables readable, {summary['private']} private,"
              f" {summary['changed']} privileges changed", flush=True)
    else:
        print(f"{ROLE}: no login (guest entry off)", flush=True)


if __name__ == "__main__":
    main()
