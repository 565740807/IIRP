"""Keep watched companies' overview blocks read ahead.

``overview_snapshot`` holds, per company and block, the response the worker computed, the
inputs it depends on, when its data was read, when it expires and when its inputs were found
changed. It is a new, empty table; nothing else changes. Downgrade drops it.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0030_overview_snapshot"
down_revision = "0029_event_issuer_accepted"
branch_labels = None
depends_on = None


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table("overview_snapshot",
        sa.Column("issuer_id", sa.String(10), primary_key=True),
        sa.Column("block", sa.String(16), primary_key=True),
        sa.Column("ticker", sa.String(24), nullable=False),
        sa.Column("inputs", postgresql.JSONB(), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stale_at", sa.DateTime(timezone=True)))


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_table("overview_snapshot")
