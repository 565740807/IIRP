"""Index the rows of each filer by company, for the companies a person filed for.

A person's page lists every company the person ever filed for, with the name and ticker of
the newest filing there. The rows were found through the GIN index on ``owner_ids`` and every
one of them read from transaction_event, about one page per row, with its filing for the
visibility: a filer with 5,562 rows read about 5,500 pages for one company, past 20 s from a
cold disk. ``ix_event_first_owner`` holds the shown rows (CURRENT or NEEDS_REVIEW) by their
first filer, company and acceptance time, so the companies are a few index entries each;
``ix_event_later_owners`` finds a filer named after the first, in joint filings (about a
twentieth of the rows).

Building them locks transaction_event against writes (not reads) for the build. Downgrade
drops them.
"""
import sqlalchemy as sa
from alembic import op

revision = "0044_person_companies"
down_revision = "0043_foreign_listing_index"
branch_labels = None
depends_on = None

# As written in the model (iirp.models.insider): literal SQL, so a prepared statement's
# generic plan can prove that the indexes apply.
SHOWN_ROWS = "status IN ('CURRENT', 'NEEDS_REVIEW')"


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Building them reads the whole table, longer than the application's statement timeout.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.create_index("ix_event_first_owner", "transaction_event",
                    [sa.text("(owner_ids ->> 0)"), "issuer_id",
                     sa.text("accepted_at DESC NULLS LAST"), sa.text("id DESC")],
                    postgresql_where=sa.text(SHOWN_ROWS))
    op.create_index("ix_event_later_owners", "transaction_event", [sa.text("(owner_ids - 0)")],
                    postgresql_using="gin",
                    postgresql_where=sa.text(f"jsonb_array_length(owner_ids) > 1 AND {SHOWN_ROWS}"))


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index("ix_event_later_owners", table_name="transaction_event")
    op.drop_index("ix_event_first_owner", table_name="transaction_event")
