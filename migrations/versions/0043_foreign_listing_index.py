"""Index the transactions whose security is a foreign listing.

The Insider overview marks a company whose filed security is a foreign listing. It read the
security title from the JSONB row of every transaction on screen, about 700 for the default
overview, each a separate table page on a cold disk: past the 5 s statement timeout while the
disk was busy, which failed the overview's snapshot refresh and its page. The other overview
reads come from ``ix_event_overview`` alone. ``ix_event_foreign_listing`` holds only the rows
whose title matches the rule (``iirp.models.insider.FOREIGN_TITLE``), with their company, so the
note reads a few entries of a small index.

Building it locks transaction_event against writes (not reads) for the build. Downgrade drops
it.
"""
import sqlalchemy as sa
from alembic import op

revision = "0043_foreign_listing_index"
down_revision = "0042_page_snapshots"
branch_labels = None
depends_on = None

# As FOREIGN_ROWS reads: the index predicate is literal SQL, so a prepared statement's generic
# plan can prove that it applies.
ROWS = (r"(data ->> 'security_title') ~* '\(\s*[0-9A-Z]{1,8}\.[A-Z]{1,4}\s*\)"
        r"|brazilian depositary|represented by (american )?depositary|represented by ads'")


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Building it reads the whole table, longer than the application's statement timeout.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.create_index("ix_event_foreign_listing", "transaction_event", ["id"],
                    postgresql_include=["issuer_id"], postgresql_where=sa.text(ROWS))


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index("ix_event_foreign_listing", table_name="transaction_event")
