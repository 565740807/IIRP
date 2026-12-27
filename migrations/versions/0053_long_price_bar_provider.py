"""Name the source of each daily bar a fallback source wrote.

``long_price_bar.provider`` is None for a series' own downloads and names the fallback
source (``"tiingo"``) of the bars it wrote. Guests read a series holding such bars as absent
for as long as one remains, whatever later updates do to the series' other bars. Adding the
nullable column rewrites nothing; the partial index holds only the named bars, and building
it reads the table once (377 MB, 2.6 million bars on a full database in December 2026) and
blocks its writes meanwhile, so it runs with the worker stopped. The column is analyzed at
the end, so the planner reads the named bars from the index.

Bars written before this revision carry no source. Every bar of a series whose Tiingo receipt
counts added bars (``details.tiingo.records_added``) is named Tiingo's: which of its bars came
from Tiingo was not kept, and naming them all keeps them from guests. Downgrade drops the
index and the column.
"""
import sqlalchemy as sa
from alembic import op

revision = "0053_long_price_bar_provider"
down_revision = "0052_sec_xbrl_facts"
branch_labels = None
depends_on = None


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("long_price_bar", sa.Column("provider", sa.String(16)))
    # The update and the index read the whole table: longer than the application's 5 s.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.execute(
        "UPDATE long_price_bar SET provider = 'tiingo' WHERE cache_id IN ("
        "SELECT id FROM long_price_series "
        "WHERE coalesce((details #>> '{tiingo,records_added}')::int, 0) > 0)")
    op.create_index("ix_long_price_bar_provider", "long_price_bar", ["cache_id", "session_date"],
                    postgresql_where=sa.text("provider IS NOT NULL"))
    # A new column has no statistics until the next analyze, which on this table comes rarely:
    # without them the planner reads every bar for "provider IS NOT NULL" instead of the index.
    op.execute("ANALYZE long_price_bar (provider)")


def downgrade():
    op.drop_index("ix_long_price_bar_provider", table_name="long_price_bar")
    op.drop_column("long_price_bar", "provider")
