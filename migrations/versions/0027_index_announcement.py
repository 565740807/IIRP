"""Keep index change announcement dates pasted from checked AI answers.

``index_announcement`` holds, for one addition or removal of ``index_membership``, the day
it was announced, the session, the effective day the source gives and the source. A row
goes with its ``supplement_import`` and with its membership interval. Nothing in
``index_membership`` is changed. Downgrade drops the table.
"""
import sqlalchemy as sa
from alembic import op

revision = "0027_index_announcement"
down_revision = "0026_issuer_sec_tickers"
branch_labels = None
depends_on = None


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table("index_announcement",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("import_id", sa.String(36),
                  sa.ForeignKey("supplement_import.id", ondelete="CASCADE"), nullable=False),
        sa.Column("index_name", sa.String(16), nullable=False),
        sa.Column("ticker", sa.String(32), nullable=False),
        sa.Column("action", sa.String(8), nullable=False),
        sa.Column("membership_id", sa.String(36),
                  sa.ForeignKey("index_membership.id", ondelete="CASCADE"), nullable=False),
        sa.Column("announced_on", sa.Date(), nullable=False),
        sa.Column("announced_session", sa.String(16), nullable=False),
        sa.Column("effective_on", sa.Date(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("uncertain", sa.Boolean(), nullable=False),
        sa.Column("note", sa.Text()),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("index_name", "ticker", "action", "membership_id",
                            name="uq_index_announcement_change"))
    op.create_index("ix_index_announcement_import_id", "index_announcement", ["import_id"])
    op.create_index("ix_index_announcement_membership_id", "index_announcement",
                    ["membership_id"])


def downgrade():
    op.drop_table("index_announcement")
