"""Empty every table between tests.

The test engine keeps the product's short lock timeout, and a session of the
previous test (a thread or subprocess still finishing a statement) can hold a
lock a little longer than that. Retrying until those sessions let go keeps the
fixture independent of machine load without changing any timeout in the product.
"""

import time

from iirp.db import engine
from iirp.models import Base
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

LOCK_NOT_AVAILABLE = "55P03"


def used_tables(connection):
    """The product's tables holding anything a new database does not: allocated pages (rows,
    also deleted ones), or row statistics, which would change query plans."""
    names = [table.name for table in Base.metadata.sorted_tables]
    connection.execute(text("LOCK TABLE " + ",".join(f'"{name}"' for name in names)
                            + " IN ACCESS EXCLUSIVE MODE"))
    return connection.scalars(text(
        "SELECT relname FROM pg_class WHERE oid = ANY(CAST(CAST(:names AS text[]) AS regclass[]))"
        " AND (pg_relation_size(oid) > 0 OR reltuples >= 0)"),
        {"names": [f'"{name}"' for name in names]}).all()


def truncate_all(seconds=30):
    """Empty the tables an earlier test used. All of them are locked first, as emptying every
    table would, so an unfinished statement of that test cannot write after this returns; the
    untouched ones are already as TRUNCATE leaves them, and rewriting their files (hundreds,
    with the indexes) would take most of a short test's time."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            with engine().begin() as connection:
                if used := used_tables(connection):
                    connection.execute(text(
                        "TRUNCATE " + ",".join(f'"{name}"' for name in used) + " CASCADE"))
            return
        except OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) != LOCK_NOT_AVAILABLE or time.monotonic() >= deadline:
                raise
            time.sleep(0.1)
