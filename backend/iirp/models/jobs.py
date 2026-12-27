"""Durable jobs, batches (one per user demand), schedules and preferences."""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    and_,
    literal_column,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from iirp.models.base import ACTIVE, Base, now, uid

# Rows a user paused or asked to stop. Few at any time; the health check starts from them.
USER_STOPPED_ROWS = ("status IN ('PAUSED','PAUSE_REQUESTED','CANCEL_REQUESTED')"
                     " OR requested_action IS NOT NULL")
# Long-term price updates, a few in a day among every demand. A partial index applies only to
# a condition written as its literal: a bound key or value is unknown on a generic plan, and
# the read falls back to every batch. Readers use ``is_long_price_update``.
LONG_PRICES = "(params ->> 'long_prices') = 'true'"


def is_long_price_update(batch):
    """A long-term price update batch, written so ``ix_batch_long_prices`` applies."""
    return batch.params.op("->>")(literal_column("'long_prices'")) == literal_column("'true'")


# The long-term update queued, running or paused: one at most among thousands of finished ones.
OPEN_STATES = ", ".join(f"'{state}'" for state in ACTIVE)
OPEN_LONG_PRICES = f"{LONG_PRICES} AND status IN ({OPEN_STATES})"


def is_open_long_price_update(batch):
    """A long-term price update not finished yet, written so ``ix_batch_long_prices_open`` applies.

    With the states bound, a generic plan walks every long-term update newest first and filters
    on the state; when none is open that is all of them.
    """
    return and_(is_long_price_update(batch),
                batch.status.in_([literal_column(f"'{state}'") for state in ACTIVE]))


# A manual demand still served: open, or settled with gaps (PARTIAL) and reopened when a job
# it links finishes. Settled automatic demands also stay PARTIAL and outnumber these by
# thousands, so an index on the state alone reads all of them. Readers use
# ``is_open_manual_batch``.
MANUAL_STATES = ("QUEUED", "RUNNING", "RETRY_WAIT", "PARTIAL")
OPEN_MANUAL = ("trigger = 'manual' AND requested_action IS NULL AND status IN ("
               + ", ".join(f"'{state}'" for state in MANUAL_STATES) + ")")


def is_open_manual_batch(batch):
    """A manual demand still served, written so ``ix_batch_manual_open`` applies."""
    return and_(batch.trigger == literal_column("'manual'"), batch.requested_action.is_(None),
                batch.status.in_([literal_column(f"'{state}'") for state in MANUAL_STATES]))


# A settled automatic demand, which batch retention deletes once it is old
# (``iirp.jobs.retention``). Readers use ``is_settled_automatic_batch``.
SETTLED_STATES = ("SUCCEEDED", "PARTIAL", "FAILED", "CANCELLED")
SETTLED_AUTOMATIC = ("trigger = 'automatic' AND status IN ("
                     + ", ".join(f"'{state}'" for state in SETTLED_STATES) + ")")


def is_settled_automatic_batch(batch):
    """A settled automatic demand, written so ``ix_batch_automatic_settled`` applies."""
    return and_(batch.trigger == literal_column("'automatic'"),
                batch.status.in_([literal_column(f"'{state}'") for state in SETTLED_STATES]))


class Job(Base):
    __tablename__ = "job"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    kind: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(Text)
    target: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    idempotency_key: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), default="QUEUED")
    trigger: Mapped[str] = mapped_column(String(16), default="manual")
    priority: Mapped[int] = mapped_column(Integer, default=10)
    requested_action: Mapped[str | None] = mapped_column(String(16))
    control_version: Mapped[int] = mapped_column(Integer, default=0)
    progress_done: Mapped[int] = mapped_column(Integer, default=0)
    progress_total: Mapped[int] = mapped_column(Integer, default=1)
    checkpoint: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    lease_token: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        Index("ix_job_history_key", idempotency_key, created_at.desc()),
        Index(
            "ix_job_sec_document_accession_latest",
            literal_column("(target ->> 'accession'::text)"),
            created_at.desc(), id.desc(),
            postgresql_where=text("kind = 'sec_document'"),
        ),
        Index("ix_job_kind_status_finished", "kind", "status", "finished_at"),
        # Retention walks successful jobs in completion order.
        Index("ix_job_succeeded_finished", "finished_at", "id",
              postgresql_where=text("status = 'SUCCEEDED'")),
        Index("ix_job_created_id", created_at.desc(), id.desc()),
        Index(
            "ix_job_sec_claim_stamp",
            "kind",
            literal_column("(checkpoint ->> '_queue_sec_claimed_at'::text)").desc(),
            postgresql_where=text(
                "((checkpoint ->> '_queue_sec_claimed_at'::text) IS NOT NULL)"
            ),
        ),
        Index(
            "uq_active_job_key",
            "idempotency_key",
            unique=True,
            postgresql_where=text(
                "status IN ('QUEUED','RUNNING','PAUSE_REQUESTED','PAUSED','CANCEL_REQUESTED','RETRY_WAIT')"
            ),
        ),
        Index("ix_job_claim", "status", "available_at", "priority"),
        Index("ix_job_user_stopped", "kind", postgresql_where=text(USER_STOPPED_ROWS)),
        CheckConstraint(
            "progress_done >= 0 AND progress_done <= progress_total", name="ck_progress"
        ),
        CheckConstraint(
            "status IN ('QUEUED','RUNNING','SUCCEEDED','PARTIAL','FAILED','PAUSE_REQUESTED','PAUSED','CANCEL_REQUESTED','CANCELLED','RETRY_WAIT')",
            name="ck_job_status",
        ),
    )


