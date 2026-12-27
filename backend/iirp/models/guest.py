"""Guests' sandboxes (``iirp.guest``): what a guest saves lives three hours and only they read it.

Row-level security policies (migrations ``0048_guest_sandbox`` to ``0050_guest_requests``) limit
the guest database role to its own unexpired sandbox; the owner's role is not limited by them.
"""
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from iirp.models.base import Base, uid


class GuestSandbox(Base):
    """One guest's saved data: ``principal`` is the keyed hash of their VPN login, never the
    login itself. Created with their first save and removed, with everything in it, at
    ``expires_at``; a later save opens a new one."""
    __tablename__ = "guest_sandbox"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    principal: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        Index("ix_guest_sandbox_principal", "principal", "expires_at"),
        Index("ix_guest_sandbox_expires", "expires_at"),
        CheckConstraint("principal ~ '^[0-9a-f]{32}$'", name="ck_guest_sandbox_principal"),
    )


class GuestUsage(Base):
    """How many requests of a kind a guest made on a US Eastern day. It outlives the sandbox,
    so a new sandbox does not reset the day's limits; guests cannot read it."""
    __tablename__ = "guest_usage"
    principal: Mapped[str] = mapped_column(String(32), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    count: Mapped[int] = mapped_column(Integer)


def _sandbox(table):
    return mapped_column(String(36), ForeignKey("guest_sandbox.id", ondelete="CASCADE",
                                                name=f"fk_{table}_sandbox"), primary_key=True)


class GuestWatchlistItem(Base):
    """A code a guest watches, as the owner's ``WatchlistItem`` keeps one, in their sandbox."""
    __tablename__ = "guest_watchlist_item"
    sandbox_id: Mapped[str] = _sandbox(__tablename__)
    ticker: Mapped[str] = mapped_column(String(24), primary_key=True)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GuestPreferences(Base):
    """A guest's own preferences: only the ``display`` and ``watchlist`` sections the owner's
    ``Preferences`` row also holds, at most ``iirp.guest.preferences.MAX_BYTES``."""
    __tablename__ = "guest_preferences"
    sandbox_id: Mapped[str] = _sandbox(__tablename__)
    values: Mapped[dict[str, Any]] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(Integer)
    __table_args__ = (
        CheckConstraint("jsonb_typeof(values) = 'object'"
                        " AND values - ARRAY['display', 'watchlist'] = '{}'::jsonb",
                        name="ck_guest_preferences_sections"),
        CheckConstraint("octet_length(values::text) <= 16384", name="ck_guest_preferences_size"),
    )


class GuestRequest(Base):
    """Work a guest asked for through a route marked ``guest_request(kind)``: the route's
    arguments (``payload``), saved by the guest process and carried out by the worker
    (``iirp.guest.requests``). ``reply`` is the owner's route's answer, ``message`` why it was
    refused or failed. A guest may add requests to their sandbox; only the worker changes them."""
    __tablename__ = "guest_request"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    sandbox_id: Mapped[str] = mapped_column(String(36), ForeignKey(
        "guest_sandbox.id", ondelete="CASCADE", name="fk_guest_request_sandbox"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    # The same request again, while the first is still open, is the first.
    request_key: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), server_default=text("'queued'"))
    message: Mapped[str | None] = mapped_column(Text)
    reply: Mapped[Any | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 server_default=text("now()"))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        Index("ix_guest_request_open", "created_at",
              postgresql_where=text("status IN ('queued', 'running')")),
        Index("ix_guest_request_key", "sandbox_id", "kind", "request_key", unique=True,
              postgresql_where=text("status IN ('queued', 'running')")),
        CheckConstraint("status IN ('queued', 'running', 'done', 'refused', 'failed')",
                        name="ck_guest_request_status"),
        CheckConstraint("octet_length(payload::text) <= 65536", name="ck_guest_request_payload"),
    )


class GuestRef(Base):
    """What the worker made for a guest's request (a ``batch`` or a ``job``), so the guest
    reads it and the cleanup removes it with the sandbox. Guests only read these."""
    __tablename__ = "guest_ref"
    sandbox_id: Mapped[str] = _sandbox(__tablename__)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    ref_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 server_default=text("now()"))
    __table_args__ = (Index("ix_guest_ref_ref", "kind", "ref_id"),)


class GuestEventSet(Base):
    """An event list a guest saved, as the owner's ``EventSet`` keeps one, in their sandbox; at
    most ``iirp.events.service.GUEST_SETS`` of them, each of at most ``GUEST_EVENTS`` events."""
    __tablename__ = "guest_event_set"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    sandbox_id: Mapped[str] = mapped_column(String(36), ForeignKey(
        "guest_sandbox.id", ondelete="CASCADE", name="fk_guest_event_set_sandbox"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(Text)
    events: Mapped[list] = mapped_column(JSONB)
    request_id: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        Index("ix_guest_event_set_request", "sandbox_id", "request_id", unique=True),
        CheckConstraint("jsonb_array_length(events) <= 500", name="ck_guest_event_set_events"),
    )
