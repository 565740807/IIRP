"""Keep each filer's open-market trades in one index range; index the hidden filings.

Reads of a few filers' trades over their whole history found the rows through the GIN index
on ``owner_ids`` and then read every match from transaction_event, about one page per row,
and each row's filing for its visibility: 35 filers' 1,145 rows read about 1,600 scattered
pages, 5.4 s from a cold disk, past the 5 s statement timeout. ``trade_owner`` holds one row
per filer of each current open-market purchase or sale of the non-derivative table
(``TRADE_ROWS``) with its acceptance time, accession, code, issuer and filed ticker, and
``ix_trade_owner_trades`` holds all of them by filer and acceptance time, so those reads
come from a few pages of that index. ``ix_filing_hidden`` holds the few hidden filings,
which the reads leave out.

Statement triggers on transaction_event keep the table: an insert adds the rows that
qualify, an update or delete first removes the changed rows' entries; they act on whole
statements, so bulk imports add one insert per statement. This fills the table from the
rows saved before.

The triggers and the fill lock transaction_event against writes (not reads) until the
migration commits. Downgrade drops the triggers, the function, the table and the index.
"""
import sqlalchemy as sa
from alembic import op

revision = "0038_trade_owner"
down_revision = "0040_page_requests_automatic"
branch_labels = None
depends_on = None

# ``TRADE_ROWS`` with an acceptance time.
TRADE_ROWS = ("e.status = 'CURRENT' AND e.transaction_code IN ('P', 'S') AND (e.data ->> 'table') = 'I'"
              " AND e.accepted_at IS NOT NULL")
COLUMNS = "event_id, owner_id, accepted_at, accession, transaction_code, issuer_id, filing_ticker"


def _rows(source):
    """The trade_owner rows of the transaction_event rows in ``source`` (a filer named twice
    in one row gives one)."""
    return (f"SELECT e.id, owner.cik, e.accepted_at, e.accession, e.transaction_code, e.issuer_id,"
            f" e.filing_ticker FROM {source} e CROSS JOIN LATERAL"
            f" (SELECT DISTINCT cik FROM jsonb_array_elements_text(e.owner_ids) AS cik) AS owner(cik)"
            f" WHERE {TRADE_ROWS}")


SYNC = f"""
CREATE FUNCTION trade_owner_sync() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        DELETE FROM trade_owner t USING old_rows o WHERE t.event_id = o.id;
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        INSERT INTO trade_owner ({COLUMNS}) {_rows("new_rows")};
    END IF;
    RETURN NULL;
END
$$
"""


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    # The fill reads every row of transaction_event, longer than the application's statement timeout.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.create_table(
        "trade_owner",
        sa.Column("event_id", sa.String(36), primary_key=True),
        sa.Column("owner_id", sa.String(10), primary_key=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accession", sa.String(20), nullable=False),
        sa.Column("transaction_code", sa.String(8), nullable=False),
        sa.Column("issuer_id", sa.String(10), nullable=False),
        sa.Column("filing_ticker", sa.Text()),
    )
    op.execute(SYNC)
    for action, tables in (("INSERT", "NEW TABLE AS new_rows"),
                           ("UPDATE", "OLD TABLE AS old_rows NEW TABLE AS new_rows"),
                           ("DELETE", "OLD TABLE AS old_rows")):
        op.execute(f"CREATE TRIGGER trade_owner_{action.lower()} AFTER {action} ON transaction_event"
                   f" REFERENCING {tables} FOR EACH STATEMENT EXECUTE FUNCTION trade_owner_sync()")
    # One pass over the table: through the partial index on acceptance time, the planner's
    # choice, every row would be a random read of its own page.
    op.execute("SET LOCAL enable_indexscan = off")
    op.execute("SET LOCAL enable_bitmapscan = off")
    op.execute(f"INSERT INTO trade_owner ({COLUMNS}) {_rows('transaction_event')}")
    op.execute("RESET enable_indexscan")
    op.execute("RESET enable_bitmapscan")
    op.create_index("ix_trade_owner_trades", "trade_owner", ["owner_id", "accepted_at"],
                    postgresql_include=["event_id", "accession", "transaction_code", "issuer_id",
                                        "filing_ticker"])
    op.create_index("ix_filing_hidden", "filing", ["accession"],
                    postgresql_where=sa.text("visible IS NOT TRUE"))


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index("ix_filing_hidden", table_name="filing")
    for action in ("insert", "update", "delete"):
        op.execute(f"DROP TRIGGER trade_owner_{action} ON transaction_event")
    op.execute("DROP FUNCTION trade_owner_sync()")
    op.drop_table("trade_owner")
