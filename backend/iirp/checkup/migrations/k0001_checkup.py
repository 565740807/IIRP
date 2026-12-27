"""Company financials and stock checkups, on the optional ``checkup`` branch."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "k0001_checkup"
# Branches below the public head, so the public chain keeps a head of its own and stepping
# public revisions down leaves this branch alone; the tables reference no other table.
down_revision = "0019_source_request_counts"
branch_labels = ("checkup",)
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "checkup_financials",
        sa.Column("issuer_id", sa.String(10), primary_key=True),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("values", JSONB(), nullable=False),
        sa.Column("latest_filed", sa.Date()),
        sa.Column("fetched_at", sa.DateTime(timezone=True)),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(64)),
        sa.Column("due_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_checkup_financials_due", "checkup_financials", ["due_at"],
                    postgresql_where=sa.text("due_at IS NOT NULL"))
    op.create_table(
        "checkup_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("index_through", sa.Date()),
        sa.Column("computed", JSONB(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "stock_checkup",
        sa.Column("issuer_id", sa.String(10), primary_key=True),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("as_of", sa.Date()),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_table("stock_checkup")
    op.drop_table("checkup_state")
    op.drop_index("ix_checkup_financials_due", table_name="checkup_financials")
    op.drop_table("checkup_financials")
