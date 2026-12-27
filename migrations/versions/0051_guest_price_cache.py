"""Guests' 24-hour price caches (``guest_price_cache``), apart from the owner's ``price_cache``.

A guest's reads, the worker's work on a guest's requests and its planning of a guest's batches
read and write only these (``iirp.market.cache.cache_models``); the owner's never do. The
columns, keys and the split index are those of ``price_cache`` and ``price_cache_bar``. Both
tables are new and empty: creating them takes no lock on existing tables but ``security``
(a SHARE ROW EXCLUSIVE lock for the foreign key, waiting at most 5 s). Downgrade drops them;
guests' caches are disposable.

A count of ``company_shares`` read from a report keeps the frames' count it replaced
(``frames_*``, empty columns added without a default: a brief ACCESS EXCLUSIVE lock, no
rewrite); a guest reads that one for a company whose only series are kept for the owner.
Counts read from a report before this have none until the next run that reads frames.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0051_guest_price_cache"
down_revision = "0050_guest_requests"
branch_labels = None
depends_on = None

# ``iirp.models.long_prices.SPLIT``: the bars that carry a split.
SPLIT = "splits > 0"


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "guest_price_cache",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("security_id", sa.String(36), sa.ForeignKey("security.id"), nullable=False,
                  unique=True),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("complete_through", sa.Date(), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_guest_price_cache_expires_at", "guest_price_cache", ["expires_at"])
    numeric = {"open": (30, 12), "high": (30, 12), "low": (30, 12), "close": (30, 12),
               "adj_close": (30, 12), "volume": (32, 4), "dividends": (30, 12),
               "splits": (30, 12)}
    op.create_table(
        "guest_price_cache_bar",
        sa.Column("cache_id", sa.String(36),
                  sa.ForeignKey("guest_price_cache.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("session_date", sa.Date(), primary_key=True),
        *(sa.Column(name, sa.Numeric(*size), nullable=True) for name, size in numeric.items()),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
    )
    op.create_index("ix_guest_price_cache_bar_splits", "guest_price_cache_bar",
                    ["cache_id", "session_date"], postgresql_include=["splits"],
                    postgresql_where=sa.text(SPLIT))
    op.add_column("company_shares", sa.Column("frames_shares", sa.Numeric(20, 0), nullable=True))
    op.add_column("company_shares", sa.Column("frames_as_of", sa.Date(), nullable=True))
    op.add_column("company_shares", sa.Column("frames_source", sa.String(16), nullable=True))
    op.add_column("company_shares", sa.Column("frames_accession", sa.String(20), nullable=True))


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    for column in ("frames_accession", "frames_source", "frames_as_of", "frames_shares"):
        op.drop_column("company_shares", column)
    op.drop_table("guest_price_cache_bar")
    op.drop_table("guest_price_cache")
