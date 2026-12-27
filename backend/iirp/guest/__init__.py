"""Guests' sandboxes: what a guest with a VPN identity saves lives three hours, seen by them only.

A guest process (``IIRP_GUEST``) is reached through ``tailscale serve``, which removes a
client's own ``Tailscale-User-Login`` header and sets the login of whoever sent the request.
Each login maps to a principal, ``HMAC-SHA256(IIRP_GUEST_PRINCIPAL_KEY, login)`` cut to 32
hexadecimal digits; the database keeps only that, never the login. A request without the
header (this machine, a tagged device) is anonymous: it reads public data and saves nothing. A
guest process does not start without a key of at least 32 characters.

``iirp.access.guest_gate`` resolves the identity before the handler and keeps the principal in
``iirp.db.PRINCIPAL``; each transaction names it (``iirp.db.begin_guest_transaction``), and
row-level security shows the guest role only that principal's unexpired sandbox. A sandbox
opens with the guest's first save (``open_sandbox``) and goes, with everything in it, three
hours later: reads stop seeing it at that moment, and ``iirp.guest.cleanup`` removes it.
"""
import contextvars
import hashlib
import hmac
import logging
import re
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import text

from iirp.config import settings
from iirp.db import PRINCIPAL, WRITABLE
from iirp.messages import UserError, msg

log = logging.getLogger(__name__)

HEADER = b"tailscale-user-login"
# A saving request's record of the sandbox it found already there (``sandbox``), set to a fresh
# dict by ``iirp.access.guest_gate``: the handler runs in a copy of the request's context, and
# the error handler reads what it found through the same dict.
FOUND = contextvars.ContextVar("iirp_guest_found", default=None)
# From a sandbox's first save to its removal; the policy of migration 0048 holds the same.
LIFETIME = timedelta(hours=3)
# Guests with saved data at a time; the next new one is refused (409 ``guest.full``).
MAX_SANDBOXES = 20
# Limits on guests' requests for work, checked when the worker takes them: a guest's queued
# or running requests, their requests per US Eastern day of every kind and of each kind, and
# the active jobs all guests' requests hold together (the queue holds 50).
MAX_OPEN_REQUESTS = 3
DAILY_REQUESTS = 100
DAILY_LIMITS = {"new_ticker": 30, "sec": 5, "analysis": 20}
MAX_GUEST_JOBS = 10
# Where guests' work waits in the queue (``iirp.jobs.queue``): after the owner's manual work,
# the daily updates and updating all long-term series; before history backfills.
GUEST_TIER = 20
# During a guest's read: the stock quotes it found due, which ``iirp.access.guest_after`` asks
# for once the read is over (``iirp.guest.requests.ask_quotes``); None otherwise.
ASKED = contextvars.ContextVar("iirp_guest_asked", default=None)
# While the worker carries out a guest's request (``iirp.guest.requests``): the sandbox it is
# for and what it made, ``{"sandbox": id, "made": {(kind, id), ...}}``.
REQUEST = contextvars.ContextVar("iirp_guest_request", default=None)
# While the worker plans a guest's batch (``jobs.planner``) or computes for one (a compute job
# whose target's ``audience`` is "guest", ``jobs.handlers``): what it plans or computes reads
# the shared data as the guest does (``iirp.access.for_guest``).
PLANNING = contextvars.ContextVar("iirp_guest_planning", default=False)
# Serializes opening sandboxes, so a principal has one and there are at most MAX_SANDBOXES.
OPEN_LOCK = 0x677565737473
# How guests' batches' request ids start (``own_request_id``), followed by the sandbox's id.
GUEST_PREFIX = "guest-"
# The shortest identity key a guest process starts with (``refuse_missing_key``).
KEY_LENGTH = 32
# A sandbox table's key to ``guest_sandbox`` is named ``fk_<table>_sandbox``.
SANDBOX_KEY = re.compile(r"fk_\w+_sandbox")


def own_request_id(request_id: str) -> str:
    """A batch's request id as the current guest's request makes it (``iirp.guest.requests``):
    the sandbox's own, so the owner's and each guest's batches never meet; else (or already
    the sandbox's) unchanged."""
    if (asked := REQUEST.get()) is None or request_id.startswith(f"{GUEST_PREFIX}{asked['sandbox']}-"):
        return request_id
    own = f"{GUEST_PREFIX}{asked['sandbox']}-{request_id}"
    # Within the column's 128 characters, the sandbox's prefix kept.
    return own if len(own) <= 128 else own[:64] + hashlib.sha256(own.encode()).hexdigest()


def sandbox_of(request_id: str | None) -> str | None:
    """The sandbox a guest's batch was made for, from its request id (``own_request_id``; the
    owner's request ids never start so, ``iirp.jobs.batches``); None for the owner's."""
    if not request_id or not request_id.startswith(GUEST_PREFIX):
        return None
    return request_id[len(GUEST_PREFIX):len(GUEST_PREFIX) + 36]


def principal_of(login: str, key: str) -> str:
    """The principal of a VPN login, compared without case or surrounding spaces."""
    digest = hmac.new(key.encode(), login.strip().casefold().encode(), hashlib.sha256)
    return digest.hexdigest()[:32]


