"""Keep earnings source metadata and timestamped Yahoo expectations locally.

This revision first followed 0015. Revisions 0009–0015 and 0017 made or repaired the tables of
an optional feature, which now makes them on a branch of its own, so this revision follows 0008
and 0018 follows it; ``0055_event_owner_index`` keeps the one public index among them. That was
a one-time change to released revisions: databases that ran them keep their recorded heads, and
every later change is again a new revision.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0016_earnings_sources"
down_revision = "0008_feed_group_issuer"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("earnings_source",
        sa.Column("symbol", sa.String(20), primary_key=True),
        sa.Column("provider", sa.String(16), primary_key=True),
        sa.Column("key", sa.String(256), primary_key=True),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.Column("source_hash", sa.String(64), sa.ForeignKey("source_object.sha256")),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False))


def downgrade():
    op.drop_table("earnings_source")
