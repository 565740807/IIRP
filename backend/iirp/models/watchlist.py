"""The user's watched stock codes and their companies' overview snapshots."""
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from iirp.models.base import Base, now


class WatchlistItem(Base):
    """One watched code in its compared form (``iirp.watchlist.ticker_key``), when it was
    added, its place in the list (0 first; codes written without one sort by when added) and
    when its company page was last read (``seen_at``: news after it is new)."""
    __tablename__ = "watchlist_item"
    ticker: Mapped[str] = mapped_column(String(24), primary_key=True)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OverviewSnapshot(Base):
    """One block of a watched company's overview read ahead by the worker
    (``iirp.overview_snapshots``): the response as computed at ``read_at`` from ``inputs``,
    the values it depends on. It is a cache: served until ``expires_at`` while its inputs are
    current; ``stale_at`` is set once they changed and a new read is queued."""
    __tablename__ = "overview_snapshot"
    issuer_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    block: Mapped[str] = mapped_column(String(16), primary_key=True)
    ticker: Mapped[str] = mapped_column(String(24))
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    stale_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PageSnapshot(Base):
    """A parameter-specific page read, replaced only by a fenced worker commit.

    ``data`` is null until its first successful read. ``expires_at`` ends input freshness;
    a stale response remains usable for 24 hours after ``read_at``. Requests never recheck
    inputs against large tables, and never recompute from expired price caches.
    """
    __tablename__ = "page_snapshot"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    query: Mapped[dict[str, Any]] = mapped_column(JSONB)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB)
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    stale_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
