"""Facts the user pasted from an AI to fill gaps in the downloaded data.

Kept apart from the downloaded tables, which a refetch rewrites: these rows are user
data and are not downloaded again. Each paste that is saved is one import; deleting it
deletes everything it saved.
"""
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from iirp.models.base import Base, now, uid


class SupplementImport(Base):
    """One saved paste: its kind, the text as pasted and the preview counts."""

    __tablename__ = "supplement_import"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    kind: Mapped[str] = mapped_column(String(16), index=True)
    language: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    text: Mapped[str] = mapped_column(Text)
    # Items per preview status (new / same / conflict / rejected / none).
    counts: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class DividendSupplement(Base):
    """A cash dividend the downloaded history lacks, in the amount per share at the time.

    ``symbol`` is the compared form of the code. The amount is not adjusted for later
    splits; readers divide by the splits after the ex-date.
    """

    __tablename__ = "dividend_supplement"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    import_id: Mapped[str] = mapped_column(
        ForeignKey("supplement_import.id", ondelete="CASCADE"), index=True)
    symbol: Mapped[str] = mapped_column(String(32))
    ex_date: Mapped[date] = mapped_column(Date)
    amount: Mapped[Any] = mapped_column(Numeric(30, 12))
    currency: Mapped[str] = mapped_column(String(8))
    pay_date: Mapped[date | None] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    uncertain: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (UniqueConstraint("symbol", "ex_date", name="uq_dividend_supplement_day"),)


class SupplementNone(Base):
    """A range in which a source confirms the stock paid nothing; shown, never counted."""

    __tablename__ = "supplement_none"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    import_id: Mapped[str] = mapped_column(
        ForeignKey("supplement_import.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(32))
    from_date: Mapped[date] = mapped_column(Date)
    to_date: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (Index("ix_supplement_none_symbol", "kind", "symbol"),)


class IndexAnnouncement(Base):
    """When an index addition or removal was announced, matched to one membership change.

    ``membership_id`` is the ``index_membership`` interval the change belongs to: its
    ``joined_on`` for an addition, its ``removed_on`` for a removal. ``ticker`` is in the
    compared form; ``effective_on`` is the effective day as the source gives it, kept apart
    from the interval's own dates, which it never changes.
    """

    __tablename__ = "index_announcement"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    import_id: Mapped[str] = mapped_column(
        ForeignKey("supplement_import.id", ondelete="CASCADE"), index=True)
    index_name: Mapped[str] = mapped_column(String(16))
    ticker: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(8))
    membership_id: Mapped[str] = mapped_column(
        ForeignKey("index_membership.id", ondelete="CASCADE"), index=True)
    announced_on: Mapped[date] = mapped_column(Date)
    # pre / intraday / post (the regular session of the announcement day) or unknown.
    announced_session: Mapped[str] = mapped_column(String(16))
    effective_on: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    uncertain: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (UniqueConstraint("index_name", "ticker", "action", "membership_id",
                                       name="uq_index_announcement_change"),)
