"""Index the jobs and batches a user paused or asked to stop.

The health check looks for paused long price work. Open price demands link tens of
thousands of finished jobs, so reading every link touched about 100k pages and timed
out when the disk was busy. Stopped rows are few: these partial indexes hold only
them, so the check starts from them. ``status`` is already indexed on both tables and
``requested_action`` changes together with it, so updates that were HOT stay HOT.
Downgrade drops both indexes.
"""

from alembic import op
from sqlalchemy import text

revision = "0023_user_stopped_indexes"
down_revision = "0022_index_membership"
branch_labels = None
depends_on = None

USER_STOPPED_ROWS = ("status IN ('PAUSED','PAUSE_REQUESTED','CANCEL_REQUESTED')"
                     " OR requested_action IS NOT NULL")


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_index("ix_job_user_stopped", "job", ["kind"],
                    postgresql_where=text(USER_STOPPED_ROWS))
    op.create_index("ix_batch_user_stopped", "batch", ["kind"],
                    postgresql_where=text(USER_STOPPED_ROWS))


def downgrade():
    op.drop_index("ix_batch_user_stopped", table_name="batch")
    op.drop_index("ix_job_user_stopped", table_name="job")
