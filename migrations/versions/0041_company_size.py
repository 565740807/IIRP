"""Company size facts: each company's shares outstanding and each long-term series' size.

``company_shares`` holds one count per SEC filer (CIK) from SEC's XBRL frames;
``stock_size`` one row per long-term series with its latest close, 20-session average dollar
volume and market value (``iirp.market.company_size``). Both are new and empty: a run inside
the idle window fills them. Downgrade drops them.
"""
import sqlalchemy as sa
from alembic import op

revision = "0041_company_size"
down_revision = "0039_company_cold_reads"
branch_labels = None
depends_on = None


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "company_shares",
        sa.Column("cik", sa.String(10), primary_key=True),
        sa.Column("shares", sa.Numeric(20, 0), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("accession", sa.String(20)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "stock_size",
        sa.Column("symbol", sa.String(32), primary_key=True),
        sa.Column("cik", sa.String(10)),
        sa.Column("close", sa.Numeric(30, 12), nullable=False),
        sa.Column("close_on", sa.Date(), nullable=False),
        sa.Column("dollar_volume", sa.Numeric(24, 2)),
        sa.Column("shares", sa.Numeric(20, 0)),
        sa.Column("shares_source", sa.String(16)),
        sa.Column("shares_as_of", sa.Date()),
        sa.Column("market_cap", sa.Numeric(24, 2)),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_table("stock_size")
    op.drop_table("company_shares")
