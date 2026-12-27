"""Record issuers that a reorganization replaced with a new CIK.

``issuer_predecessor`` holds one row per predecessor issuer: its successor, the date the
successor took over and the evidence (``iirp.market.predecessors``). The table starts
empty and is filled the next time an SEC identity job reads SEC's ticker table.
Downgrade drops the table.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0034_issuer_predecessor"
down_revision = "0033_sparse_bar_splits"
branch_labels = None
depends_on = None


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "issuer_predecessor",
        sa.Column("predecessor_id", sa.String(10), sa.ForeignKey("issuer.id"), primary_key=True),
        sa.Column("successor_id", sa.String(10), sa.ForeignKey("issuer.id"), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("evidence", postgresql.JSONB(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_issuer_predecessor_successor_id", "issuer_predecessor",
                    ["successor_id"])


def downgrade():
    op.drop_table("issuer_predecessor")
