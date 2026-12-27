"""Calendar event windows (``iirp.analysis.calendar_events``): holidays, seasons and options
expirations for a few codes, read from the long-term daily store only. Nothing here asks a
provider or creates a job; a code outside the store is reported, not fetched."""

from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from iirp.access import guest_read
from iirp.api.insider_schemas import Output
from iirp.db import session
from iirp.messages import NotFoundError, UserError

router = APIRouter(prefix="/api/v1/calendar-events")

SYMBOLS = Query(default=None, max_length=200,
                description="Comma-separated codes, at most four; SPY, QQQ and ^GSPC by default.")


class CalendarSymbol(Output):
    symbol: str
    # not_kept: the code has no long-term daily series; no_prices: the series has no bars.
    status: Literal["available", "not_kept", "no_prices"]
    message: str | None = None
    first_year: int | None = None
    complete_through: date | None = None
    # The last session the code's figures use: its last saved session.
    through: date | None = None


class CalendarBaseline(Output):
    """Every window of the same length over the same years, from every start day."""
    length: int
    n: int
    up_ratio: float
    median: float
    mean_abs: float
    vol: float | None = None


class CalendarExtreme(Output):
    label: str
    change: float


class CalendarStats(Output):
    """Changes are ratios (0.0123 is +1.23%) from the close before the window to its last close."""
    n: int
    up: int
    up_ratio: float
    up_low: float
    up_high: float
    median: float
    q25: float
    q75: float
    mean: float
    mean_abs: float
    # Median window volatility over normal, against the same median of random windows.
    vol_ratio: float | None = None
    # Mean absolute change against that of random windows.
    amplitude_ratio: float | None = None
    best: CalendarExtreme
    worst: CalendarExtreme
    first_year: int
    last_year: int
    small_sample: bool
    baseline: CalendarBaseline | None = None


class CalendarRunning(Output):
    """A window not finished by the last completed session, outside the statistics."""
    label: str
    start: date
    end: date
    change: float
    sessions: int
    length: int


class CalendarNext(Output):
    label: str
    start: date
    end: date
    sessions: int
    running: bool
    starts_in_days: int
    # Running, or beginning within 40 days.
    upcoming: bool


class CalendarEventHead(Output):
    key: str
    group: str
    source: str | None = None
    first_year: int
    single_days: bool
    barometer: bool
    next: CalendarNext | None = None


class CalendarCell(Output):
    symbol: str
    stats: CalendarStats | None = None
    running: CalendarRunning | None = None


class CalendarEventRow(CalendarEventHead):
    cells: list[CalendarCell]


class CalendarGroup(Output):
    key: str
    events: list[CalendarEventRow]


class CalendarOverview(Output):
    symbols: list[CalendarSymbol]
    # The earliest of the codes' last sessions used: the page's "data through".
    cutoff_date: date
    computed_at: datetime
    expires_at: datetime
    groups: list[CalendarGroup]


class CalendarCandle(Output):
    """A daily bar as ratios against the close before the window."""
    date: date
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float | None = None


class CalendarMark(Output):
    date: date
    # closed: a weekday without a session; expiry: the options expiration Friday; an optional
    # feature's group may mark days of its own kinds (named by ui.analysis.calendar.detail.mark.*).
    kind: str


class CalendarBars(Output):
    # Candles before the window's first session.
    lead: int
    candles: list[CalendarCandle]
    marks: list[CalendarMark]


class CalendarWindow(Output):
    label: str
    year: int
    start: date
    end: date
    running: bool
    sessions: int
    length: int
    change: float
    vol_ratio: float | None = None
    # Each session's close against the close before the window.
    path: list[float]
    # The latest windows only.
    bars: CalendarBars | None = None


class CalendarPathPoint(Output):
    offset: int
    q25: float
    median: float
    q75: float


class CalendarDay(Output):
    n: int
    up: int
    median: float


class CalendarSingleDays(Output):
    """The session before the holiday and the session after it, each close to close."""
    before: CalendarDay
    after: CalendarDay


class CalendarRest(Output):
    n: int
    rest_up: int
    rest_median: float | None = None


class CalendarBarometer(Output):
    """The rest of the year (end of January to year end) after the window rose or fell."""
    up: CalendarRest
    down: CalendarRest


class CalendarResult(Output):
    symbol: str
    stats: CalendarStats | None = None
    windows: list[CalendarWindow]
    path: list[CalendarPathPoint]
    single_days: CalendarSingleDays | None = None
    barometer: CalendarBarometer | None = None


class CalendarEventDetail(Output):
    event: CalendarEventHead
    symbols: list[CalendarSymbol]
    cutoff_date: date
    computed_at: datetime
    expires_at: datetime
    results: list[CalendarResult]


def _symbols(text: str | None) -> list[str]:
    from iirp.analysis.calendar_events import parse_symbols

    try:
        return parse_symbols(text)
    except UserError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("", response_model=CalendarOverview)
@guest_read
def read_calendar_events(symbols: str | None = SYMBOLS):
    """Every calendar event's statistics for each code, grouped, with its next window."""
    from iirp.analysis.calendar_events import read_overview

    chosen = _symbols(symbols)
    with session() as s:
        return read_overview(s, chosen)


@router.get("/{key}", response_model=CalendarEventDetail)
@guest_read
def read_calendar_event(key: str, symbols: str | None = SYMBOLS):
    """One calendar event in full for each code: every window, the latest windows' daily bars,
    the median path, and the single-day or barometer figures where the event has them."""
    from iirp.analysis.calendar_events import read_event

    chosen = _symbols(symbols)
    with session() as s:
        try:
            return read_event(s, key, chosen)
        except NotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
