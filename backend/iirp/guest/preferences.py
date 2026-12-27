"""A guest's own preferences: the ``display`` and ``watchlist`` sections, in their sandbox.

The owner's ``user_preferences`` row holds the same sections; a guest with an identity reads and
writes these instead (``iirp.display``, ``iirp.watchlist``), and a guest without a saved section
reads its default. At most ``MAX_BYTES`` of JSON are kept; the table refuses more, and any other
section.
"""
import json

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from iirp import guest
from iirp.messages import UserError
from iirp.models import GuestPreferences

SECTIONS = ("display", "watchlist")
# The table's own limit (migration 0049); the sections it allows are far smaller.
MAX_BYTES = 16_384


def saved(s):
    """The guest's saved preferences (``values``, ``version``), or None before any are saved."""
    if (found := guest.sandbox(s)) is None:
        return None
    return s.get(GuestPreferences, found.id)


def save(s, section, change):
    """Keep ``change(saved section)`` as the section, unless it returns None; opens the sandbox
    with the first save. Returns the row, written or not."""
    if section not in SECTIONS:
        raise ValueError(f"guests keep no {section} preferences")
    found = guest.open_sandbox(s)
    s.execute(insert(GuestPreferences).values(sandbox_id=found.id, values={}, version=1)
              .on_conflict_do_nothing())
    row = s.scalars(select(GuestPreferences).where(GuestPreferences.sandbox_id == found.id)
                    .with_for_update()).one_or_none()
    if row is None:
        # The cleanup removed the sandbox, expired, after the row was there.
        raise guest.expired()
    value = change((row.values or {}).get(section) or {})
    if value is not None:
        values = {**row.values, section: value}
        if len(json.dumps(values).encode()) > MAX_BYTES:
            raise UserError("guest.preferences_too_large", limit=MAX_BYTES)
        row.values, row.version = values, row.version + 1
        s.flush()
    return row
