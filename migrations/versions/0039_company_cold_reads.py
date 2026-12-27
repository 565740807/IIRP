"""Index two reads a company page makes from a cold disk.

A company's Insider summary read its six months of open-market trades through
``ix_event_issuer_date``, which holds every row of the company (awards, derivatives,
amendments): for a company with many filings it fetched over a thousand table rows from the
disk to keep about a tenth, past the 5 s statement timeout from a cold disk.
``ix_event_overview_issuer`` holds only the rows the overview reads with every column it
reads, by company and trade date, so one company's window is one range of it and no table row
is visited. ``ix_event_overview`` keeps serving the overview of every company (a range of
trade dates).

Every page of a company's history names the ticker of its newest filing, found by reading all
of the company's filings and sorting them (278 for Dell, 2-3 s cold).
``ix_filing_issuer_newest`` holds the visible filings by company, newest first: the read takes
its first entry.

Building them locks transaction_event and filing against writes (not reads) for the build.
Downgrade drops them.
"""
import sqlalchemy as sa
from alembic import op

revision = "0039_company_cold_reads"
down_revision = "0038_trade_owner"
branch_labels = None
depends_on = None

# As written in ix_event_overview (0004): the index predicate is literal SQL, so a prepared
# statement's generic plan can prove that it applies.
ROWS = ("status = 'CURRENT' AND transaction_code IN ('P', 'S') AND (data ->> 'table') = 'I' "
        "AND ((data ->> 'currency') IS NULL OR (data ->> 'currency') = 'USD')")
COLUMNS = ["id", "accession", "version_id", "accepted_at", "transaction_code", "trade_shares",
           "reported_price", "price_range_low", "price_range_high", "is_plan", "is_ceo",
           "is_cfo", "is_president", "is_chair", "is_director", "is_ten_percent", "owner_ids",
           "filing_ticker", "shares_after"]


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Building it reads the whole table, longer than the application's statement timeout.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.create_index("ix_event_overview_issuer", "transaction_event",
                    ["issuer_id", "transaction_date"],
                    postgresql_include=COLUMNS, postgresql_where=sa.text(ROWS))
    op.create_index("ix_filing_issuer_newest", "filing",
                    ["issuer_id", sa.text("accepted_at DESC NULLS LAST"),
                     sa.text("accession DESC")],
                    postgresql_where=sa.text("visible IS TRUE"))


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index("ix_filing_issuer_newest", table_name="filing")
    op.drop_index("ix_event_overview_issuer", table_name="transaction_event")
