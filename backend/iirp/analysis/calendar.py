"""Exchange-session selection; no network calls and no weekday approximations.

Dates denote exchange-local session labels. Timestamp inputs without an offset
are explicitly interpreted as America/New_York (the SEC acceptance convention).
Callers handling another source must convert its timestamp before using it.
"""

from datetime import date, datetime, timedelta
from functools import lru_cache
from importlib.metadata import version
from typing import NamedTuple
from zoneinfo import ZoneInfo

import exchange_calendars as xcals

ET = ZoneInfo("America/New_York")
# The NYSE calendar's names of its regular holidays and early closes, by a key of ours
# (named in the locales, ``market_day.<key>``).
HOLIDAY_KEYS = {
    "New Year's Day": "new_year", "Dr. Martin Luther King Jr. Day": "mlk",
    "Washington's Birthday": "presidents", "President's Day": "presidents",
    "Good Friday": "good_friday", "Memorial Day": "memorial",
    "Juneteenth National Independence Day": "juneteenth", "July 4th": "independence",
    "Labor Day": "labor", "Thanksgiving": "thanksgiving", "Christmas": "christmas",
    "Black Friday": "after_thanksgiving", "Christmas Eve": "christmas_eve",
    "Mondays, Tuesdays, and Thursdays Before Independence Day": "before_independence",
    "Wednesdays Before Independence Day including and after 2013": "before_independence"}


@lru_cache(maxsize=32)
def _calendar(name: str, first_year: int, last_year: int):
    # Explicit bounds avoid exchange_calendars' rolling default history window.
    return xcals.get_calendar(
        name,
        start=f"{first_year:04d}-01-01",
        end=f"{last_year:04d}-12-31",
    )


