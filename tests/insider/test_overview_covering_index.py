"""``0004_overview_covering_index`` commits its changes before it is recorded (VACUUM cannot run in
a transaction), so an upgrade stopped after that finds them made: the next one goes on.

Uses a disposable iirp_v1_test_* database.
"""

import os
import uuid

import pytest
from alembic import command
from iirp.db import engine
from iirp.extensions import alembic_config
from psycopg import sql
from sqlalchemy import text
from sqlalchemy.engine import make_url

from tests.databases import DATABASE, drop_database, selected_database, server_admin

REVISION, BEFORE = "0004_overview_covering_index", "0003_insider_overview"
MADE = ("SELECT (SELECT string_agg(attname || ' ' || attgenerated::text, ',' ORDER BY attname)"
        " FROM pg_attribute WHERE attrelid = 'transaction_event'::regclass"
        " AND attname IN ('filing_ticker', 'shares_after')),"
        " pg_get_indexdef('ix_event_overview'::regclass),"
        " (SELECT count(*) FROM pg_statistic_ext WHERE stxname IN ('st_event_table',"
        " 'st_event_currency')), (SELECT string_agg(version_num, ',') FROM alembic_version)")


@pytest.fixture
def empty_database():
    url, name = make_url(os.environ[DATABASE]), "iirp_v1_test_first_" + uuid.uuid4().hex[:8]
    with server_admin(url) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            with selected_database(url, name):
                yield
        finally:
            drop_database(admin, name)


def made():
    with engine().connect() as connection:
        return tuple(connection.execute(text(MADE)).one())


def test_a_first_start_stopped_after_the_early_commit_goes_on(empty_database):
    command.upgrade(alembic_config(), REVISION)
    whole = made()
    assert whole[2:] == (2, REVISION)
    with engine().begin() as connection:
        connection.execute(text(f"UPDATE alembic_version SET version_num = '{BEFORE}'"))
    command.upgrade(alembic_config(), REVISION)
    assert made() == whole
