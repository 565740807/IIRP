"""Record the requests a page makes on its own as automatic; index batch retention's reads.

A page on screen asks on its own for its stock quotes, the session quote of a home-strip index
in a study, and a company's identity when its classification waits for one. These were recorded
as a person's requests (trigger ``manual`` and a ``manual`` subscription), which job retention
keeps for good: about 1,400 quote refreshes by 2026-11-09 and some 45 more a day. They are now
automatic jobs a page waits for (subscription ``page``) and this marks the ones recorded before,
found by what only those requests write and nothing else changes:

- a stock quote refresh (``market_stock_quotes``) with priority -20, made only by the page's
  shared quote request (a refresh of "Update now" is linked to its batch, priority 10);
- a ``market_quote`` whose round starts with ``provisional:``, the study's session quote;
- a ``market_identity`` with priority -10 and target ``symbol`` and ``security_id`` only;

each with a ``manual`` subscription, no other subscription and no batch link. Job retention
then deletes the old ones like other automatic work. Running it again changes nothing.

Batch retention reads settled automatic batches oldest first (``ix_batch_automatic_settled``),
checks for a later batch pointing at one (``ix_batch_parent``) and deletes its receipts
(``ix_request_receipt_batch_id``). Downgrade drops the indexes and records every
page-subscribed job as manual again, as the earlier code did.
"""
import sqlalchemy as sa
from alembic import op

revision = "0040_page_requests_automatic"
down_revision = "0036_manual_demand_bar_range"
branch_labels = None
depends_on = None

SETTLED_AUTOMATIC = ("trigger = 'automatic'"
                     " AND status IN ('SUCCEEDED', 'PARTIAL', 'FAILED', 'CANCELLED')")
PAGE_REQUESTS = """
    SELECT job.id FROM job
    WHERE job.trigger = 'manual'
      AND ((job.kind = 'market_stock_quotes' AND job.priority = -20)
           OR (job.kind = 'market_quote' AND left(job.target ->> 'round', 12) = 'provisional:')
           OR (job.kind = 'market_identity' AND job.priority = -10
               AND job.target - 'symbol' - 'security_id' = '{}'::jsonb))
      AND EXISTS (SELECT 1 FROM job_subscription AS sub
                  WHERE sub.job_id = job.id AND sub.source = 'manual')
      AND NOT EXISTS (SELECT 1 FROM job_subscription AS sub
                      WHERE sub.job_id = job.id AND sub.source <> 'manual')
      AND NOT EXISTS (SELECT 1 FROM batch_job WHERE batch_job.job_id = job.id)"""
MARK_PAGE_REQUESTS = f"""
    WITH page AS ({PAGE_REQUESTS}),
    subscriptions AS (
        UPDATE job_subscription SET source = 'page'
        FROM page WHERE job_subscription.job_id = page.id)
    UPDATE job SET trigger = 'automatic' FROM page WHERE job.id = page.id"""


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    # The index builds and the selection read whole tables, longer than the application's
    # statement timeout.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.create_index("ix_batch_automatic_settled", "batch", ["updated_at", "id"],
                    postgresql_where=sa.text(SETTLED_AUTOMATIC))
    op.create_index("ix_batch_parent", "batch", ["parent_id"],
                    postgresql_where=sa.text("parent_id IS NOT NULL"))
    op.create_index("ix_request_receipt_batch_id", "request_receipt", ["batch_id"])
    op.execute(MARK_PAGE_REQUESTS)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    # The subscriptions are read whole and their jobs one by one.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.execute("""
        WITH page AS (
            UPDATE job_subscription AS sub SET source = 'manual'
            WHERE sub.source = 'page' AND NOT EXISTS (
                SELECT 1 FROM job_subscription AS manual
                WHERE manual.job_id = sub.job_id AND manual.source = 'manual')
            RETURNING sub.job_id)
        UPDATE job SET trigger = 'manual' FROM page WHERE job.id = page.job_id""")
    # A person's own request on the same job already says so.
    op.execute("DELETE FROM job_subscription WHERE source = 'page'")
    op.drop_index("ix_request_receipt_batch_id", table_name="request_receipt")
    op.drop_index("ix_batch_parent", table_name="batch")
    op.drop_index("ix_batch_automatic_settled", table_name="batch")
