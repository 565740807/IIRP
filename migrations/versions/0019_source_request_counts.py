"""Count outbound requests per source and US Eastern day."""
import sqlalchemy as sa
from alembic import op

revision = "0019_source_request_counts"
down_revision = "0018_drop_redundant_indexes"
branch_labels = None
depends_on = None

COUNTERS = ("requests", "status_2xx", "status_4xx", "status_5xx", "timeouts", "failures")


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table("source_request_day",
        sa.Column("source", sa.String(32), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        *(sa.Column(name, sa.Integer(), nullable=False) for name in COUNTERS),
        sa.Column("bytes", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False))


def downgrade():
    op.drop_table("source_request_day")
