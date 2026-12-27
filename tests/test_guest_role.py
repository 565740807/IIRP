"""The guest entry's read-only database role (``iirp.dbroles``).

Disposable iirp_v1_test_* database; the role is created on the temporary test server and
dropped afterwards. Rows are synthetic.
"""

import asyncio
from types import SimpleNamespace

import psycopg
import pytest
from iirp import db, dbroles, extensions
from iirp.config import settings
from iirp.db import LABEL, engine, session
from iirp.models import Base, FeedSession, Preferences
from psycopg import errors, sql
from sqlalchemy import Column, Integer, Table, create_engine, text
from sqlalchemy.engine import make_url

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database

# The guest database role is server-wide: files that use it run one after another.
pytestmark = pytest.mark.xdist_group("guest_role")

__all__ = ["lifecycle_database", "clean_lifecycle"]
PASSWORD = "synthetic-guest-password"


def drop_guest_role():
    """The role is the test server's, not the database's: drop it with what it holds."""
    with engine().connect() as connection:
        if connection.scalar(text("SELECT to_regrole(:role) IS NOT NULL"), {"role": dbroles.ROLE}):
            connection.execute(text(f"DROP OWNED BY {dbroles.ROLE}"))
            connection.execute(text(f"DROP ROLE {dbroles.ROLE}"))
        connection.commit()


@pytest.fixture(scope="module", autouse=True)
def guest_role(lifecycle_database):
    yield
    drop_guest_role()


@pytest.fixture
def opened():
    return dbroles.ensure(PASSWORD)


def guest_url():
    return make_url(settings().database_url).set(username=dbroles.ROLE, password=PASSWORD)


def connect():
    url = guest_url()
    return psycopg.connect(host=url.host, port=url.port, dbname=url.database, user=url.username,
                           password=PASSWORD, connect_timeout=3)


def refused(statement, error, read_write=False):
    with connect() as connection:
        if read_write:
            connection.execute("SET TRANSACTION READ WRITE")
        with pytest.raises(error):
            connection.execute(statement)


def held():
    """Everything that decides what the role may do, apart from its password's salt."""
    with engine().connect() as connection:
        return [connection.execute(text(query), {"role": dbroles.ROLE}).all() for query in (
            "SELECT rolcanlogin, rolsuper, rolinherit, rolcreaterole, rolcreatedb, rolreplication,"
            " rolbypassrls, rolconnlimit, rolconfig FROM pg_roles WHERE rolname = :role",
            "SELECT n.nspname, c.relname, a.privilege_type FROM pg_class c"
            " JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a"
            " WHERE a.grantee = to_regrole(:role) ORDER BY 1, 2, 3",
            "SELECT n.nspname, a.privilege_type FROM pg_namespace n, aclexplode(n.nspacl) a"
            " WHERE a.grantee = to_regrole(:role) ORDER BY 1, 2",
            "SELECT roleid::regrole::text FROM pg_auth_members WHERE member = to_regrole(:role)",
            "SELECT pg_get_viewdef('guest.preferences'::regclass)",
        )]


def save_preferences(values):
    with session() as s, s.begin():
        row = s.get(Preferences, 1)
        if row is None:
            s.add(Preferences(id=1, values=values, version=1))
        else:
            row.values = values


def test_the_guest_cannot_write_jobs(opened):
    insert = "INSERT INTO job (id, kind, title) VALUES ('g', 'x', 'x')"
    refused(insert, errors.ReadOnlySqlTransaction)
    refused(insert, errors.InsufficientPrivilege, read_write=True)


def test_transactions_are_read_only_by_default(opened):
    with connect() as connection:
        assert connection.execute("SHOW default_transaction_read_only").fetchone() == ("on",)


def test_private_and_unmodeled_tables_are_not_read(opened):
    refused("SELECT * FROM user_preferences", errors.InsufficientPrivilege)
    # Which codes the owner watches, or read lately: a public read that still reaches it fails.
    for table in ("watchlist_item", "price_cache", "price_cache_bar"):
        refused(f"SELECT * FROM {table}", errors.InsufficientPrivilege)
    with connect() as connection:
        assert connection.execute("SELECT count(*) FROM guest_price_cache").fetchone() == (0,)
    for name in sorted(extensions.guest_private_tables())[:3]:
        # An installed feature that has not declared its private tables keeps them all.
        refused(sql.SQL("SELECT 1 FROM {}").format(sql.Identifier(name)),
                errors.InsufficientPrivilege)
    with connect() as connection:
        assert connection.execute("SELECT count(*) FROM security").fetchone() == (0,)
        # Readiness compares the migration revisions.
        assert connection.execute("SELECT count(*) FROM alembic_version").fetchone()[0] >= 1


def test_preferences_view_keeps_only_whitelisted_sections(opened, monkeypatch):
    save_preferences({"supplement": {"dividends": False}, "display": {"colors": "cn"},
                      "sec_contact": {"name": "Synthetic", "email": "synthetic@example.com"},
                      "history_months": 6})
    with connect() as connection:
        cursor = connection.execute("SELECT * FROM guest.preferences")
        assert [column.name for column in cursor.description] == [
            column.name for column in Preferences.__table__.columns]
        row = dict(zip([column.name for column in cursor.description], cursor.fetchone()))
    assert row["values"] == {"supplement": {"dividends": False}} and row["id"] == 1
    # A feature's section joins the whitelist at the next run, which replaces the view.
    feature = SimpleNamespace(__name__="iirp.synthetic.extension",
                              GUEST_PREFERENCE_SECTIONS=("display",))
    monkeypatch.setattr(extensions, "installed", lambda: (feature,))
    dbroles.ensure(PASSWORD)
    with connect() as connection:
        values = connection.execute("SELECT \"values\" FROM guest.preferences").fetchone()[0]
    assert values == {"supplement": {"dividends": False}, "display": {"colors": "cn"}}


