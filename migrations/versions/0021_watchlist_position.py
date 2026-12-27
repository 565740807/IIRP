"""Keep the watched codes in an order the reader chooses.

``watchlist_item.position`` holds each code's place in the list. Existing codes keep
the order they were shown in: when they were added, the code breaking ties. The
table holds at most 500 rows, so the fill is one statement. Downgrade drops the
column; the list then shows in the order the codes were added.
"""
import sqlalchemy as sa
from alembic import op

revision = "0021_watchlist_position"
down_revision = "0020_job_retention"
branch_labels = None
depends_on = None


def fill(connection):
    """Number the codes 0, 1, 2 … by when they were added, then by code."""
    connection.execute(sa.text("""
        UPDATE watchlist_item AS item SET position = ordered.place
        FROM (SELECT ticker, row_number() OVER (ORDER BY added_at, ticker) - 1 AS place
              FROM watchlist_item) AS ordered
        WHERE item.ticker = ordered.ticker"""))


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("watchlist_item", sa.Column("position", sa.Integer(), nullable=False,
                                              server_default=sa.text("0")))
    fill(op.get_bind())


def downgrade():
    op.drop_column("watchlist_item", "position")
