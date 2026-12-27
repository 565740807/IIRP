"""Index open manual demands; keep each long-term series' first and last saved session.

The worker looks up the jobs that serve manual demand several times on each claim. A manual
demand stays served while it is open or settled with gaps (PARTIAL), and the lookup found those
through the index on ``status`` alone: automatic demands that settled with gaps also stay
PARTIAL, thousands of them and more each day, and every one was read to find a few manual ones.
The partial ``ix_batch_manual_open`` holds only open manual demands.

The long-term price status page counted every saved bar and took their first and last session,
and the sector pages took each fund's first session from all its bars. A series already keeps
its bar count in ``details.records``; it now keeps ``first_bar`` and ``last_bar`` beside it,
written with the count, and this fills them in for the series saved before.

The index build locks ``batch`` against writes (not reads) for the build; the fill reads every
bar once and updates each series row. Downgrade drops the index and the two keys.
"""
import sqlalchemy as sa
from alembic import op

revision = "0036_manual_demand_bar_range"
down_revision = "0035_company_read_indexes"
branch_labels = None
depends_on = None

OPEN_MANUAL = ("trigger = 'manual' AND requested_action IS NULL"
               " AND status IN ('QUEUED', 'RUNNING', 'RETRY_WAIT', 'PARTIAL')")


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Both read a whole table, longer than the application's statement timeout.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.create_index("ix_batch_manual_open", "batch", ["id"], postgresql_where=sa.text(OPEN_MANUAL))
    op.execute("""
        UPDATE long_price_series AS series
        SET details = series.details || jsonb_build_object(
            'records', bars.records, 'first_bar', bars.first_bar::text,
            'last_bar', bars.last_bar::text)
        FROM (SELECT cache_id, count(*) AS records, min(session_date) AS first_bar,
                     max(session_date) AS last_bar
              FROM long_price_bar GROUP BY cache_id) AS bars
        WHERE bars.cache_id = series.id""")


def downgrade():
    # Wait long enough for an autovacuum of the table to be canceled (deadlock_timeout).
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("UPDATE long_price_series SET details = details - 'first_bar' - 'last_bar'"
               " WHERE details ? 'first_bar' OR details ? 'last_bar'")
    op.drop_index("ix_batch_manual_open", table_name="batch")
