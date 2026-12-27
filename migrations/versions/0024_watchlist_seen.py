"""Remember when each watched code's company page was last read.

``watchlist_item.seen_at`` is the time a company page last read its data; news of the
code after it is new. Each code starts from the one acknowledgement time the home page
kept for the whole list (``user_preferences.values.watchlist.acknowledged_at``), or
empty when there was none: news then starts when the code was added. The table holds at
most 500 rows, so the fill is one statement. Downgrade drops the column; the saved
acknowledgement time stays in the preferences.
"""
import sqlalchemy as sa
from alembic import op

revision = "0024_watchlist_seen"
down_revision = "0023_user_stopped_indexes"
branch_labels = None
depends_on = None


def fill(connection):
    """Every code starts from the list's acknowledgement time, if there is one."""
    connection.execute(sa.text("""
        UPDATE watchlist_item SET seen_at = (
            SELECT (values -> 'watchlist' ->> 'acknowledged_at')::timestamptz
            FROM user_preferences WHERE id = 1)"""))


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("watchlist_item", sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True))
    fill(op.get_bind())


def downgrade():
    op.drop_column("watchlist_item", "seen_at")
