"""Index current open-market trades by acceptance time, with their filers.

Reads of a few filers' recent purchases and sales took the GIN index on ``owner_ids``
alone when its row estimate was low, and then visited every row those filers ever
filed; on a cold cache that took seconds. This partial index holds current
non-derivative purchases and sales by ``accepted_at`` and carries ``id`` and
``owner_ids``, so a window of acceptance times is one index range, the filers are
checked in the index and only their rows of the window are read from the table.
Building it locks ``transaction_event`` against writes (not reads) for the build.
Downgrade drops it.
"""
import sqlalchemy as sa
from alembic import op

revision = "0028_event_accepted_trades"
down_revision = "0027_index_announcement"
branch_labels = None
depends_on = None

TRADE_ROWS = "status = 'CURRENT' AND transaction_code IN ('P', 'S') AND (data ->> 'table') = 'I'"


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Building it reads the whole table, longer than the application's statement timeout.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.create_index("ix_event_accepted_trades", "transaction_event", ["accepted_at"],
                    postgresql_include=["id", "owner_ids"], postgresql_where=sa.text(TRADE_ROWS))


def downgrade():
    # Wait long enough for an autovacuum of the table to be canceled (deadlock_timeout).
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index("ix_event_accepted_trades", table_name="transaction_event")
