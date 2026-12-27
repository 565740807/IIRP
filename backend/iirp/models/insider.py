"""SEC filings, row-level insider transactions and the feed's revisions and reading sessions."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Sequence,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql.base import ischema_names
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from iirp.models.base import Base, now, uid

# Current open-market purchases and sales from the non-derivative table.
TRADE_ROWS = "status = 'CURRENT' AND transaction_code IN ('P', 'S') AND (data ->> 'table') = 'I'"
# Rows and columns the Insider overview reads (iirp.insider.overview). The
# partial index on transaction_date includes all of them, so the overview never
# visits the table rows themselves.
# Rows whose feed group is their original filing's acceptance time (a corrected row keeps
# it); every other row belongs to the group of its own ``accepted_at``.
REGROUPED_ROWS = "data ? 'original_accepted_at'"
# Rows the pages show (``iirp.insider.common.VISIBLE``), as literal SQL: a prepared
# statement's generic plan can then prove that the partial indexes on it apply.
SHOWN_ROWS = "status IN ('CURRENT', 'NEEDS_REVIEW')"
# A row's first filer and the filers after the first, as the person indexes hold them.
FIRST_OWNER = "(owner_ids ->> 0)"
LATER_OWNERS = "(owner_ids - 0)"
JOINT_ROWS = f"jsonb_array_length(owner_ids) > 1 AND {SHOWN_ROWS}"
OVERVIEW_ROWS = (TRADE_ROWS + " "
                 "AND ((data ->> 'currency') IS NULL OR (data ->> 'currency') = 'USD')")
OVERVIEW_COLUMNS = (
    "id", "issuer_id", "accession", "version_id", "accepted_at", "transaction_code",
    "trade_shares", "reported_price", "price_range_low", "price_range_high", "is_plan",
    "is_ceo", "is_cfo", "is_president", "is_chair", "is_director", "is_ten_percent",
    "owner_ids", "filing_ticker", "shares_after",
)
# A security title naming the home-market share rather than the US listing, so the
# filed price may be per local share (or converted) while the current price is the
# US listing's: an exchange-suffixed ticker in brackets ("Common Shares (2330.TW)",
# "Ordinary Participation Certificates (CEMEX.CPO)"), a non-US depositary receipt
# ("Brazilian Depositary Receipts"), or ordinary shares that a depositary share
# represents. American depositary shares themselves trade as the US listing and
# are not marked. Only shown as a note; prices and checks are unchanged. Matched by
# PostgreSQL ignoring case: the partial index ix_event_foreign_listing holds the rows it
# matches, so the note reads that small index instead of the wide JSONB rows (changing the
# rule takes a migration rebuilding it).
FOREIGN_TITLE = (r"\(\s*[0-9A-Z]{1,8}\.[A-Z]{1,4}\s*\)|brazilian depositary"
                 r"|represented by (american )?depositary|represented by ads")
FOREIGN_ROWS = f"(data ->> 'security_title') ~* '{FOREIGN_TITLE}'"


# A ticker text naming several classes: they are separated by commas, semicolons or spaces.
MULTI_CLASS = "[,;[:space:]]"


class Issuer(Base):
    __tablename__ = "issuer"
    id: Mapped[str] = mapped_column(String(10), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    # Ticker stated by the most recently accepted filing (lookup only), in upper case.
    ticker: Mapped[str | None] = mapped_column(String(32), index=True)
    # Codes SEC's ticker table lists for this CIK, in its order ("MOG-A, MOG-B"); shown in
    # place of a filed ticker that is not well formed (``iirp.insider.tickers.corrected``).
    sec_tickers: Mapped[str | None] = mapped_column(Text)
    # The SIC code the ISSUER part of a submission header states, and the filing whose header
    # was read (the newest saved one); both None until one is read (``iirp.insider.sic``).
    sic: Mapped[int | None] = mapped_column(SmallInteger)
    sic_accession: Mapped[str | None] = mapped_column(String(20))
    __table_args__ = (
        # The few issuers whose ticker names several classes ("BRK.A, BRK.B"), for code matching.
        Index("ix_issuer_multi_class", "id", postgresql_where=text(f"ticker ~ '{MULTI_CLASS}'")),
        # The issuers whose SIC code is not read yet; empty once every one is.
        Index("ix_issuer_sic_unread", "id", postgresql_where=text("sic_accession IS NULL")),
    )


class IssuerPredecessor(Base):
    """An issuer that a reorganization replaced with a new CIK (``iirp.market.predecessors``).

    The successor's company page, Insider history and summary include the predecessor's
    rows dated before ``effective_date``; the predecessor's own page opens the successor's.
    """
    __tablename__ = "issuer_predecessor"
    # An issuer has at most one successor.
    predecessor_id: Mapped[str] = mapped_column(ForeignKey("issuer.id"), primary_key=True)
    successor_id: Mapped[str] = mapped_column(ForeignKey("issuer.id"), index=True)
    effective_date: Mapped[date] = mapped_column(Date)
    # "succession_filing" (the successor's 8-K12B or 8-K12G3) or "name" (one name contains
    # the other); ``evidence`` keeps the code, names and filing that support it.
    source: Mapped[str] = mapped_column(String(32))
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Owner(Base):
    __tablename__ = "reporting_owner"
    id: Mapped[str] = mapped_column(String(10), primary_key=True)
    name: Mapped[str] = mapped_column(Text)


class Filing(Base):
    __tablename__ = "filing"
    accession: Mapped[str] = mapped_column(String(20), primary_key=True)
    form: Mapped[str] = mapped_column(String(8))
    filing_date: Mapped[date | None] = mapped_column(Date)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    issuer_id: Mapped[str | None] = mapped_column(ForeignKey("issuer.id"), index=True)
    index_url: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="DISCOVERED")
    current_version: Mapped[str | None] = mapped_column(String(36))
    visible: Mapped[bool] = mapped_column(Boolean, default=True)
    __table_args__ = (
        Index("ix_filing_pending", accession,
              postgresql_where=text("visible IS TRUE AND current_version IS NULL")),
        # One filing day (or a few) of visible filings, as status reads and planning count them.
        Index("ix_filing_visible_date", filing_date, postgresql_where=text("visible IS TRUE")),
        # The few hidden filings, so reads of ``trade_owner`` leave them out without visiting
        # every filing they name.
        Index("ix_filing_hidden", accession, postgresql_where=text("visible IS NOT TRUE")),
        # A company's newest visible filing first (the ticker its company page names).
        Index("ix_filing_issuer_newest", issuer_id, accepted_at.desc().nulls_last(),
              accession.desc(), postgresql_where=text("visible IS TRUE")),
    )


class FilingVersion(Base):
    __tablename__ = "filing_version"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    accession: Mapped[str] = mapped_column(ForeignKey("filing.accession"), index=True)
    source_hash: Mapped[str] = mapped_column(ForeignKey("source_object.sha256"), index=True)
    parser_version: Mapped[str] = mapped_column(String(32))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (UniqueConstraint("accession", "source_hash", "parser_version"),)


class FilingOwner(Base):
    __tablename__ = "filing_owner"
    version_id: Mapped[str] = mapped_column(ForeignKey("filing_version.id"), primary_key=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("reporting_owner.id"), primary_key=True)
    relationship: Mapped[dict[str, Any]] = mapped_column(JSONB)


class TransactionEvent(Base):
    __tablename__ = "transaction_event"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    issuer_id: Mapped[str] = mapped_column(ForeignKey("issuer.id"), index=True)
    accession: Mapped[str] = mapped_column(ForeignKey("filing.accession"), index=True)
    version_id: Mapped[str] = mapped_column(ForeignKey("filing_version.id"))
    row_key: Mapped[str] = mapped_column(String(100))
    transaction_date: Mapped[date | None] = mapped_column(Date)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    owner_ids: Mapped[list] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(32), default="CURRENT")
    transaction_code: Mapped[str | None] = mapped_column(String(8))
    trade_direction: Mapped[str | None] = mapped_column(String(8))
    trade_shares: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    reported_price: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    reported_amount: Mapped[Any | None] = mapped_column(Numeric(60, 24))
    ownership_type: Mapped[str | None] = mapped_column(String(8))
    is_plan: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_ceo: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_cfo: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_president: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_chair: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_director: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_ten_percent: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    price_range_low: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    price_range_high: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    replaces_id: Mapped[str | None] = mapped_column(ForeignKey("transaction_event.id"))
    # Copies of two JSON fields kept by PostgreSQL, so the overview index can cover them.
    filing_ticker: Mapped[str | None] = mapped_column(
        Text, Computed("data ->> 'ticker'", persisted=True))
    shares_after: Mapped[str | None] = mapped_column(
        Text, Computed("data ->> 'shares_after'", persisted=True))
    __table_args__ = (
        UniqueConstraint("version_id", "row_key"),
        Index("ix_event_issuer_date", "issuer_id", "transaction_date", "id"),
        Index("ix_event_recent_transaction_date", transaction_date.desc().nulls_last(), id.desc()),
        Index("ix_event_recent_accepted_at", accepted_at.desc().nulls_last(), id.desc()),
        Index("ix_event_overview", "transaction_date", postgresql_include=list(OVERVIEW_COLUMNS),
              postgresql_where=text(OVERVIEW_ROWS)),
        # The same rows of one company (its overview summary): one range by company and date.
        Index("ix_event_overview_issuer", "issuer_id", "transaction_date",
              postgresql_include=[c for c in OVERVIEW_COLUMNS if c != "issuer_id"],
              postgresql_where=text(OVERVIEW_ROWS)),
        # Recent trades of a few filers: a window of acceptance times is one range of this
        # index, and the filers are checked in its copy of owner_ids, so only the matching
        # rows are read from the table (iirp.insider.overview.owner_trade_ids).
        Index("ix_event_accepted_trades", "accepted_at", postgresql_include=["id", "owner_ids"],
              postgresql_where=text(TRADE_ROWS)),
        # The few rows whose security is a foreign listing, with their company: the overview's
        # note checks the transactions on screen here (iirp.insider.prices.foreign_issuers).
        Index("ix_event_foreign_listing", "id", postgresql_include=["issuer_id"],
              postgresql_where=text(FOREIGN_ROWS)),
        # One company's rows of one acceptance-time feed group: a range of the first index
        # and the few rows of the second (iirp.insider.views._refresh_groups).
        Index("ix_event_issuer_accepted", "issuer_id", "accepted_at"),
        Index("ix_event_issuer_regrouped", "issuer_id", postgresql_where=text(REGROUPED_ROWS)),
        # The transactions of a few filers by CIK.
        Index("ix_event_owner_ids", "owner_ids", postgresql_using="gin"),
        # A filer's companies (iirp.insider.entities._latest_filer_versions). Rows by their
        # first filer, company and acceptance: the companies are a skip from one to the next
        # and each one's newest row is the first entry of its range. A filer named after the
        # first is found in the joint rows, a twentieth of the rows, through the second index.
        Index("ix_event_first_owner", text(FIRST_OWNER), "issuer_id",
              accepted_at.desc().nulls_last(), id.desc(), postgresql_where=text(SHOWN_ROWS)),
        Index("ix_event_later_owners", text(LATER_OWNERS), postgresql_using="gin",
              postgresql_where=text(JOINT_ROWS)),
    )


class TradeOwner(Base):
    """One row per filer of each ``TRADE_ROWS`` row with an acceptance time, written by
    triggers on transaction_event (migration 0038), never by the application.

    ``owner_ids`` is an array: the GIN index on it finds a filer's rows, but every match is
    then read from the wide table, a page each. Here a few filers' trades are one range each
    of ``ix_trade_owner_trades``, which holds every column the reads need. ``accepted_at`` is
    the filing's (``insider.facts`` copies it to each row and rewrites rows when it changes).
    """
    __tablename__ = "trade_owner"
    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accession: Mapped[str] = mapped_column(String(20))
    transaction_code: Mapped[str] = mapped_column(String(8))
    issuer_id: Mapped[str] = mapped_column(String(10))
    filing_ticker: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        Index("ix_trade_owner_trades", "owner_id", "accepted_at",
              postgresql_include=["event_id", "accession", "transaction_code", "issuer_id", "filing_ticker"]),
        # A filer's rows of one filing share every key column, so the index keeps them as one
        # entry (B-tree deduplication): counting a filer's filings reads a few pages, not one
        # entry per row.
        Index("ix_trade_owner_filings", "owner_id", "accepted_at", "accession", "transaction_code"),
    )


class AmendmentRelation(Base):
    __tablename__ = "amendment_relation"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    accession: Mapped[str] = mapped_column(ForeignKey("filing.accession"))
    original_event_id: Mapped[str | None] = mapped_column(ForeignKey("transaction_event.id"))
    amended_event_id: Mapped[str | None] = mapped_column(ForeignKey("transaction_event.id"))
    action: Mapped[str] = mapped_column(String(24), default="UNCONFIRMED")
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class XID8(UserDefinedType):
    """PostgreSQL 64-bit transaction id; compared only inside SQL."""
    cache_ok = True

    def get_col_spec(self, **kw):
        return "xid8"


class PGSnapshot(UserDefinedType):
    cache_ok = True

    def get_col_spec(self, **kw):
        return "pg_snapshot"


# Let schema reflection (migration checks) recognise these PostgreSQL types.
ischema_names.setdefault("xid8", XID8)
ischema_names.setdefault("pg_snapshot", PGSnapshot)


FEED_REVISION_SEQ = Sequence("feed_revision_seq", metadata=Base.metadata)


class FeedRevision(Base):
    __tablename__ = "feed_group_revision"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    group_key: Mapped[str] = mapped_column(String(32), index=True)
    issuer_id: Mapped[str] = mapped_column(ForeignKey("issuer.id"))
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    match_kinds: Mapped[list[str]] = mapped_column(JSONB, default=list)
    transaction_sort_dates: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # Reading watermarks: publication order and the writing transaction. Rows
    # written before the watermark schema have NULLs and are visible to all.
    seq: Mapped[int | None] = mapped_column(BigInteger, server_default=FEED_REVISION_SEQ.next_value())
    xid: Mapped[str | None] = mapped_column(XID8(), server_default=text("pg_current_xact_id()"))
    __table_args__ = (
        Index("ix_feed_group_revision_seq", "seq", postgresql_where=text("seq IS NOT NULL")),
        Index("ix_feed_group_revision_xid", "xid", postgresql_where=text("xid IS NOT NULL")),
    )


class FeedGroupCurrent(Base):
    """One pointer per company/date group to its newest revision."""
    __tablename__ = "feed_group_current"
    group_key: Mapped[str] = mapped_column(String(32), primary_key=True)
    revision_id: Mapped[str] = mapped_column(ForeignKey("feed_group_revision.id"))
    issuer_id: Mapped[str] = mapped_column(String(10))
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    row_count: Mapped[int] = mapped_column(Integer)
    seq: Mapped[int | None] = mapped_column(BigInteger)
    xid: Mapped[str | None] = mapped_column(XID8())
    __table_args__ = (
        Index("ix_feed_group_current_seq", "seq", postgresql_where=text("seq IS NOT NULL")),
        Index("ix_feed_group_current_xid", "xid", postgresql_where=text("xid IS NOT NULL")),
        # The groups of a few companies (a watchlist) without reading every pointer.
        Index("ix_feed_group_current_issuer", "issuer_id"),
    )


class FeedWatermarkCluster(Base):
    """The cluster whose transaction ids are stored in revision watermarks."""
    __tablename__ = "feed_watermark_cluster"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    system_identifier: Mapped[str] = mapped_column(Text)


class FeedGroupOrder(Base):
    """Sort keys of each current non-empty revision, one row per filter and order."""
    __tablename__ = "feed_group_order"
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    sort_order: Mapped[str] = mapped_column(String(16), primary_key=True)
    group_key: Mapped[str] = mapped_column(String(32, collation="C"), primary_key=True)
    sort_key: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revision_id: Mapped[str] = mapped_column(String(36))
    seq: Mapped[int | None] = mapped_column(BigInteger)
    xid: Mapped[str | None] = mapped_column(XID8())
    __table_args__ = (
        Index("ix_feed_group_order_page", "kind", "sort_order", sort_key.desc(),
              accepted_at.desc(), group_key.desc()),
    )


class FeedSession(Base):
    __tablename__ = "feed_session"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    revision_ids: Mapped[list] = mapped_column(JSONB)
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
