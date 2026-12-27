"""Guests' sandboxes and their daily usage (``iirp.guest``).

``guest_sandbox`` holds one row per guest whose saved data is alive, at most three hours from
their first save. Its row-level security limits every role that is not the tables' owner or a
superuser (in practice the guest role; the policies name no role, so a restore onto a server
without it works) to the row of the principal its transaction names in ``iirp.principal``
(32 hexadecimal digits; an empty or malformed setting matches nothing), while that row has not
expired; a new row must name that principal, start now and end three
hours later. ``guest_sandbox_open_count`` tells the guest process how many unexpired sandboxes
there are, a count it may not read from the table. ``guest_usage`` counts each guest's
requests per day; row-level security without a policy keeps every row from other roles.

New, empty tables: creating them takes no lock on existing ones. Downgrade drops them.
"""
import sqlalchemy as sa
from alembic import op

revision = "0048_guest_sandbox"
down_revision = "0044_person_companies"
branch_labels = None
depends_on = None

# A principal is 32 hexadecimal digits. A pooled connection that once named one reads ''
# afterwards, not NULL: the policies require the form, not only equality.
NAMED = ("principal = current_setting('iirp.principal', true)"
         " AND current_setting('iirp.principal', true) ~ '^[0-9a-f]{32}$'")
POLICIES = (
    "ALTER TABLE guest_sandbox ENABLE ROW LEVEL SECURITY",
    "CREATE POLICY guest_sandbox_own ON guest_sandbox FOR SELECT"
    f" USING ({NAMED} AND expires_at > now())",
    "CREATE POLICY guest_sandbox_open ON guest_sandbox FOR INSERT"
    f" WITH CHECK ({NAMED}"
    " AND created_at BETWEEN now() - interval '1 minute' AND now() + interval '1 minute'"
    " AND expires_at = created_at + interval '3 hours')",
    "ALTER TABLE guest_usage ENABLE ROW LEVEL SECURITY",
    "CREATE FUNCTION guest_sandbox_open_count() RETURNS bigint LANGUAGE sql STABLE"
    " SECURITY DEFINER SET search_path = pg_catalog, pg_temp"
    " AS $$ SELECT count(*) FROM public.guest_sandbox WHERE expires_at > now() $$",
)


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "guest_sandbox",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("principal", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("principal ~ '^[0-9a-f]{32}$'", name="ck_guest_sandbox_principal"),
    )
    op.create_index("ix_guest_sandbox_principal", "guest_sandbox", ["principal", "expires_at"])
    op.create_index("ix_guest_sandbox_expires", "guest_sandbox", ["expires_at"])
    op.create_table(
        "guest_usage",
        sa.Column("principal", sa.String(32), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("kind", sa.String(32), primary_key=True),
        sa.Column("count", sa.Integer(), nullable=False),
    )
    for statement in POLICIES:
        op.execute(statement)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP FUNCTION guest_sandbox_open_count()")
    op.drop_table("guest_usage")
    op.drop_table("guest_sandbox")
