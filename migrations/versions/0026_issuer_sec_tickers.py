"""Keep the codes SEC's ticker table lists for each issuer.

``issuer.sec_tickers`` holds the codes of SEC's company_tickers_exchange.json for the
CIK, in the table's order. Insider pages show them in place of a filed ticker that is
not well formed; the filed ticker stays as filed. The column starts empty and is filled
the next time an SEC identity job reads the table. Downgrade drops the column.
"""
import sqlalchemy as sa
from alembic import op

revision = "0026_issuer_sec_tickers"
down_revision = "0025_dividend_supplement"
branch_labels = None
depends_on = None


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("issuer", sa.Column("sec_tickers", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("issuer", "sec_tickers")
