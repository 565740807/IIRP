"""Keep each issuer's SIC code from the header of its newest saved filing.

``issuer.sic`` is the Standard Industrial Classification code the ISSUER part of an EDGAR
submission header states (``iirp.sec.parse.issuer_sic``) and ``issuer.sic_accession`` the
filing whose header was read; both are None until one is read. A company without a GICS or
Yahoo sector shows a sector approximated from the code (``iirp.market.sic``). The partial
index holds the issuers not read yet, so the worker's check for them reads only those
(``iirp.insider.sic``). Adding nullable columns rewrites nothing and the issuer table is small
(about 10,000 rows on a full database in December 2026). Downgrade drops the index and both
columns.
"""
import sqlalchemy as sa
from alembic import op

revision = "0056_issuer_sic"
down_revision = "0055_event_owner_index"
branch_labels = None
depends_on = None


def upgrade():
    # Fail at once rather than queue behind readers and writers for a lock.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("issuer", sa.Column("sic", sa.SmallInteger()))
    op.add_column("issuer", sa.Column("sic_accession", sa.String(20)))
    # Building the index reads the whole table, small as it is; longer than the application's 5 s
    # only on a busy disk.
    op.execute("SET LOCAL statement_timeout = '600s'")
    op.create_index("ix_issuer_sic_unread", "issuer", ["id"],
                    postgresql_where=sa.text("sic_accession IS NULL"))


def downgrade():
    op.drop_index("ix_issuer_sic_unread", table_name="issuer")
    op.drop_column("issuer", "sic_accession")
    op.drop_column("issuer", "sic")
