"""Index each company's transaction rows by acceptance time.

Refreshing one company's feed group of an acceptance day read every row that company
ever filed and kept only the day's; for a company with thousands of rows that was
thousands of table pages inside the transaction that saves a new filing. A row's group
is its own ``accepted_at`` unless it carries an original acceptance time, so
``ix_event_issuer_accepted`` holds the day as one range of the company and the partial
``ix_event_issuer_regrouped`` holds the few rows with an original acceptance time.
Building them locks ``transaction_event`` against writes (not reads) for the build.
Downgrade drops them.
"""
import sqlalchemy as sa
from alembic import op

revision = "0029_event_issuer_accepted"
down_revision = "0028_event_accepted_trades"
branch_labels = None
depends_on = None

REGROUPED_ROWS = "data ? 'original_accepted_at'"


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Building them reads the whole table, longer than the application's statement timeout.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.create_index("ix_event_issuer_accepted", "transaction_event", ["issuer_id", "accepted_at"])
    op.create_index("ix_event_issuer_regrouped", "transaction_event", ["issuer_id"],
                    postgresql_where=sa.text(REGROUPED_ROWS))


def downgrade():
    # Wait long enough for an autovacuum of the table to be canceled (deadlock_timeout).
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index("ix_event_issuer_regrouped", table_name="transaction_event")
    op.drop_index("ix_event_issuer_accepted", table_name="transaction_event")
