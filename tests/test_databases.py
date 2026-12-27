"""Test databases copied from the run's template, and emptying them between tests."""

import os

from iirp.db import engine, session
from iirp.extensions import migration_heads
from iirp.models import Base, Issuer, Security
from sqlalchemy import text

from tests.databases import migrated_database
from tests.truncate import truncate_all

COUNTS = " UNION ALL ".join(
    f"SELECT '{table.name}' WHERE EXISTS (SELECT 1 FROM \"{table.name}\")"
    for table in Base.metadata.sorted_tables)


def scalars(statement):
    with engine().connect() as connection:
        return set(connection.scalars(text(statement)))


def test_each_database_is_a_migrated_copy_of_its_own_and_dropped_afterwards():
    before = os.environ["IIRP_DATABASE_URL"]
    with migrated_database("copies") as (_admin, first):
        assert engine().url.database == first
        assert scalars("SELECT version_num FROM alembic_version") == migration_heads()
        with engine().begin() as connection:
            connection.execute(text("INSERT INTO issuer (id, name) VALUES ('1', 'A')"))
        with migrated_database("copies") as (_admin, second):
            assert engine().url.database == second != first
            assert scalars("SELECT id FROM issuer") == set()
        assert scalars("SELECT id FROM issuer") == {"1"}
        assert second not in scalars("SELECT datname FROM pg_database")
    assert os.environ["IIRP_DATABASE_URL"] == before
    assert first not in scalars("SELECT datname FROM pg_database")


def test_truncating_leaves_every_table_as_new():
    sizes = ("SELECT relname FROM pg_class WHERE relkind = 'r' AND relnamespace = "
             "'public'::regnamespace AND relname <> 'alembic_version'"
             " AND (pg_relation_size(oid) > 0 OR reltuples >= 0)")
    with migrated_database("truncate"):
        truncate_all()
        assert scalars(COUNTS) == scalars(sizes) == set()
        # Rows with a reference; rows deleted again; statistics on a table without rows.
        with session() as s, s.begin():
            s.add(Issuer(id="1", name="A"))
            s.flush()
            s.add(Security(symbol="A", name="A", issuer_id="1", instrument="EQUITY",
                           currency="USD", exchange="NMS", calendar="XNYS", status="VERIFIED"))
            s.execute(text("INSERT INTO reporting_owner (id, name) VALUES ('1', 'A')"))
            s.execute(text("DELETE FROM reporting_owner"))
            s.execute(text("ANALYZE watchlist_item"))
        assert {"issuer", "security", "reporting_owner", "watchlist_item"} <= scalars(sizes)
        truncate_all()
        assert scalars(COUNTS) == scalars(sizes) == set()
