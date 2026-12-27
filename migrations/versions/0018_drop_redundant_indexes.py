"""Drop four indexes that no query needs.

- ``ix_transaction_event_transaction_date``: every lookup by transaction date is served by
  ``ix_event_recent_transaction_date``, ``ix_event_overview`` or ``ix_event_issuer_date``.
- ``ix_transaction_event_accepted_at``: ``ix_event_recent_accepted_at`` leads with the same
  column and serves the same range and null lookups.
- ``ix_batch_last_planned_at``: planning orders batches by a manual or control flag first,
  so this index can never supply the order, and it is not used to filter.
- ``ix_feed_group_revision_accepted_at``: feed revisions are read by group key, id and
  sequence; their acceptance time is only selected, never filtered or sorted on.

Each was maintained on every insert into its table and blocked HOT updates of its
column, such as the planner's stamp on a batch. Downgrade recreates them as they were.
"""

from alembic import op

revision = "0018_drop_redundant_indexes"
down_revision = "0016_earnings_sources"
branch_labels = None
depends_on = None

INDEXES = (
    ("ix_transaction_event_transaction_date", "transaction_event", "transaction_date"),
    ("ix_transaction_event_accepted_at", "transaction_event", "accepted_at"),
    ("ix_batch_last_planned_at", "batch", "last_planned_at"),
    ("ix_feed_group_revision_accepted_at", "feed_group_revision", "accepted_at"),
)


def upgrade():
    for name, table, _column in INDEXES:
        op.drop_index(name, table_name=table)


def downgrade():
    for name, table, column in INDEXES:
        op.create_index(name, table, [column])
