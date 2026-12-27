"""Guests' event sets, and which analyses a guest reads.

``guest_event_set`` holds the event lists a guest saves, as ``event_set`` holds the owner's. It
belongs to a sandbox and goes with it (``ON DELETE CASCADE``); row-level security limits it as
the other sandbox tables (migration ``0049_guest_watchlist``), and a set holds at most 500
events.

``analysis_request``, ``analysis_result`` and ``research_track`` get row-level security: a role
that is not their owner or a superuser (in practice the guest role) sees an analysis only when
it sees its batch, whose policy (migration ``0050_guest_requests``) shows automatic batches and
the guest's own; results and tracks follow their analysis. The owner's analyses, made in the
owner's batches, stay hidden from guests as they already were through the batch. The owner's
role owns the tables and is not limited; the policies name no role and the tables are not
FORCEd.

The new table is empty. Enabling row-level security changes only the catalog, under a brief
ACCESS EXCLUSIVE lock on each of the three tables (no rewrite, no scan); each lock waits at
most 5 s. Alembic runs pending migrations in one transaction, so the locks last until the
whole upgrade commits. Downgrade drops the policies, the row-level security and the table;
guests' event sets are disposable.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0054_guest_analysis"
down_revision = "0053_long_price_bar_provider"
branch_labels = None
depends_on = None

OWN = "EXISTS (SELECT 1 FROM guest_sandbox g WHERE g.id = sandbox_id)"
# Each table's policy: the row shows when the row it belongs to shows.
SECURED = {
    "analysis_request": "EXISTS (SELECT 1 FROM batch b WHERE b.id = batch_id)",
    "analysis_result": "EXISTS (SELECT 1 FROM analysis_request r WHERE r.id = analysis_id)",
    "research_track": "EXISTS (SELECT 1 FROM analysis_request r WHERE r.id = origin_id)",
}


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "guest_event_set",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("sandbox_id", sa.String(36), sa.ForeignKey(
            "guest_sandbox.id", ondelete="CASCADE", name="fk_guest_event_set_sandbox"),
            nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("events", postgresql.JSONB(), nullable=False),
        sa.Column("request_id", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("jsonb_array_length(events) <= 500",
                           name="ck_guest_event_set_events"),
    )
    op.create_index("ix_guest_event_set_sandbox_id", "guest_event_set", ["sandbox_id"])
    op.create_index("ix_guest_event_set_request", "guest_event_set",
                    ["sandbox_id", "request_id"], unique=True)
    op.execute("ALTER TABLE guest_event_set ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY guest_event_set_own ON guest_event_set FOR ALL USING ({OWN})")
    for table, condition in SECURED.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY {table}_guest ON {table} FOR ALL USING ({condition})")


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in reversed(SECURED):
        op.execute(f"DROP POLICY {table}_guest ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.drop_table("guest_event_set")