def identify(headers) -> str | None:
    """The principal of the request's VPN login, None when anonymous.

    An empty or repeated header is refused, as the owner's entry refuses a login it cannot
    match (``iirp.api.app.OwnerLogins``).
    """
    logins = [value.decode("latin-1") for name, value in headers if name == HEADER]
    if not logins:
        return None
    if len(logins) > 1 or not logins[0].strip():
        raise HTTPException(403, msg("guest.identity_required"))
    key = settings().guest_principal_key
    return principal_of(logins[0], key) if key else None


def refuse_missing_key():
    """Stop a guest process whose identity key is unset or short, before it serves: without it
    every guest would be anonymous, or their principals easy to guess."""
    if len(settings().guest_principal_key) < KEY_LENGTH:
        raise UserError("guest.principal_key_missing", length=KEY_LENGTH)


def current() -> str | None:
    """The principal this request serves, None for the owner and anonymous guests."""
    return PRINCIPAL.get()


def personal():
    """Refuse an anonymous guest a read filtered by their own data, such as the watchlist filter:
    a guest has only their own, and without an identity there is none (403
    ``guest.identity_required``)."""
    if settings().guest and current() is None:
        raise HTTPException(403, msg("guest.identity_required"))


def sandbox(s):
    """The current guest's unexpired sandbox (``id``, ``expires_at``), or None."""
    if (principal := current()) is None:
        return None
    found = s.execute(text(
        "SELECT id, expires_at FROM guest_sandbox WHERE principal = :principal"
        " AND expires_at > now() ORDER BY expires_at DESC LIMIT 1"),
        {"principal": principal}).one_or_none()
    seen = FOUND.get()
    if found is not None and seen is not None and found.id != seen.get("opened"):
        # Not the one this save opened: it was there before the save began.
        seen.setdefault("id", found.id)
    return found


def open_sandbox(s):
    """The current guest's sandbox, opened by their first save in the save's transaction.

    Only routes marked ``guest_sandbox`` or ``guest_request`` call it: their transactions may
    write, and they have an identity.
    """
    if current() is None:
        raise HTTPException(403, msg("guest.identity_required"))
    if (found := sandbox(s)) is not None:
        return found
    # Only a first save waits for the lock, held until its transaction ends; look again under it.
    s.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": OPEN_LOCK})
    if (found := sandbox(s)) is not None:
        return found
    if s.scalar(text("SELECT guest_sandbox_open_count()")) >= MAX_SANDBOXES:
        raise HTTPException(409, msg("guest.full", limit=MAX_SANDBOXES))
    from iirp.models import uid

    opened = s.execute(text(
        "INSERT INTO guest_sandbox (id, principal, created_at, expires_at)"
        " VALUES (:id, :principal, now(), now() + :lifetime) RETURNING id, expires_at"),
        {"id": uid(), "principal": current(), "lifetime": LIFETIME}).one()
    if (seen := FOUND.get()) is not None:
        seen["opened"] = opened.id
    return opened


def gone(column):
    """The condition that the sandbox ``column`` names no longer exists: what a feature keeps
    for a guest outside the sandbox tables (without a key that would cascade) goes after it."""
    from sqlalchemy import exists

    from iirp.models import GuestSandbox

    return ~exists().where(GuestSandbox.id == column)


def expired():
    """The answer to a save whose sandbox went while it ran: save again for a new one."""
    return HTTPException(409, msg("guest.sandbox_expired"))


def sandbox_gone(error) -> bool:
    """Whether a save failed because the sandbox it found went meanwhile: the cleanup removed it,
    expired, between the save finding it and writing into it. The new row's key to the sandbox
    then fails (23503), or, when the removal was over before the write began, the row-level
    security (42501). A 42501 counts only when the sandbox the save found already there is gone
    now; in a save that opened its sandbox, or found none, it is a refused write."""
    from iirp.dbroles import owned_tables

    state = getattr(error.orig, "sqlstate", None)
    if state == "23503":
        diag = error.orig.diag
        return bool(SANDBOX_KEY.fullmatch(diag.constraint_name or "")
                    and diag.table_name in owned_tables())
    found = (FOUND.get() or {}).get("id")
    if state != "42501" or not WRITABLE.get() or current() is None or found is None:
        return False
    from sqlalchemy.exc import SQLAlchemyError

    from iirp.db import session

    try:
        with session() as s:
            # Row-level security shows the guest only their own unexpired sandbox.
            return s.scalar(text("SELECT count(*) FROM guest_sandbox WHERE id = :id"),
                            {"id": found}) == 0
    except SQLAlchemyError:
        return False


def capped(s, ends):
    """When something a guest process keeps outside the sandbox (a reading session, which may
    hold the guest's watched codes) ends: never later than three hours from now, nor than the
    guest's sandbox. ``ends`` as it is for the owner."""
    if not settings().guest:
        return ends
    from iirp.models import now

    found = sandbox(s)
    return min(ends, now() + LIFETIME, *([found.expires_at] if found else []))
