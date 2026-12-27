"""Index the daily bars that record a split, and keep the bars' visibility map current.

A split is on about one bar in ten thousand, yet reading the splits of many stocks over
a quarter visited every bar of that quarter: thousands of table pages, beyond the
application's statement timeout when they are not cached. ``ix_long_price_bar_splits``
and ``ix_price_cache_bar_splits`` hold only the bars with a split, with the ratio, so
such a read touches a few index pages. Their condition is matched by readers that write
the same literal (``iirp.models.has_split``). Building them reads each table once and
locks it against writes (not reads) for the build.

The split and dividend indexes answer without the table only for pages a vacuum has
marked all-visible. ``long_price_bar`` is rewritten a series at a time, and with the
default thresholds it was vacuumed only after about 350,000 changed rows; a quarter of
its pages then needed a table read per dividend. A vacuum after 2% of the rows changed
or were added keeps that share small. Downgrade drops the indexes and restores the
default thresholds.
"""
import sqlalchemy as sa
from alembic import op

revision = "0033_sparse_bar_splits"
down_revision = "0030_overview_snapshot"
branch_labels = None
depends_on = None

TABLES = ("long_price_bar", "price_cache_bar")
VACUUM = ("autovacuum_vacuum_scale_factor", "autovacuum_vacuum_insert_scale_factor")


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Building them reads the whole table, longer than the application's statement timeout.
    op.execute("SET LOCAL statement_timeout = '600s'")
    for table in TABLES:
        op.create_index(f"ix_{table}_splits", table, ["cache_id", "session_date"],
                        postgresql_include=["splits"], postgresql_where=sa.text("splits > 0"))
    op.execute("ALTER TABLE long_price_bar SET ("
               + ", ".join(f"{name} = 0.02" for name in VACUUM) + ")")


def downgrade():
    # Wait long enough for an autovacuum of the table to be canceled (deadlock_timeout).
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"ALTER TABLE long_price_bar RESET ({', '.join(VACUUM)})")
    for table in TABLES:
        op.drop_index(f"ix_{table}_splits", table_name=table)