class Subscription(Base):
    """Who waits for a job. ``manual``: a person asked; the job is kept. ``automatic``: a
    schedule. ``page``: a page on screen asked on its own (its quotes, for instance); served
    first like a person's request, and kept only as long as automatic work."""
    __tablename__ = "job_subscription"
    job_id: Mapped[str] = mapped_column(ForeignKey("job.id"), primary_key=True)
    source: Mapped[str] = mapped_column(String(16), primary_key=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Policy(Base):
    __tablename__ = "collection_policy"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    sec_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeat"
    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Batch(Base):
    __tablename__ = "batch"
    __table_args__ = (
        Index("ix_batch_user_stopped", "kind", postgresql_where=text(USER_STOPPED_ROWS)),
        # The newest demand of a kind, the newest long-term price update and the open one.
        Index("ix_batch_kind_created", "kind", "created_at"),
        Index("ix_batch_long_prices", "created_at", postgresql_where=text(LONG_PRICES)),
        Index("ix_batch_long_prices_open", "created_at",
              postgresql_where=text(OPEN_LONG_PRICES)),
        # A company page's latest SEC fetch of that company (iirp.insider.lookup).
        Index("ix_batch_sec_entity_cik", literal_column("(params ->> 'cik'::text)"), "created_at",
              postgresql_where=text("kind = 'sec_entity'")),
        Index("ix_batch_manual_open", "id", postgresql_where=text(OPEN_MANUAL)),
        # Batch retention reads settled automatic demands oldest first, and keeps a parent.
        Index("ix_batch_automatic_settled", "updated_at", "id",
              postgresql_where=text(SETTLED_AUTOMATIC)),
        Index("ix_batch_parent", "parent_id", postgresql_where=text("parent_id IS NOT NULL")),
        # Guests' batches, for releasing those no sandbox refers to (iirp.guest.cleanup).
        Index("ix_batch_guest", "created_at", postgresql_where=text("trigger = 'guest'")),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    request_id: Mapped[str] = mapped_column(String(128), unique=True)
    scope_key: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(Text)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    trigger: Mapped[str] = mapped_column(String(16), default="manual")
    policy_key: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24), default="QUEUED", index=True)
    requested_action: Mapped[str | None] = mapped_column(String(16))
    control_version: Mapped[int] = mapped_column(Integer, default=0)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("batch.id"))
    last_planned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    planning_failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    planning_error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    planning_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class BatchPlanSignal(Base):
    """One durable, coalesced planning notification per demand."""
    __tablename__ = "batch_plan_signal"
    batch_id: Mapped[str] = mapped_column(ForeignKey("batch.id"), primary_key=True)
    token: Mapped[str] = mapped_column(String(36))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class RequestScope(Base):
    __tablename__ = "request_scope"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    batch_id: Mapped[str] = mapped_column(ForeignKey("batch.id"), index=True)
    symbol: Mapped[str] = mapped_column(String(32))
    security_id: Mapped[str | None] = mapped_column(ForeignKey("security.id"), index=True)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(32), default="QUEUED")
    wait_reason: Mapped[str | None] = mapped_column(Text)
    checkpoint: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    __table_args__ = (UniqueConstraint("batch_id", "symbol"),)


class RequestReceipt(Base):
    __tablename__ = "request_receipt"
    request_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    # Batch retention deletes a batch's receipts with it.
    batch_id: Mapped[str] = mapped_column(ForeignKey("batch.id"), index=True)
    scope_key: Mapped[str] = mapped_column(String(64))


class BatchJob(Base):
    __tablename__ = "batch_job"
    __table_args__ = (Index("ix_batch_job_job_active", "job_id", "active"),)
    scope_id: Mapped[str] = mapped_column(ForeignKey("request_scope.id"), primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("job.id"), primary_key=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class BatchJobTally(Base):
    """Differences in a batch's linked and succeeded jobs, written by database triggers on
    ``batch``, ``request_scope``, ``batch_job`` and ``job`` (revision 0057); a batch's counts are
    the sums of its rows. Rows are only inserted and merged, so no writer waits on a count.
    The sums are whole once a ``baseline`` row is among them: from the batch's creation, or from
    a recount of a batch made earlier (``iirp.jobs.tallies``)."""
    __tablename__ = "batch_job_tally"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    batch_id: Mapped[str] = mapped_column(String(36), index=True)
    jobs_total: Mapped[int] = mapped_column(BigInteger)
    jobs_done: Mapped[int] = mapped_column(BigInteger)
    baseline: Mapped[bool] = mapped_column(Boolean)


class JobDependency(Base):
    __tablename__ = "job_dependency"
    job_id: Mapped[str] = mapped_column(ForeignKey("job.id"), primary_key=True)
    prerequisite_id: Mapped[str] = mapped_column(ForeignKey("job.id"), primary_key=True)


class CollectionStrategy(Base):
    __tablename__ = "collection_strategy"
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Preferences(Base):
    __tablename__ = "user_preferences"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    values: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)


class MaintenanceRun(Base):
    __tablename__ = "maintenance_run"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
