"""The idle-window lease: who holds it, who waits in which order and why."""
from datetime import datetime

from fastapi import APIRouter

from iirp.access import owner_only
from iirp.api.schemas import Output
from iirp.db import session
from iirp.jobs import idle

router = APIRouter(prefix="/api/v1/idle-window")


class Participant(Output):
    key: str
    priority: int
    share: float | None = None
    # Seconds of tonight's window it has held the lease.
    used_seconds: float
    waiting: bool
    # Its last reason to wait (outside_window, sec_busy, disk_low, io_pressure, lease_held,
    # lease_queued, lease_share, ...); none while it holds the lease or has nothing to do.
    reason: str | None = None
    reason_at: datetime | None = None


class IdleWindow(Output):
    in_window: bool
    holder: str | None = None
    since: datetime | None = None
    lease_until: datetime | None = None
    participants: list[Participant]


@router.get("", response_model=IdleWindow)
@owner_only
def read_idle_window():
    with session() as s:
        return idle.status(s)