def _decades(start: date, end: date) -> tuple[int, int]:
    first = max(1, start.year - 1)
    last = min(9999, end.year + 1)
    return max(1, first // 10 * 10), min(9999, (last // 10 + 1) * 10 - 1)


def _for_range(start: date, end: date, name: str):
    # Reuse one exchange calendar for nearby queries. The wider bounds change
    # only construction cost; sessions_in_range still applies the exact dates.
    return _calendar(name, *_decades(start, end))


@lru_cache(maxsize=32)
def _holiday_names(name: str, first_year: int, last_year: int) -> dict[date, str]:
    """The regular holidays of the calendar's whole decades, by day; computing them is the
    slow part of ``closures``, so they are kept with the calendar."""
    named = _calendar(name, first_year, last_year).regular_holidays.holidays(
        f"{first_year:04d}-01-01", f"{last_year:04d}-12-31", return_name=True)
    return {stamp.date(): label for stamp, label in named.items()}


def calendar_version() -> str:
    return f"exchange-calendars/{version('exchange-calendars')}"


def sessions(start: date, end: date, calendar: str = "XNYS") -> list[date]:
    """Inclusive range of actual exchange sessions, including early closes."""
    if start > end:
        return []
    cal = _for_range(start, end, calendar)
    return cal.sessions_in_range(start.isoformat(), end.isoformat()).date.tolist()


def session_bounds(day: date, calendar: str = "XNYS") -> tuple[datetime, datetime]:
    """Return timezone-aware actual open/close; reject non-session dates."""
    cal = _for_range(day, day, calendar)
    label = day.isoformat()
    return (
        cal.session_open(label).to_pydatetime().astimezone(ET),
        cal.session_close(label).to_pydatetime().astimezone(ET),
    )


def closures(start: date, end: date, calendar: str = "XNYS") -> dict[date, str | None]:
    """Weekdays in the inclusive range without a session, each with the name of its regular
    holiday, or None for a closure off the regular schedule (such as a day of mourning)."""
    if start > end:
        return {}
    open_days = set(sessions(start, end, calendar))
    names = _holiday_names(calendar, *_decades(start, end))
    days = (start + timedelta(days=n) for n in range((end - start).days + 1))
    return {day: names.get(day) for day in days if day.weekday() < 5 and day not in open_days}


class MarketDay(NamedTuple):
    """A weekday the NYSE does not trade its usual hours. ``kind``: closed, or early_close with
    ``close``, its closing time (US Eastern). ``holiday``: a value of ``HOLIDAY_KEYS``, or None
    for a day off the regular schedule or one named otherwise."""
    day: date
    kind: str
    holiday: str | None
    close: datetime | None = None


@lru_cache(maxsize=8)
def _early_closes(first_year: int, last_year: int) -> dict[date, str | None]:
    """The NYSE's early closes of the calendar's whole decades, by day, each with its name."""
    cal = _calendar("XNYS", first_year, last_year)
    span = f"{first_year:04d}-01-01", f"{last_year:04d}-12-31"
    names = {stamp.date(): label for _time, rules in cal.special_closes
             for stamp, label in rules.holidays(*span, return_name=True).items()}
    return {stamp.date(): names.get(stamp.date()) for stamp in cal.early_closes}


def market_days(start: date, end: date) -> list[MarketDay]:
    """The NYSE's weekday closures and early closes in the inclusive range, in date order."""
    if start > end:
        return []
    found = [MarketDay(day, "closed", HOLIDAY_KEYS.get(name))
             for day, name in closures(start, end).items()]
    found += [MarketDay(day, "early_close", HOLIDAY_KEYS.get(name), session_bounds(day)[1])
              for day, name in _early_closes(*_decades(start, end)).items() if start <= day <= end]
    return sorted(found)


@lru_cache(maxsize=32)
def _bounds(name: str) -> tuple[date | None, date | None]:
    """The first and last day a calendar knows; None where it has no bound."""
    cal = xcals.get_calendar(name)
    return tuple(stamp.date() if stamp is not None else None
                 for stamp in (cal.bound_min(), cal.bound_max()))


@lru_cache(maxsize=32)
def _bounded(name: str, first_year: int, last_year: int):
    # Whole years as the cache key, cut to the calendar's own bounds (XSHG ends in 2026).
    low, high = _bounds(name)
    first, last = date(first_year, 1, 1), date(last_year, 12, 31)
    return xcals.get_calendar(name, start=max(first, low or first).isoformat(),
                              end=min(last, high or last).isoformat())


def closed_sessions(start: date, end: date, own: str, calendar: str = "XNYS") -> set[date]:
    """Sessions of ``calendar`` in the inclusive range that are not sessions of ``own``, another
    exchange's calendar, within the dates ``own`` knows; outside them none is known closed."""
    low, high = _bounds(own)
    first, last = max(start, low or start), min(end, high or end)
    if first > last:
        return set()
    cal = _bounded(own, first.year, last.year)
    # The first and last sessions, not the bounds, limit what a range may ask for.
    first, last = max(first, cal.first_session.date()), min(last, cal.last_session.date())
    if first > last:
        return set()
    open_days = cal.sessions_in_range(first.isoformat(), last.isoformat())
    return set(sessions(first, last, calendar)) - {stamp.date() for stamp in open_days}


def next_session(day: date, calendar: str = "XNYS", *, inclusive: bool = True) -> date:
    cursor = day if inclusive else day + timedelta(days=1)
    while True:
        candidates = sessions(cursor, cursor + timedelta(days=31), calendar)
        if candidates:
            return candidates[0]
        cursor += timedelta(days=32)


def previous_session(day: date, calendar: str = "XNYS", *, inclusive: bool = False) -> date:
    cursor = day if inclusive else day - timedelta(days=1)
    while True:
        candidates = sessions(cursor - timedelta(days=31), cursor, calendar)
        if candidates:
            return candidates[-1]
        cursor -= timedelta(days=32)


def session_window(anchor: date, before: int, after: int, calendar: str = "XNYS") -> list[date]:
    """Exactly ``before + 1 + after`` sessions around an actual session."""
    if before < 0 or after < 0:
        raise ValueError("Session counts must be nonnegative")
    if not sessions(anchor, anchor, calendar):
        raise ValueError(f"{anchor} is not a {calendar} session")
    span = max(31, (before + after + 1) * 2)
    while True:
        days = sessions(anchor - timedelta(days=span), anchor + timedelta(days=span), calendar)
        index = days.index(anchor)
        if index >= before and len(days) - index - 1 >= after:
            return days[index - before : index + after + 1]
        span *= 2


def as_et(value: str | datetime) -> datetime:
    stamp = (
        datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    )
    return stamp.replace(tzinfo=ET) if stamp.tzinfo is None else stamp.astimezone(ET)


def last_completed_session(as_of: datetime | None = None, calendar: str = "XNYS") -> date:
    """Use the actual exchange close, including holidays, DST and early close."""
    stamp = as_et(as_of) if as_of is not None else datetime.now(ET)
    day = stamp.date()
    if sessions(day, day, calendar) and stamp >= session_bounds(day, calendar)[1]:
        return day
    return previous_session(day, calendar)


def completed_through(today: date | None = None, calendar: str = "XNYS") -> date:
    """Explicit historical dates mean end-of-day; real today never assumes close.

    Future test dates are not a source of future facts: the clock still bounds
    the result. For deterministic clock tests use ``last_completed_session``.
    """
    now = datetime.now(ET)
    if today is not None and today < now.date():
        return previous_session(today, calendar, inclusive=True)
    return last_completed_session(now, calendar)


def reaction_session(
    announced_at: str | datetime | None,
    *,
    announced_date: str | date | None = None,
    time_precision: str = "exact",
    calendar: str = "XNYS",
) -> dict:
    """Resolve R and B, retaining date-only/intraday observations as ineligible."""
    date_only_input = isinstance(announced_at, str) and len(announced_at) == 10
    stamp = as_et(announced_at) if announced_at is not None and not date_only_input else None
    event_date = (
        date.fromisoformat(announced_date) if isinstance(announced_date, str) else announced_date
    )
    if date_only_input and event_date is None:
        event_date = date.fromisoformat(announced_at)
    date_conflict = stamp is not None and event_date is not None and stamp.date() != event_date
    event_date = stamp.date() if stamp is not None else event_date
    if event_date is None:
        return {
            "reaction_date": None,
            "baseline_date": None,
            "opening_attribution": False,
            "status": "missing_event_date",
        }
    is_session = bool(sessions(event_date, event_date, calendar))
    precise = time_precision in {"exact", "before_open", "after_close"}
    intraday = time_precision == "intraday"
    category_conflict = False
    if stamp is not None and is_session:
        opening, closing = session_bounds(event_date, calendar)
        category_conflict = (time_precision == "before_open" and stamp >= opening) or (
            time_precision == "after_close" and stamp < closing
        )
    reaction = next_session(event_date, calendar)
    if time_precision == "after_close" and is_session:
        reaction = next_session(event_date, calendar, inclusive=False)
    elif time_precision == "exact":
        if stamp is None:
            precise = False
        elif is_session:
            opening, closing = session_bounds(event_date, calendar)
            if stamp >= closing:
                reaction = next_session(event_date, calendar, inclusive=False)
            elif stamp >= opening:
                intraday = True
                precise = False
    if time_precision in {"date_only", "conflict", "intraday"}:
        precise = False
    if date_conflict or category_conflict:
        precise = False
    return {
        "reaction_date": reaction.isoformat(),
        "baseline_date": previous_session(reaction, calendar).isoformat(),
        "opening_attribution": precise,
        "status": "conflicting_event_time"
        if date_conflict or category_conflict
        else "intraday_observation"
        if intraday
        else ("available" if precise else "unconfirmed_event_time"),
    }


def next_regular_open_after(value: str | datetime, calendar: str = "XNYS") -> date:
    stamp = as_et(value)
    candidate = next_session(stamp.date(), calendar)
    if session_bounds(candidate, calendar)[0] <= stamp:
        candidate = next_session(candidate, calendar, inclusive=False)
    return candidate
