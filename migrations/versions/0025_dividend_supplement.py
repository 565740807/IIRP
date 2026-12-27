"""Keep dividends pasted from checked AI answers apart from the downloaded history.

``supplement_import`` records each saved paste; ``dividend_supplement`` and
``supplement_none`` hold its dividends and the ranges a source confirms had none, and
go with their import. A partial index on the saved dividends lets the gap list read
them without the rest of ``long_price_bar``; building it reads the table once and
blocks its writes meanwhile, so it runs with the worker stopped. Nothing is copied or
changed in the downloaded tables. Downgrade drops the three tables and the index.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0025_dividend_supplement"
down_revision = "0024_watchlist_seen"
branch_labels = None
depends_on = None


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table("supplement_import",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("language", sa.String(8), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("counts", JSONB(), nullable=False))
    op.create_index("ix_supplement_import_kind", "supplement_import", ["kind"])
    op.create_table("dividend_supplement",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("import_id", sa.String(36),
                  sa.ForeignKey("supplement_import.id", ondelete="CASCADE"), nullable=False),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("ex_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(30, 12), nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("pay_date", sa.Date()),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("uncertain", sa.Boolean(), nullable=False),
        sa.Column("note", sa.Text()),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("symbol", "ex_date", name="uq_dividend_supplement_day"))
    op.create_index("ix_dividend_supplement_import_id", "dividend_supplement", ["import_id"])
    op.create_table("supplement_none",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("import_id", sa.String(36),
                  sa.ForeignKey("supplement_import.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("from_date", sa.Date(), nullable=False),
        sa.Column("to_date", sa.Date(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("note", sa.Text()))
    op.create_index("ix_supplement_none_import_id", "supplement_none", ["import_id"])
    op.create_index("ix_supplement_none_symbol", "supplement_none", ["kind", "symbol"])
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.create_index("ix_long_price_bar_dividends", "long_price_bar", ["cache_id", "session_date"],
                    postgresql_include=["dividends"], postgresql_where=sa.text("dividends > 0"))


def downgrade():
    op.drop_index("ix_long_price_bar_dividends", table_name="long_price_bar")
    op.drop_table("supplement_none")
    op.drop_table("dividend_supplement")
    op.drop_table("supplement_import")
