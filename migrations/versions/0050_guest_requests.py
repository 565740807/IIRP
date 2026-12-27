"""Guests' requests for work (``iirp.guest.requests``), and which batches a guest reads.

``guest_request`` holds what a guest asked the worker to do, ``guest_ref`` what the worker made
for it. Both belong to a sandbox and go with it (``ON DELETE CASCADE``), and row-level security
limits them as the other sandbox tables (migration ``0049_guest_watchlist``).

``batch`` gets row-level security as well: a role that is not its owner or a superuser (in
practice the guest role) sees automatic batches and those its own sandbox refers to, not the
owner's manual ones nor other guests'. The owner's role owns the table and is not limited; the
policy names no role and the table is not FORCEd.

The new tables are empty. ``ix_batch_guest`` indexes guests' batches (none yet) for the
cleanup: building it reads ``batch`` (about 13 thousand rows, 27 MB in December 2026) under a
SHARE lock. Enabling row-level security on ``batch`` changes only the catalog, under a brief
ACCESS EXCLUSIVE lock; each lock waits at most 5 s. Alembic runs pending migrations in one
transaction, so the locks last until the whole upgrade commits: no long migration should follow
this one in the same upgrade. Downgrade drops the policy, the
row-level security and the tables; guests' batches become automatic ones, which the batch
retention removes in time.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0050_guest_requests"
down_revision = "0049_guest_watchlist"
branch_labels = None
depends_on = None

TABLES = ("guest_request", "guest_ref")
OWN = "EXISTS (SELECT 1 FROM guest_sandbox g WHERE g.id = sandbox_id)"
OPEN = "status IN ('queued', 'running')"
BATCH = ("trigger = 'automatic' OR EXISTS (SELECT 1 FROM guest_ref r"
         " WHERE r.kind = 'batch' AND r.ref_id = batch.id)")


def _sandbox(table, **options):
    return sa.Column("sandbox_id", sa.String(36), sa.ForeignKey(
        "guest_sandbox.id", ondelete="CASCADE", name=f"fk_{table}_sandbox"), **options)


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "guest_request",
        sa.Column("id", sa.String(36), primary_key=True),
        _sandbox("guest_request", nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("request_key", sa.String(64), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(16), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("reply", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('queued', 'running', 'done', 'refused', 'failed')",
                           name="ck_guest_request_status"),
        sa.CheckConstraint("octet_length(payload::text) <= 65536",
                           name="ck_guest_request_payload"),
    )
    op.create_index("ix_guest_request_sandbox_id", "guest_request", ["sandbox_id"])
    op.create_index("ix_guest_request_open", "guest_request", ["created_at"],
                    postgresql_where=sa.text(OPEN))
    op.create_index("ix_guest_request_key", "guest_request",
                    ["sandbox_id", "kind", "request_key"], unique=True,
                    postgresql_where=sa.text(OPEN))
    op.create_table(
        "guest_ref",
        _sandbox("guest_ref", primary_key=True),
        sa.Column("kind", sa.String(16), primary_key=True),
        sa.Column("ref_id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
    )
    op.create_index("ix_guest_ref_ref", "guest_ref", ["kind", "ref_id"])
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY {table}_own ON {table} FOR ALL USING ({OWN})")
    # Reading batch for the index may take longer than the application's statement timeout.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.create_index("ix_batch_guest", "batch", ["created_at"],
                    postgresql_where=sa.text("trigger = 'guest'"))
    op.execute("ALTER TABLE batch ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY batch_guest ON batch FOR ALL USING ({BATCH})")


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP POLICY batch_guest ON batch")
    op.execute("ALTER TABLE batch DISABLE ROW LEVEL SECURITY")
    op.execute("UPDATE batch SET trigger = 'automatic' WHERE trigger = 'guest'")
    op.drop_index("ix_batch_guest", table_name="batch")
    for table in reversed(TABLES):
        op.drop_table(table)
