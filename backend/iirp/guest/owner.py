"""What the owner sees of the guest entry and may do about it: counts, never content.

- ``overview``: how many guests have saved data and when each one's is cleared, their requests
  of the US Eastern day, and the jobs all of them hold. A guest shows as the first digits of
  their principal, a keyed hash of their login: enough to tell two apart, not to name one.
  Nothing a guest saved or asked for is read.
- ``pause``: guests save nothing and ask for no work until it is lifted; they still read. Kept
  in the owner's preferences (``guest_access``), which a guest process reads through the view
  ``guest.preferences``; checked before each saving route's handler (``iirp.access.guest_gate``)
  and before the worker takes a request (``iirp.guest.requests``).
- clearing every guest's data is ``iirp.guest.cleanup.purge(everything=True)``.
"""
from datetime import datetime

from sqlalchemy import func, select

from iirp import stored_preferences
from iirp.db import session
from iirp.guest import DAILY_REQUESTS, MAX_GUEST_JOBS, MAX_SANDBOXES
from iirp.guest.requests import ALL, ET, OPEN, guest_jobs
from iirp.models import GuestRequest, GuestSandbox, GuestUsage, Preferences

KEY = "guest_access"
LABEL_DIGITS = 6


def paused(s) -> bool:
    """Whether the owner has paused guests' saving."""
    row = stored_preferences.saved(s)
    return bool((((row.values if row else None) or {}).get(KEY) or {}).get("paused"))


def saving_paused() -> bool:
    """``paused`` in a session of its own, for the gate."""
    with session() as s:
        return paused(s)


def pause(value: bool):
    from iirp.jobs.batches import defaults

    with session() as s, s.begin():
        defaults(s)
        row = s.get(Preferences, 1, with_for_update=True)
        if paused(s) != value:
            row.values = {**(row.values or {}), KEY: {"paused": value}}
            row.version += 1


def overview(s, enabled: bool) -> dict:
    """The guest entry's counts; ``enabled``: whether this instance serves one."""
    used = dict(s.execute(select(GuestUsage.principal, GuestUsage.count).where(
        GuestUsage.day == datetime.now(ET).date(), GuestUsage.kind == ALL)).all())
    waiting = dict(s.execute(select(GuestRequest.sandbox_id, func.count()).where(
        GuestRequest.status.in_(OPEN)).group_by(GuestRequest.sandbox_id)).all())
    sandboxes = s.scalars(select(GuestSandbox).where(GuestSandbox.expires_at > func.now())
                          .order_by(GuestSandbox.created_at, GuestSandbox.id)).all()
    return {
        "enabled": enabled, "paused": paused(s),
        "limits": {"guests": MAX_SANDBOXES, "daily": DAILY_REQUESTS, "jobs": MAX_GUEST_JOBS},
        "asked_today": len(used), "requests_today": sum(used.values()), "jobs": guest_jobs(s),
        "guests": [{"label": row.principal[:LABEL_DIGITS], "started_at": row.created_at,
                    "expires_at": row.expires_at, "requests_today": used.get(row.principal, 0),
                    "open_requests": waiting.get(row.id, 0)} for row in sandboxes],
    }
