"""Index successful jobs by completion time for the retention pass.

The pass reads successful jobs older than the retention period in completion
order, a window at a time. Without this partial index each window sorts the whole
job table. Downgrade drops it.
"""
import sqlalchemy as sa
from alembic import op

revision = "0020_job_retention"
down_revision = "0019_source_request_counts"
branch_labels = None
depends_on = None


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_index("ix_job_succeeded_finished", "job", ["finished_at", "id"],
                    postgresql_where=sa.text("status = 'SUCCEEDED'"))


def downgrade():
    op.drop_index("ix_job_succeeded_finished", table_name="job")
