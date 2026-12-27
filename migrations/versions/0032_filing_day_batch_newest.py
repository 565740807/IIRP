"""Index the day's filings and the newest demand of a kind.

Status reads that pages poll every few seconds, and the SEC planner on each round, counted or
listed one filing day with ``visible AND filing_date = :day`` (or a short date range). With no
index on ``filing_date`` each read was a parallel scan of the whole ``filing`` table, whose size
grows with every filing kept; the partial ``ix_filing_visible_date`` holds the visible filings by
date, so a day is one index range. ``accepted_at`` is not a substitute: a filing accepted after
the SEC's 17:30 cut-off carries the next business day's filing date.

The newest demand of a kind (the latest SEC demand, a history round) and the newest long-term
price update were found by reading every ``batch`` row and sorting. ``ix_batch_kind_created``
answers the first and the partial ``ix_batch_long_prices`` the second with one index entry. The
update queued or running now is looked up on every status poll; ``ix_batch_long_prices_open``
holds only unfinished updates (none or one), so the lookup does not walk the finished ones.

Building them locks the two tables against writes (not reads) for the build. Downgrade drops
them.
"""
import sqlalchemy as sa
from alembic import op

revision = "0032_filing_day_batch_newest"
down_revision = "0034_issuer_predecessor"
branch_labels = None
depends_on = None

VISIBLE = "visible IS TRUE"
LONG_PRICES = "(params ->> 'long_prices') = 'true'"
OPEN_LONG_PRICES = (f"{LONG_PRICES} AND status IN ('QUEUED', 'RUNNING', 'PAUSE_REQUESTED',"
                    " 'PAUSED', 'CANCEL_REQUESTED', 'RETRY_WAIT')")


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Building them reads the whole table, longer than the application's statement timeout.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.create_index("ix_filing_visible_date", "filing", ["filing_date"],
                    postgresql_where=sa.text(VISIBLE))
    op.create_index("ix_batch_kind_created", "batch", ["kind", "created_at"])
    op.create_index("ix_batch_long_prices", "batch", ["created_at"],
                    postgresql_where=sa.text(LONG_PRICES))
    op.create_index("ix_batch_long_prices_open", "batch", ["created_at"],
                    postgresql_where=sa.text(OPEN_LONG_PRICES))


def downgrade():
    # Wait long enough for an autovacuum of the tables to be canceled (deadlock_timeout).
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index("ix_batch_long_prices_open", table_name="batch")
    op.drop_index("ix_batch_long_prices", table_name="batch")
    op.drop_index("ix_batch_kind_created", table_name="batch")
    op.drop_index("ix_filing_visible_date", table_name="filing")
