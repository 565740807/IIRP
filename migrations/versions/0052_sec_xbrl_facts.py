"""SEC company facts kept as filed (``iirp.sec.xbrl_facts``).

``sec_xbrl_fact`` holds one row per fact and filing of the kept concepts, ``sec_xbrl_filing``
each filing's form and dates, ``sec_xbrl_concept`` the concept names; ``sec_xbrl_issuer`` and
``sec_xbrl_state`` are the reading state. All five are new and empty: only new tables are made,
no existing table is touched. Downgrade drops them (``python -m iirp.migrate downgrade
0051_guest_price_cache``); the facts are read again from SEC.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0052_sec_xbrl_facts"
down_revision = "0051_guest_price_cache"
branch_labels = None
depends_on = None


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "sec_xbrl_concept",
        sa.Column("id", sa.SmallInteger(), primary_key=True, autoincrement=True),
        sa.Column("taxonomy", sa.String(32), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("unit", sa.String(64), nullable=False),
        sa.UniqueConstraint("taxonomy", "name", "unit", name="uq_sec_xbrl_concept_name"),
    )
    op.create_table(
        "sec_xbrl_filing",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("cik", sa.String(10), nullable=False),
        sa.Column("accession", sa.String(20), nullable=False),
        sa.Column("form", sa.String(16), nullable=False),
        sa.Column("filed", sa.Date(), nullable=False),
        sa.Column("fiscal_year", sa.SmallInteger()),
        sa.Column("fiscal_period", sa.String(4)),
        sa.UniqueConstraint("cik", "accession", name="uq_sec_xbrl_filing_accession"),
    )
    op.create_table(
        "sec_xbrl_fact",
        sa.Column("cik", sa.String(10), primary_key=True),
        sa.Column("concept_id", sa.SmallInteger(), sa.ForeignKey("sec_xbrl_concept.id"),
                  primary_key=True),
        sa.Column("period_end", sa.Date(), primary_key=True),
        sa.Column("days", sa.Integer(), primary_key=True),
        sa.Column("filing_id", sa.Integer(), sa.ForeignKey("sec_xbrl_filing.id"),
                  primary_key=True),
        sa.Column("value", sa.Numeric(), nullable=False),
        sa.Column("frame", sa.String(16)),
    )
    op.create_table(
        "sec_xbrl_issuer",
        sa.Column("cik", sa.String(10), primary_key=True),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("taxonomies", postgresql.JSONB(), nullable=False),
        sa.Column("facts", sa.Integer(), nullable=False),
        sa.Column("latest_filed", sa.Date()),
        sa.Column("fetched_at", sa.DateTime(timezone=True)),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(64)),
        sa.Column("due_at", sa.DateTime(timezone=True)),
        sa.Column("failing_since", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_sec_xbrl_issuer_due", "sec_xbrl_issuer", ["due_at"],
                    postgresql_where=sa.text("due_at IS NOT NULL"))
    op.create_table(
        "sec_xbrl_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("index_through", sa.Date()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_table("sec_xbrl_state")
    op.drop_table("sec_xbrl_issuer")
    op.drop_table("sec_xbrl_fact")
    op.drop_table("sec_xbrl_filing")
    op.drop_table("sec_xbrl_concept")
