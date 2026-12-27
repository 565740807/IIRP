"""Count a filer's filings without reading every row: ``ix_trade_owner_filings``.

``trade_owner`` has one row per filer of each open-market Form 4 row (revision 0038), and
``ix_trade_owner_trades`` one entry per row with the columns a list of trades shows. A count
of a filer's filings needs only the filer, the acceptance time and the filing; keyed on
those and the code, a filer's rows of one filing are one B-tree entry (deduplication), so the
count reads a few pages per filer. About 850,000 rows on a full database in December 2026.
Downgrade drops the index.
"""
from alembic import op

revision = "0058_trade_owner_filings"
down_revision = "0057_batch_job_tally"
branch_labels = None
depends_on = None


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Building the index reads every row of the table.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.create_index("ix_trade_owner_filings", "trade_owner",
                    ["owner_id", "accepted_at", "accession", "transaction_code"])


def downgrade():
    op.drop_index("ix_trade_owner_filings", table_name="trade_owner")
