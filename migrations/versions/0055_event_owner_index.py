"""Find a filer's transactions without reading every row: ``ix_event_owner_ids``.

The GIN index on ``transaction_event.owner_ids`` was made by revision 0011, whose tables moved
to an optional branch (see ``0016_earnings_sources``). Databases that ran 0011 have it and this
revision changes nothing there; it builds the index where it is missing.
"""
import sqlalchemy as sa
from alembic import op

revision = "0055_event_owner_index"
down_revision = "0054_guest_analysis"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    if op.get_bind().scalar(sa.text("SELECT to_regclass('public.ix_event_owner_ids')")) is not None:
        return
    # Building the index reads every transaction row.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.create_index("ix_event_owner_ids", "transaction_event", ["owner_ids"],
                    postgresql_using="gin")


def downgrade():
    op.drop_index("ix_event_owner_ids", table_name="transaction_event")
