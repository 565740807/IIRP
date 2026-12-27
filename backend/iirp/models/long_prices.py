"""Re-downloadable daily history and durable membership/retention controls."""
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    literal_column,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from iirp.models.base import Base, now, uid


class LongPriceSeries(Base):
    __tablename__ = "long_price_series"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    symbol: Mapped[str] = mapped_column(String(32), unique=True)
    security_id: Mapped[str] = mapped_column(ForeignKey("security.id"), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # The day the series stopped updating (``active`` false): a watched-only stock left
    # the watchlist, or an ETF left the sector map. Index removals do not stop a series;
    # their dates are in ``index_membership``.
    removed_on: Mapped[date | None] = mapped_column(Date)
    retain_from: Mapped[date] = mapped_column(Date)
    generation: Mapped[int] = mapped_column(Integer, default=1)
    needs_full: Mapped[bool] = mapped_column(Boolean, default=True)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    complete_through: Mapped[date | None] = mapped_column(Date)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)

    @property
    def expires_at(self):
        # Research still expires after 24 hours; daily history itself does not.
        return now() + timedelta(hours=24)


# Dividends are on about one bar in a hundred and splits on about one in ten thousand.
# Partial indexes hold only those bars. An index's condition is matched only by the same
# literal: a bound ``splits > $1`` does not prove it once the driver runs the statement on
# a generic plan, and the read falls back to every bar of its range. Readers use
# ``has_split`` and ``has_dividend``.
SPLIT = "splits > 0"
DIVIDEND = "dividends > 0"
# A bar from another source than the series' own downloads names it in ``provider``; such
# bars are few (former members a fallback source filled), so their index holds only them.
OTHER_PROVIDER = "provider IS NOT NULL"


def has_split(bar):
    """``splits > 0`` on a daily bar model, written so the split index applies."""
    return bar.splits > literal_column("0")


def has_dividend(bar):
    """``dividends > 0`` on a daily bar model, written so the dividend index applies."""
    return bar.dividends > literal_column("0")


class LongPriceBar(Base):
    __tablename__ = "long_price_bar"
    cache_id: Mapped[str] = mapped_column(ForeignKey("long_price_series.id", ondelete="CASCADE"), primary_key=True)
    session_date: Mapped[date] = mapped_column(Date, primary_key=True)
    open: Mapped[Any] = mapped_column(Numeric(30, 12))
    high: Mapped[Any] = mapped_column(Numeric(30, 12))
    low: Mapped[Any] = mapped_column(Numeric(30, 12))
    close: Mapped[Any] = mapped_column(Numeric(30, 12))
    volume: Mapped[Any | None] = mapped_column(Numeric(32, 4))
    dividends: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    splits: Mapped[Any | None] = mapped_column(Numeric(30, 12))
    status: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)
    # The source of a bar written by a fallback source (``"tiingo"``); None for the series'
    # own downloads. It stays with the bar until a download replaces the bar, so a later
    # update of other sessions cannot drop it (``iirp.market.long_prices.licensed``).
    provider: Mapped[str | None] = mapped_column(String(16))
    # Every saved dividend and split, read without touching the other bars.
    __table_args__ = (
        Index("ix_long_price_bar_dividends", "cache_id", "session_date",
              postgresql_include=["dividends"], postgresql_where=text(DIVIDEND)),
        Index("ix_long_price_bar_splits", "cache_id", "session_date",
              postgresql_include=["splits"], postgresql_where=text(SPLIT)),
        Index("ix_long_price_bar_provider", "cache_id", "session_date",
              postgresql_where=text(OTHER_PROVIDER)),
    )

    @property
    def adj_close(self):
        return None
