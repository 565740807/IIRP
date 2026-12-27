"""SEC company facts kept as filed (``iirp.sec.xbrl_facts``).

``sec_xbrl_fact`` holds one row per fact and filing of the kept concepts
(``config/sec-facts.toml``): a value as the filing reported it, never merged with or replaced by
a later filing's. A period is its end and its length in days (``days``: 0 for an instant,
otherwise end − start + 1). ``sec_xbrl_filing`` holds each filing's form, filing date and fiscal
labels; two companies filing one combined report share its accession, so a filing is keyed by
company and accession. A filing SEC's company facts leave out is read from the report itself
(``iirp.sec.xbrl_late``): ``read_at`` is when, empty for one read from company facts, whose
rows replace the report's once they have it. ``sec_xbrl_concept`` names the concepts and units by a small number.

``sec_xbrl_issuer`` is each covered company's reading state (``iirp.sec.xbrl_fetch``):
``status`` ``new``, ``ok``, ``none`` (SEC has no facts) or ``failed``; ``taxonomies`` lists the
taxonomies its facts use, kept concepts or not; ``facts`` how many kept facts the last read had;
``due_at`` when it is read again (empty while not due); ``failing_since`` when its reads
began to fail or return part of the file (``failures`` counts them), empty after a full read;
``report_filed`` the day of the newest report SEC's daily index listed; ``reports_due_at`` when a
report company facts lack is looked for, empty while none is. ``sec_xbrl_state`` is a single
row, the SEC daily index read through ``index_through``.

The guest role reads none of them: which companies are covered tells the owner's watchlist.
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from iirp.models.base import Base, now


class SecXbrlConcept(Base):
    __tablename__ = "sec_xbrl_concept"
    __table_args__ = (UniqueConstraint("taxonomy", "name", "unit",
                                       name="uq_sec_xbrl_concept_name"),)
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=True)
    taxonomy: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    unit: Mapped[str] = mapped_column(String(64))


class SecXbrlFiling(Base):
    __tablename__ = "sec_xbrl_filing"
    __table_args__ = (
        UniqueConstraint("cik", "accession", name="uq_sec_xbrl_filing_accession"),
        # The few filings read from the report itself.
        Index("ix_sec_xbrl_filing_read", "cik", postgresql_where=text("read_at IS NOT NULL")),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cik: Mapped[str] = mapped_column(String(10))
    accession: Mapped[str] = mapped_column(String(20))
    form: Mapped[str] = mapped_column(String(16))
    filed: Mapped[date] = mapped_column(Date)
    fiscal_year: Mapped[int | None] = mapped_column(SmallInteger)
    fiscal_period: Mapped[str | None] = mapped_column(String(4))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SecXbrlFact(Base):
    __tablename__ = "sec_xbrl_fact"
    cik: Mapped[str] = mapped_column(String(10), primary_key=True)
    concept_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("sec_xbrl_concept.id"), primary_key=True)
    period_end: Mapped[date] = mapped_column(Date, primary_key=True)
    days: Mapped[int] = mapped_column(Integer, primary_key=True)
    filing_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("sec_xbrl_filing.id"), primary_key=True)
    value: Mapped[Decimal] = mapped_column(Numeric)
    frame: Mapped[str | None] = mapped_column(String(16))


class SecXbrlIssuer(Base):
    __tablename__ = "sec_xbrl_issuer"
    __table_args__ = (
        # "Anything due?" reads only the rows that have a due time.
        Index("ix_sec_xbrl_issuer_due", "due_at", postgresql_where=text("due_at IS NOT NULL")),
    )
    cik: Mapped[str] = mapped_column(String(10), primary_key=True)
    status: Mapped[str] = mapped_column(String(8))
    taxonomies: Mapped[list] = mapped_column(JSONB, default=list)
    facts: Mapped[int] = mapped_column(Integer, default=0)
    latest_filed: Mapped[date | None] = mapped_column(Date)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str | None] = mapped_column(String(64))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    report_filed: Mapped[date | None] = mapped_column(Date)
    reports_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SecXbrlState(Base):
    __tablename__ = "sec_xbrl_state"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    index_through: Mapped[date | None] = mapped_column(Date)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
