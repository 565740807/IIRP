"""The saved preferences (``user_preferences``: one row of JSON sections) as this process reads them.

The row holds the display settings, the SEC contact, the notification settings and each optional
feature's own section together. An owner process reads the row itself. A guest process
(``iirp.access.guest``) reads the view ``guest.preferences`` instead: the same columns, holding
only the sections declared fit for guests, so any other section is absent and its reader falls
back to its default, as on a new instance. Writes lock the row itself and are the owner's alone.
"""

from dataclasses import dataclass

from sqlalchemy import Column, Integer, MetaData, Table, select
from sqlalchemy.dialects.postgresql import JSONB

from iirp.access import guest
from iirp.models import Preferences

# Outside the models' metadata: the view is set up at startup with the guest role, not by a
# migration.
VIEW = Table("preferences", MetaData(), Column("id", Integer, primary_key=True),
             Column("values", JSONB), Column("version", Integer), schema="guest")


@dataclass(frozen=True)
class ViewedPreferences:
    values: dict
    version: int


def table():
    """The table a SQL expression reads the preferences from: the row's own, or the guest view
    (same columns)."""
    return VIEW if guest() else Preferences.__table__


def saved(s):
    """The saved preferences (``values``, ``version``), or None before any are saved."""
    if not guest():
        return s.get(Preferences, 1)
    row = s.execute(select(VIEW.c["values"], VIEW.c.version).where(VIEW.c.id == 1)).first()
    return ViewedPreferences(row[0] or {}, row[1]) if row else None
