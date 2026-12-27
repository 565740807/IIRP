"""Securities, the 24-hour daily price cache and home-page quotes."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    literal_column,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from iirp.models.base import Base, now, uid
from iirp.models.long_prices import SPLIT


class Security(Base):
    __tablename__ = "security"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(Text, default="")
    issuer_id: Mapped[str | None] = mapped_column(ForeignKey("issuer.id"), index=True)
    instrument: Mapped[str] = mapped_column(String(32), default="UNKNOWN")
    currency: Mapped[str | None] = mapped_column(String(16))
    exchange: Mapped[str | None] = mapped_column(String(32))
    calendar: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), default="PENDING")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


# ``Security.instrument`` of an exchange-traded fund (Yahoo's quote type).
FUND = "ETF"


class SecurityIdentifier(Base):
    __tablename__ = "security_identifier"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    security_id: Mapped[str] = mapped_column(ForeignKey("security.id"), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    __table_args__ = (UniqueConstraint("provider", "symbol", "valid_from"),)


class PriceCache(Base):
    """One provider response per security, valid for 24 hours.

    A single request covers the whole needed range, so all bars share one
    adjustment basis; nothing is versioned or stitched. When a new need falls
    outside the cached range, the security is fetched again as one wider range
    and this row is replaced. Expired rows are deleted with their results.
    """
    __tablename__ = "price_cache"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    security_id: Mapped[str] = mapped_column(ForeignKey("security.id"), unique=True)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    # Last completed exchange session when fetched; later sessions are unknown.
    complete_through: Mapped[date] = mapped_column(Date)
    provider: Mapped[str] = mapped_column(String(32), default="yfinance")
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class PriceCacheBar(Base):
    __tablename__ = "price_cache_bar"
    cache_id: Mapped[str] = mapped_column(
        ForeignKey("price_cache.id", ondelete="CASCADE"), primary_key=True
    )
    session_date: Mapped[date] = mapped_column(Date, primary_key=True)
    open: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    high: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    low: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    close: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    adj_close: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    volume: Mapped[Any | None] = mapped_column(Numeric(32, 4))
    dividends: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    splits: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    status: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)
    # The cached splits, read by ``has_split`` without touching the other bars.
    __table_args__ = (
        Index("ix_price_cache_bar_splits", "cache_id", "session_date",
              postgresql_include=["splits"], postgresql_where=text(SPLIT)),
    )


class GuestPriceCache(Base):
    """A 24-hour cache fetched for guests (``iirp.market.cache.cache_models``), kept apart from
    the owner's ``price_cache``: guests read and write only these, the owner never reads them.
    The same columns and rules as ``PriceCache``; expired rows are deleted alike."""
    __tablename__ = "guest_price_cache"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    security_id: Mapped[str] = mapped_column(ForeignKey("security.id"), unique=True)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    complete_through: Mapped[date] = mapped_column(Date)
    provider: Mapped[str] = mapped_column(String(32), default="yfinance")
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class GuestPriceCacheBar(Base):
    __tablename__ = "guest_price_cache_bar"
    cache_id: Mapped[str] = mapped_column(
        ForeignKey("guest_price_cache.id", ondelete="CASCADE"), primary_key=True
    )
    session_date: Mapped[date] = mapped_column(Date, primary_key=True)
    open: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    high: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    low: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    close: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    adj_close: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    volume: Mapped[Any | None] = mapped_column(Numeric(32, 4))
    dividends: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    splits: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    status: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        Index("ix_guest_price_cache_bar_splits", "cache_id", "session_date",
              postgresql_include=["splits"], postgresql_where=text(SPLIT)),
    )


class MarketQuote(Base):
    __tablename__ = "market_quote_cache"
    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class IndexConstituent(Base):
    __tablename__ = "index_constituent"
    __table_args__ = (
        # One stock's memberships by its code as compared (iirp.market.classification).
        Index("ix_index_constituent_symbol",
              literal_column("replace(ticker::text, '.'::text, '-'::text)")),
    )
    index_name: Mapped[str] = mapped_column(String(16), primary_key=True)
    ticker: Mapped[str] = mapped_column(String(32), primary_key=True)
    cik: Mapped[str | None] = mapped_column(String(10), index=True)
    name: Mapped[str] = mapped_column(Text)
    # The source's classification as given: GICS sector and sub-industry (S&P 500 list)
    # or ICB industry and subsector (Nasdaq-100 table).
    industry: Mapped[str | None] = mapped_column(Text)
    sub_industry: Mapped[str | None] = mapped_column(Text)
    classification: Mapped[str | None] = mapped_column(String(8))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IndexConstituentState(Base):
    __tablename__ = "index_constituent_state"
    index_name: Mapped[str] = mapped_column(String(16), primary_key=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # The first day this index's membership is known (``market/membership.py``).
    membership_from: Mapped[date | None] = mapped_column(Date)


class IndexMembership(Base):
    """One stretch of one ticker's membership in one index: ``joined_on`` up to,
    not including, ``removed_on`` (empty while still a member)."""
    __tablename__ = "index_membership"
    __table_args__ = (
        CheckConstraint("removed_on IS NULL OR removed_on > joined_on",
                        name="ck_index_membership_dates"),
        Index("ix_index_membership_ticker", "ticker"),
        Index("ux_index_membership_open", "index_name", "ticker", unique=True,
              postgresql_where=text("removed_on IS NULL")),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    index_name: Mapped[str] = mapped_column(String(16))
    # Compared form: upper case, "." read as "-" (as long-term series symbols).
    ticker: Mapped[str] = mapped_column(String(32))
    cik: Mapped[str | None] = mapped_column(String(10))
    joined_on: Mapped[date] = mapped_column(Date)
    removed_on: Mapped[date | None] = mapped_column(Date)
    # "observed": seen in the weekly list; dates trail the effective change by up to a week.
    source: Mapped[str] = mapped_column(String(16), default="observed")


class CompanyShares(Base):
    """A company's shares outstanding as SEC's XBRL frames last gave them (``market.company_size``).

    ``source``: ``cover`` (the cover page's count, all classes when filed without a class),
    ``diluted`` or ``basic`` (the latest quarter's weighted average, for a company whose cover
    page counts each class apart). ``as_of`` is the count's date, ``accession`` its filing.
    A count read from a report (``report``) keeps the frames' count it replaced in ``frames_*``
    (all empty without one), the one a guest reads for a company kept only for the owner.
    """
    __tablename__ = "company_shares"
    cik: Mapped[str] = mapped_column(String(10), primary_key=True)
    shares: Mapped[Any] = mapped_column(Numeric(20, 0))
    as_of: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(16))
    accession: Mapped[str | None] = mapped_column(String(20))
    frames_shares: Mapped[Any | None] = mapped_column(Numeric(20, 0))
    frames_as_of: Mapped[date | None] = mapped_column(Date)
    frames_source: Mapped[str | None] = mapped_column(String(16))
    frames_accession: Mapped[str | None] = mapped_column(String(20))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class StockSize(Base):
    """One long-term series' latest close, 20-session average dollar volume and market value.

    ``shares`` is the company's count after the splits since its date; ``market_cap`` is
    ``shares`` times ``close``. Either is empty when the company's count is unknown.
    """
    __tablename__ = "stock_size"
    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    cik: Mapped[str | None] = mapped_column(String(10))
    close: Mapped[Any] = mapped_column(Numeric(30, 12))
    close_on: Mapped[date] = mapped_column(Date)
    dollar_volume: Mapped[Any | None] = mapped_column(Numeric(24, 2))
    shares: Mapped[Any | None] = mapped_column(Numeric(20, 0))
    shares_source: Mapped[str | None] = mapped_column(String(16))
    shares_as_of: Mapped[date | None] = mapped_column(Date)
    market_cap: Mapped[Any | None] = mapped_column(Numeric(24, 2))
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
