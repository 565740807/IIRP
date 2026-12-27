"""Permanent earnings source snapshots, with acquisition times and original references."""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from iirp.models.base import Base, now


class EarningsSource(Base):
    __tablename__ = "earnings_source"
    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    provider: Mapped[str] = mapped_column(String(16), primary_key=True)
    key: Mapped[str] = mapped_column(String(256), primary_key=True)
    data: Mapped[dict] = mapped_column(JSONB)
    source_hash: Mapped[str | None] = mapped_column(ForeignKey("source_object.sha256"))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
