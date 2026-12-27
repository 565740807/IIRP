"""Company financials read from SEC company facts, and each covered stock's checkup.

``checkup_financials``: one row per company (``issuer_id``, its CIK). ``values`` holds what
the checkup reads from the company's facts, derived when they were fetched: trailing
twelve-month flows, balance sheet instants and the recent quarters for the history charts
(``iirp.checkup.facts``). ``status``: ``ok``, ``none`` (SEC has no XBRL facts for the company)
or ``failed`` (the last fetch failed ``failures`` times in a row). ``due_at``: when the facts
are fetched again (a new report seen in SEC's daily index, or the periodic refetch); empty
while not due.

``checkup_state``: a single row, the SEC daily index read through ``index_through`` and the
inputs of the last checkup computation.

``stock_checkup``: one row per covered company, the checkup as served (``payload``), computed
at ``computed_at`` from prices through ``as_of``.
"""

from datetime import date, datetime
from typing import Any

from sqlalchemy import Date, DateTime, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from iirp.models.base import Base, now


class CheckupFinancials(Base):
    __tablename__ = "checkup_financials"
    issuer_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    status: Mapped[str] = mapped_column(String(8))
    values: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    latest_filed: Mapped[date | None] = mapped_column(Date)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str | None] = mapped_column(String(64))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        # The fetch's "anything due?" check reads only the rows that have a due time.
        Index("ix_checkup_financials_due", "due_at", postgresql_where=text("due_at IS NOT NULL")),
    )


class CheckupState(Base):
    __tablename__ = "checkup_state"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    index_through: Mapped[date | None] = mapped_column(Date)
    # What the last computation read (newest saved session, newest fetched facts) and when.
    computed: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class StockCheckup(Base):
    __tablename__ = "stock_checkup"
    issuer_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32))
    as_of: Mapped[date | None] = mapped_column(Date)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
