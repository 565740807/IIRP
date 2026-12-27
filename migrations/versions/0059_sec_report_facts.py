"""Reports read from SEC's own copy when company facts leave them out (``iirp.sec.xbrl_late``).

``sec_xbrl_filing.read_at``: when a filing's facts were read from the report itself, empty for
one read from company facts. ``sec_xbrl_issuer.report_filed`` and ``reports_due_at``: the
newest report SEC's daily index listed, and when a missing one is looked for. Three empty
columns, which rewrites no row, and a partial index with no entry yet. The quarterly filers
whose newest facts are 100 to 400 days old (about 35 in December 2026) are looked at once.
Downgrade removes the
facts read from reports with their filings, then the columns.
"""
import sqlalchemy as sa
from alembic import op

revision = "0059_sec_report_facts"
down_revision = "0058_trade_owner_filings"
branch_labels = None
depends_on = None


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Building the index reads every row of the table.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.add_column("sec_xbrl_filing", sa.Column("read_at", sa.DateTime(timezone=True)))
    op.add_column("sec_xbrl_issuer", sa.Column("report_filed", sa.Date()))
    op.add_column("sec_xbrl_issuer", sa.Column("reports_due_at", sa.DateTime(timezone=True)))
    op.create_index("ix_sec_xbrl_filing_read", "sec_xbrl_filing", ["cik"],
                    postgresql_where=sa.text("read_at IS NOT NULL"))
    op.execute("""
        UPDATE sec_xbrl_issuer AS issuer SET reports_due_at = now()
        WHERE issuer.due_at IS NOT NULL AND issuer.fetched_at IS NOT NULL
          AND issuer.latest_filed BETWEEN current_date - 400 AND current_date - 101
          AND EXISTS (SELECT 1 FROM sec_xbrl_filing AS filing
                      WHERE filing.cik = issuer.cik AND filing.form IN ('10-K', '10-Q'))""")


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DELETE FROM sec_xbrl_fact USING sec_xbrl_filing AS filing"
               " WHERE filing.read_at IS NOT NULL AND sec_xbrl_fact.cik = filing.cik"
               " AND sec_xbrl_fact.filing_id = filing.id")
    op.execute("DELETE FROM sec_xbrl_filing WHERE read_at IS NOT NULL")
    op.drop_index("ix_sec_xbrl_filing_read", table_name="sec_xbrl_filing")
    op.drop_column("sec_xbrl_issuer", "reports_due_at")
    op.drop_column("sec_xbrl_issuer", "report_filed")
    op.drop_column("sec_xbrl_filing", "read_at")
