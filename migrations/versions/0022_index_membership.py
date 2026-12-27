"""Record index membership intervals, starting from the lists saved now.

Each current member of a saved list opens an interval on the day that list was
saved, which also becomes the first day the index's membership is known. Later
weekly lists open and close intervals. Downgrade drops the table and the column.
"""
import sqlalchemy as sa
from alembic import op

revision = "0022_index_membership"
down_revision = "0021_watchlist_position"
branch_labels = None
depends_on = None


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("index_constituent_state", sa.Column("membership_from", sa.Date()))
    op.create_table("index_membership",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("index_name", sa.String(16), nullable=False),
        sa.Column("ticker", sa.String(32), nullable=False),
        sa.Column("cik", sa.String(10)),
        sa.Column("joined_on", sa.Date(), nullable=False),
        sa.Column("removed_on", sa.Date()),
        sa.Column("source", sa.String(16), nullable=False),
        sa.CheckConstraint("removed_on IS NULL OR removed_on > joined_on",
                           name="ck_index_membership_dates"))
    op.create_index("ix_index_membership_ticker", "index_membership", ["ticker"])
    op.create_index("ux_index_membership_open", "index_membership", ["index_name", "ticker"],
                    unique=True, postgresql_where=sa.text("removed_on IS NULL"))
    op.execute("""
        UPDATE index_constituent_state
        SET membership_from = (updated_at AT TIME ZONE 'America/New_York')::date
        WHERE updated_at IS NOT NULL
    """)
    op.execute("""
        INSERT INTO index_membership (id, index_name, ticker, cik, joined_on, source)
        SELECT DISTINCT ON (c.index_name, upper(replace(trim(c.ticker), '.', '-')))
               gen_random_uuid()::text, c.index_name, upper(replace(trim(c.ticker), '.', '-')),
               c.cik, s.membership_from, 'observed'
        FROM index_constituent c
        JOIN index_constituent_state s ON s.index_name = c.index_name
        WHERE s.membership_from IS NOT NULL
        ORDER BY c.index_name, upper(replace(trim(c.ticker), '.', '-')), c.ticker
    """)


def downgrade():
    op.drop_table("index_membership")
    op.drop_column("index_constituent_state", "membership_from")
