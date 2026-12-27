"""Test databases with every migration already run.

The migrations of the whole product run once per test run, into a template database; a test
database is a copy of it (``CREATE DATABASE ... TEMPLATE``), which holds exactly what running
them again would give. Parallel workers share the run's template: the first one that needs it
makes it while the others wait. ``tests/conftest.py`` names the template and drops it at the end.
"""

import os
import uuid
from contextlib import contextmanager

import psycopg
from alembic import command
from iirp.config import settings
from iirp.db import engine
from iirp.extensions import alembic_config
from psycopg import sql
from sqlalchemy.engine import make_url

DATABASE = "IIRP_DATABASE_URL"
TEMPLATE = "IIRP_TEST_TEMPLATE"
# The server-wide advisory lock held while the template is made ("iirp" in ASCII).
TEMPLATE_LOCK = 0x69697270


def server_admin(url):
    """An autocommit connection to the test server's ``postgres`` database."""
    return psycopg.connect(host=url.host, port=url.port, user=url.username,
                           password=url.password, dbname="postgres", autocommit=True)


def drop_database(admin, name):
    admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


@contextmanager
def selected_database(url, name):
    """The product's settings and engine use database ``name``; afterwards the previous one."""
    def forget():
        engine().dispose()
        engine.cache_clear()
        settings.cache_clear()

    previous = os.environ.get(DATABASE)
    forget()
    os.environ[DATABASE] = url.set(database=name).render_as_string(hide_password=False)
    try:
        yield
    finally:
        forget()
        if previous is None:
            os.environ.pop(DATABASE, None)
        else:
            os.environ[DATABASE] = previous


def template(admin, url):
    """The run's template database, made by the first caller. It gets its name only when every
    migration has run, so an interrupted attempt is never copied."""
    name = os.environ[TEMPLATE]
    admin.execute("SELECT pg_advisory_lock(%s)", (TEMPLATE_LOCK,))
    try:
        if not admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            unfinished = name + "_new"
            drop_database(admin, unfinished)
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(unfinished)))
            with selected_database(url, unfinished):
                command.upgrade(alembic_config(), "heads")
            admin.execute(sql.SQL("ALTER DATABASE {} RENAME TO {}").format(
                sql.Identifier(unfinished), sql.Identifier(name)))
    finally:
        admin.execute("SELECT pg_advisory_unlock(%s)", (TEMPLATE_LOCK,))
    return name


@contextmanager
def migrated_database(label):
    """A new ``iirp_v1_test_<label>_*`` database at the newest migrations, in use by the product
    until the block ends; then dropped. Gives an admin connection and the database's name."""
    url = make_url(settings().database_url)
    name = f"iirp_v1_test_{label}_{uuid.uuid4().hex[:10]}"
    with server_admin(url) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
            sql.Identifier(name), sql.Identifier(template(admin, url))))
        try:
            with selected_database(url, name):
                yield admin, name
        finally:
            drop_database(admin, name)
