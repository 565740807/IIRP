"""Index the company page's SEC fetch state and index memberships.

The page's "fetch from SEC" line looked up the company's latest ``sec_entity`` batch by
``params ->> 'cik'``, which no index held: every open read the whole ``batch`` table (about
20,000 rows, 1,800 pages; 14 s from a cold disk, canceled at the 5 s statement timeout) and
kept the whole disk busy for the page's other reads. ``ix_batch_sec_entity_cik`` holds only
those batches, by CIK and creation time: a company never fetched reads no batch at all, where
``ix_batch_kind_created`` would read every ``sec_entity`` batch to find none.

A company's index memberships read every ``index_constituent`` row to answer for one stock.
``ix_index_constituent_symbol`` holds the code as compared (``.`` read as ``-``), so one
stock's rows come from it and ``ix_index_constituent_cik``.

Building them locks the two tables against writes (not reads) for the build. Downgrade
drops them.
"""
import sqlalchemy as sa
from alembic import op

revision = "0035_company_read_indexes"
down_revision = "0032_filing_day_batch_newest"
branch_labels = None
depends_on = None


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Building one reads the whole batch table, longer than the application's statement timeout.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.create_index("ix_batch_sec_entity_cik", "batch",
                    [sa.text("(params ->> 'cik')"), "created_at"],
                    postgresql_where=sa.text("kind = 'sec_entity'"))
    op.create_index("ix_index_constituent_symbol", "index_constituent",
                    [sa.text("replace(ticker, '.', '-')")])


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index("ix_index_constituent_symbol", table_name="index_constituent")
    op.drop_index("ix_batch_sec_entity_cik", table_name="batch")