def test_the_guest_saves_reading_sessions_and_nothing_else(opened):
    with connect() as connection:
        connection.execute("SET TRANSACTION READ WRITE")
        connection.execute("INSERT INTO feed_session (id, revision_ids, filters, expires_at)"
                           " VALUES ('guest-session', '[]', '{}', now())")
        # A company or person history completes its session's filters after saving it.
        connection.execute("UPDATE feed_session SET filters = '{\"kind\": \"all\"}'"
                           " WHERE id = 'guest-session'")
    with session() as s:
        assert s.get(FeedSession, "guest-session").filters == {"kind": "all"}
    refused("DELETE FROM feed_session", errors.InsufficientPrivilege, read_write=True)
    refused("UPDATE security SET name = name", errors.InsufficientPrivilege, read_write=True)
    refused("UPDATE feed_session SET filters = '{}'", errors.ReadOnlySqlTransaction)


def test_a_second_run_changes_nothing_and_drift_is_taken_back(opened):
    before = held()
    assert dbroles.ensure(PASSWORD)["changed"] == 0
    assert held() == before
    with engine().connect() as connection:
        connection.execute(text(f"GRANT UPDATE ON job TO {dbroles.ROLE}"))
        connection.execute(text(f"GRANT pg_read_all_data TO {dbroles.ROLE}"))
        connection.execute(text(
            f"ALTER ROLE {dbroles.ROLE} SET default_transaction_read_only = off"))
        connection.commit()
    assert dbroles.ensure(PASSWORD)["changed"] == 1
    assert held() == before


def test_a_new_modeled_table_becomes_readable(opened):
    table = Table("guest_probe", Base.metadata, Column("id", Integer, primary_key=True))
    try:
        with engine().begin() as connection:
            connection.execute(text("CREATE TABLE guest_probe (id integer PRIMARY KEY)"))
            connection.execute(text("CREATE TABLE guest_probe_unmodeled (id integer)"))
        dbroles.ensure(PASSWORD)
        with connect() as connection:
            assert connection.execute("SELECT count(*) FROM guest_probe").fetchone() == (0,)
        # A table no model declares stays out.
        refused("SELECT * FROM guest_probe_unmodeled", errors.InsufficientPrivilege)
    finally:
        Base.metadata.remove(table)
        with engine().begin() as connection:
            connection.execute(text("DROP TABLE IF EXISTS guest_probe, guest_probe_unmodeled"))


def test_declared_private_tables_are_taken_back(opened, monkeypatch):
    feature = SimpleNamespace(__name__="iirp.synthetic.extension",
                              GUEST_PRIVATE_TABLES=("security",))
    monkeypatch.setattr(extensions, "installed", lambda: (feature,))
    dbroles.ensure(PASSWORD)
    refused("SELECT * FROM security", errors.InsufficientPrivilege)
    monkeypatch.undo()
    dbroles.ensure(PASSWORD)
    with connect() as connection:
        assert connection.execute("SELECT count(*) FROM security").fetchone() == (0,)


def test_without_the_password_the_role_cannot_log_in(opened):
    assert dbroles.ensure("") == {"login": False}
    with pytest.raises(psycopg.OperationalError):
        connect()
    assert dbroles.ensure(PASSWORD)["login"]
    connect().close()


def test_the_command_prints_no_password(opened, monkeypatch, capsys):
    monkeypatch.setattr(settings(), "guest_db_password", PASSWORD)
    dbroles.main(["ensure"])
    out = capsys.readouterr().out
    assert "login" in out and PASSWORD not in out


def test_a_guest_process_refuses_the_owners_role(opened, monkeypatch):
    from iirp.api import app as module

    with engine().connect() as connection:
        assert dbroles.connection_problems(connection) == [
            "inserts into job", "transactions are not read-only by default",
            "reads user_preferences", "reads watchlist_item"]
    guest_engine = create_engine(guest_url())
    try:
        with guest_engine.connect() as connection:
            assert dbroles.connection_problems(connection) == []
    finally:
        guest_engine.dispose()

    monkeypatch.setattr(settings(), "guest", True)
    monkeypatch.setattr(db, "_process_label", db._process_label)
    served = []

    async def start():
        async with module.lifespan(module.app):
            served.append(True)
    with pytest.raises(RuntimeError):
        asyncio.run(start())
    assert served == []


def test_a_guest_process_refuses_a_role_that_reads_the_watchlist(opened):
    with engine().begin() as connection:
        connection.execute(text(f"GRANT SELECT ON watchlist_item TO {dbroles.ROLE}"))
    guest_engine = create_engine(guest_url())
    try:
        with guest_engine.connect() as connection:
            assert dbroles.connection_problems(connection) == ["reads watchlist_item"]
    finally:
        guest_engine.dispose()
    # The next start takes the grant back.
    assert dbroles.ensure(PASSWORD)["changed"] == 1
    refused("SELECT * FROM watchlist_item", errors.InsufficientPrivilege)


@pytest.mark.parametrize("guest", [False, True])
def test_guest_sessions_carry_their_own_name(monkeypatch, guest):
    from iirp.api.app import label_route

    monkeypatch.setattr(settings(), "guest", guest)
    request = SimpleNamespace(scope={"route": SimpleNamespace(path_format="/api/v1/home")})

    async def label():
        await label_route(request)
        return LABEL.get()
    assert asyncio.run(label()) == f"iirp:{'guest' if guest else 'web'}:/api/v1/home"

