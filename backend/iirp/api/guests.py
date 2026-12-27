"""The owner's view of the guest entry: counts only, a pause switch and clearing it all
(``iirp.guest.owner``). Guests reach none of these."""
from datetime import datetime

from fastapi import APIRouter

from iirp.access import owner_only
from iirp.api.schemas import Output, Strict
from iirp.config import settings
from iirp.db import session

router = APIRouter(prefix="/api/v1/guest")


class GuestOverviewLimits(Output):
    """Guests with saved data at a time, one guest's counted requests a US Eastern day, and the
    active jobs all guests' requests hold together."""
    guests: int
    daily: int
    jobs: int


class GuestStatistics(Output):
    """One guest with saved data. ``label``: the first digits of their identity's hash;
    ``started_at``: their first save; ``expires_at``: when all of it is cleared."""
    label: str
    started_at: datetime
    expires_at: datetime
    requests_today: int
    open_requests: int


class GuestOverview(Output):
    """``enabled``: this instance serves a guest entry. ``asked_today``: guests who made a
    counted request this US Eastern day, whether or not their data is still there."""
    enabled: bool
    paused: bool
    limits: GuestOverviewLimits
    asked_today: int
    requests_today: int
    jobs: int
    guests: list[GuestStatistics]


class GuestPauseInput(Strict):
    paused: bool


def _overview():
    from iirp.guest.owner import overview

    with session() as s:
        # The guest database role logs in only while the entry is on (``iirp.dbroles``).
        return overview(s, bool(settings().guest_db_password))


@router.get("/overview", response_model=GuestOverview)
@owner_only
def read_guests():
    return _overview()


@router.put("/pause", response_model=GuestOverview)
def pause_guests(body: GuestPauseInput):
    from iirp.guest.owner import pause

    pause(body.paused)
    return _overview()


@router.post("/clear", response_model=GuestOverview)
def clear_guests():
    """Clear what every guest saved, unexpired too: out of their sight at once."""
    from iirp.guest.cleanup import purge

    purge(everything=True)
    return _overview()
