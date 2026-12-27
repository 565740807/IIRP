"""Guests' watchlists and display settings, kept in their sandboxes (``iirp.guest``).

``guest_watchlist_item`` holds the codes a guest watches and ``guest_preferences`` their
``display`` and ``watchlist`` sections (no other section; at most 16 KB). Both belong to a
sandbox and go with it (``ON DELETE CASCADE``). Row-level security limits every role that is
not the tables' owner or a superuser (in practice the guest role) to the rows of a sandbox it
sees, which ``guest_sandbox``'s own policy limits to its principal's unexpired one; the
policies name no role.

New, empty tables: creating them locks no existing table beyond the key check's share lock
on ``guest_sandbox``, itself new and small. Downgrade drops them.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0049_guest_watchlist"
down_revision = "0048_guest_sandbox"
branch_labels = None
depends_on = None

TABLES = ("guest_watchlist_item", "guest_preferences")
OWN = "EXISTS (SELECT 1 FROM guest_sandbox g WHERE g.id = sandbox_id)"


def _sandbox(table):
    return sa.Column("sandbox_id", sa.String(36), sa.ForeignKey(
        "guest_sandbox.id", ondelete="CASCADE", name=f"fk_{table}_sandbox"), primary_key=True)


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "guest_watchlist_item",
        _sandbox("guest_watchlist_item"),
        sa.Column("ticker", sa.String(24), primary_key=True),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "guest_preferences",
        _sandbox("guest_preferences"),
        sa.Column("values", postgresql.JSONB(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint("jsonb_typeof(values) = 'object'"
                           " AND values - ARRAY['display', 'watchlist'] = '{}'::jsonb",
                           name="ck_guest_preferences_sections"),
        sa.CheckConstraint("octet_length(values::text) <= 16384",
                           name="ck_guest_preferences_size"),
    )
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY {table}_own ON {table} FOR ALL USING ({OWN})")


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in reversed(TABLES):
        op.drop_table(table)
