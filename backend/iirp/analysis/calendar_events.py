"""Calendar event windows: how a code moved around holidays, seasons and options expirations.

The built-in events are defined in ``config/calendar-events.toml``; an optional feature may add a
group of its own (``extension.CALENDAR_EVENT_GROUPS``: ``EventGroup`` entries), shown after the
built-in groups. Every window is a run of exchange sessions found from the NYSE calendar and the
code's own daily bars, never from weekdays: the calendar from 1970 on (its holiday rules match
the exchange's closures from then), the code's stored sessions before 1970.

For each code and event:

- a window's change is the last session's close against the close of the session before the
  window; a window missing any of these bars is left out, and a window not finished by the
  code's last saved session (``through``: after the close the day's bar is saved only by the
  evening update) is reported as running, outside the statistics;
- the statistics of the complete windows: count, up count with its Wilson 95% interval, median,
  quartiles, mean and mean absolute change, the best and the worst;
- the volatility ratio: each window's root mean square daily return over that of the 250 daily
  returns ending five bars before it, the median over the windows, divided by the same median of
  every window of the same length in the same years (all start days); above 1 the event moved
  more than usual;
- the amplitude ratio: the mean absolute change over that of the same random windows, whose up
  share, median and mean absolute change are given as the baseline.

Years run from the code's first complete stored year, not before 1950 and not before the
event's own first year. Prices are read from the long-term daily store only (split-adjusted,
without dividends), from active series; a guest reads a series kept only for the owner as absent
(``market.long_prices.guest_hidden``). Nothing here asks a provider or creates a job. A code's
computation is kept in this process for 24 hours and redone when the store changes for it or a
session completes.
"""

import bisect
import functools
import math
import statistics
import threading
import tomllib
from array import array
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable, Sequence

from sqlalchemy import select

from iirp.analysis.calendar import ET, sessions
from iirp.analysis.distributions import wilson_interval
from iirp.config import ROOT
from iirp.messages import NotFoundError, UserError, msg
from iirp.models import LongPriceBar, LongPriceSeries, now

CONFIG = ROOT / "config/calendar-events.toml"
EARLIEST_YEAR = 1950
# exchange_calendars' XNYS holidays match the exchange's closures from this day on.
CALENDAR_FROM = date(1970, 1, 1)
DEFAULT_SYMBOLS = ("SPY", "QQQ", "^GSPC")
MAX_SYMBOLS = 4
CONTEXT = 3
UPCOMING_DAYS = 40
# The next window is looked for this many years after the cutoff (an event may come every 4 years).
AHEAD_YEARS = 4
SMALL_SAMPLE = 10
LIFETIME = timedelta(hours=24)
# Normal volatility: the daily returns of bars [first - NORMAL_FROM, first - NORMAL_TO).
NORMAL_FROM, NORMAL_TO, NORMAL_MIN = 255, 5, 120
# Windows whose daily bars a detail gives: the latest ones, fewer for long windows.
SHOWN, SHOWN_LONG, LONG_WINDOW = 30, 10, 40
PLACES = 6


# --- sessions and windows ------------------------------------------------------------------

class Sessions:
    """Exchange sessions in order, with the lookups the event rules use."""

    def __init__(self, days: list[date]):
        self.days = days

    def closed(self, start: date, end: date) -> list[date]:
        """Weekdays without a session in the inclusive range, from 1970 (the calendar's span)."""
        first = max(start, CALENDAR_FROM)
        open_days = set(self.between(first, end))
        return [day for day in (first + timedelta(days=n) for n in range((end - first).days + 1))
                if day.weekday() < 5 and day not in open_days]

    def before(self, day: date, count: int) -> list[date]:
        """The ``count`` sessions before ``day`` (fewer near the start of the list)."""
        index = bisect.bisect_left(self.days, day)
        return self.days[max(0, index - count):index]

    def after(self, day: date, count: int) -> list[date]:
        index = bisect.bisect_right(self.days, day)
        return self.days[index:index + count]

    def between(self, start: date, end: date) -> list[date]:
        return self.days[bisect.bisect_left(self.days, start):bisect.bisect_right(self.days, end)]

    def month(self, year: int, month: int) -> list[date]:
        following = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
        return self.between(date(year, month, 1), following - timedelta(days=1))

    def week(self, day: date) -> list[date]:
        monday = day - timedelta(days=day.weekday())
        return self.between(monday, monday + timedelta(days=4))


@dataclass(frozen=True)
class Window:
    """One occurrence of an event: its sessions and the dates to mark on its chart.
    ``split``: the number of sessions before a holiday, for its single-day figures."""
    label: str
    days: tuple[date, ...]
    marks: tuple[tuple[str, date], ...] = ()
    split: int | None = None


@dataclass(frozen=True)
class EventSpec:
    """An event: ``windows(year, sessions)`` gives its windows of that year."""
    key: str
    group: str
    windows: Callable[[int, Sessions], list[Window]]
    first_year: int = EARLIEST_YEAR
    source: str | None = None
    single_days: bool = False
    barometer: bool = False


@dataclass(frozen=True)
class EventGroup:
    key: str
    events: tuple[EventSpec, ...] = field(default_factory=tuple)


def easter(year: int) -> date:
    """Western Easter Sunday (the anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    weekday = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * weekday) // 451
    month, day = divmod(h + weekday - 7 * m + 114, 31)
    return date(year, month, day + 1)


def nth_weekday(year: int, month: int, weekday: int, nth: int) -> date:
    """The ``nth`` given weekday of the month (``nth`` -1: the last one)."""
    if nth < 0:
        last = (date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)) - timedelta(days=1)
        return last - timedelta(days=(last.weekday() - weekday) % 7)
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7, weeks=nth - 1)


def holiday_date(rules: list[dict], year: int) -> date | None:
    """The nominal date of a holiday in a year by the rule of its era; None before its first."""
    for rule in rules:
        if rule.get("from", year) <= year <= rule.get("until", year):
            if "easter" in rule:
                return easter(year) + timedelta(days=rule["easter"])
            if "day" in rule:
                return date(year, rule["month"], rule["day"])
            return nth_weekday(year, rule["month"], rule["weekday"], rule["nth"])
    return None


def _holiday(item: dict):
    before, after = item.get("before", 3), item.get("after", 3)

    def windows(year: int, days: Sessions) -> list[Window]:
        day = holiday_date(item["dates"], year)
        if day is None:
            return []
        ahead, behind = days.before(day, before), days.after(day, after)
        if len(ahead) < before or len(behind) < after:
            return []
        return [Window(str(year), tuple(ahead + behind), (("holiday", day),), before)]
    return windows


def _month_turn(item: dict):
    def windows(year: int, days: Sessions) -> list[Window]:
        found = []
        for month in item["months"]:
            ending = days.month(year, month)[-item["before"]:]
            nxt = days.month(year + (month == 12), month % 12 + 1)[:item["after"]]
            if len(ending) == item["before"] and len(nxt) == item["after"]:
                label = str(year) if len(item["months"]) == 1 else f"{year}-{month:02d}"
                found.append(Window(label, tuple(ending + nxt)))
        return found
    return windows


def _month_start(item: dict):
    def windows(year: int, days: Sessions) -> list[Window]:
        found = []
        for month in item["months"]:
            first = days.month(year, month)[:item["count"]]
            if len(first) == item["count"]:
                label = str(year) if len(item["months"]) == 1 else f"{year}-{month:02d}"
                found.append(Window(label, tuple(first)))
        return found
    return windows


def _months(item: dict):
    start, end = item["start"], item["end"]

    def windows(year: int, days: Sessions) -> list[Window]:
        last_year = year + (end < start)
        following = date(last_year + 1, 1, 1) if end == 12 else date(last_year, end + 1, 1)
        span = days.between(date(year, start, 1), following - timedelta(days=1))
        label = str(year) if last_year == year else f"{year}/{last_year % 100:02d}"
        return [Window(label, tuple(span))] if span else []
    return windows


def _expiry_week(item: dict):
    later = item.get("weeks_after", 0)

    def windows(year: int, days: Sessions) -> list[Window]:
        found = []
        for month in item["months"]:
            friday = nth_weekday(year, month, 4, 3)
            week = days.week(friday + timedelta(weeks=later))
            if week:
                # Options expire on the Friday, or on the session before it when it is closed.
                expiry = max((day for day in week if day <= friday), default=None)
                marks = (("expiry", expiry),) if not later and expiry else ()
                found.append(Window(f"{year}-{month:02d}", tuple(week), marks))
        return found
    return windows


RULES = {"holiday": _holiday, "month_turn": _month_turn, "month_start": _month_start,
         "months": _months, "expiry_week": _expiry_week}


@functools.lru_cache(maxsize=2)
def built_in(path=CONFIG) -> tuple[EventGroup, ...]:
    """The groups and events of the configuration file, in its order."""
    with open(path, "rb") as source:
        config = tomllib.load(source)
    events = [EventSpec(key=item["key"], group=item["group"], windows=RULES[item["rule"]](item),
                        first_year=max(EARLIEST_YEAR, item.get("first_year", EARLIEST_YEAR)),
                        source=item.get("source"), single_days=item.get("single_days", False),
                        barometer=item.get("barometer", False))
              for item in config["event"]]
    return tuple(EventGroup(group["key"], tuple(event for event in events
                                                if event.group == group["key"]))
                 for group in config["group"])


def groups() -> tuple[EventGroup, ...]:
    """The built-in groups, then each installed feature's own, keys unique across all."""
    from iirp.extensions import provided

    found = (*built_in(), *provided("CALENDAR_EVENT_GROUPS"))
    keys = [event.key for group in found for event in group.events]
    if len(set(keys)) != len(keys) or len({group.key for group in found}) != len(found):
        raise UserError("extensions.registration_conflict", registration="CALENDAR_EVENT_GROUPS",
                        key="key")
    return found


def calendar_sessions(cutoff: date) -> list[date]:
    """NYSE sessions from 1970 to the year after the last one the next windows are looked in."""
    return sessions(CALENDAR_FROM, date(cutoff.year + AHEAD_YEARS + 1, 12, 31))


@functools.lru_cache(maxsize=4)
def _calendar(cutoff: date) -> Sessions:
    return Sessions(calendar_sessions(cutoff))


# --- one code ------------------------------------------------------------------------------

@dataclass
class Bars:
    """A code's valid daily bars through the cutoff. Prices are kept as arrays of doubles (a
    missing open, high or low as NaN) so that the process cache stays small."""
    symbol: str
    dates: list[date]
    open: Sequence[float | None]
    high: Sequence[float | None]
    low: Sequence[float | None]
    close: Sequence[float]
    squares: array = field(init=False)

    def __post_init__(self):
        for name in ("open", "high", "low"):
            setattr(self, name, array("d", (math.nan if value is None else value
                                            for value in getattr(self, name))))
        self.close = array("d", self.close)
        # squares[k] = sum of r_j^2 for j < k, r_j the close-to-close return of bar j (r_0 = 0).
        total, self.squares = 0.0, array("d", [0.0, 0.0])
        for position in range(1, len(self.close)):
            total += (self.close[position] / self.close[position - 1] - 1) ** 2
            self.squares.append(total)

    def position(self, day: date) -> int | None:
        """The index of the bar of this day, or None."""
        index = bisect.bisect_left(self.dates, day)
        return index if index < len(self.dates) and self.dates[index] == day else None

    def first_year(self) -> int | None:
        if not self.dates:
            return None
        first = self.dates[0]
        return max(EARLIEST_YEAR, first.year if (first.month, first.day) <= (1, 7) else first.year + 1)

    def normal_rms(self, first: int) -> float | None:
        """Root mean square of the daily returns well before bar ``first``."""
        low, high = max(1, first - NORMAL_FROM), first - NORMAL_TO
        if high - low < NORMAL_MIN:
            return None
        return math.sqrt((self.squares[high] - self.squares[low]) / (high - low))


def session_list(bars: Bars, calendar: list[date]) -> Sessions:
    """The code's stored sessions before 1970, then the NYSE calendar's."""
    early = [day for day in bars.dates if day < CALENDAR_FROM]
    return Sessions(early + [day for day in calendar if day >= CALENDAR_FROM])


@dataclass(slots=True)
class Measured:
    """One window as measured for a code (kept in the process cache, so without a dictionary per
    window); items read as a dictionary's."""
    label: str
    start: date
    end: date
    running: bool
    length: int
    change: float
    raw_vol: float | None
    path: array
    points: array
    marks: tuple
    split: int | None
    year: int = 0
    vol_ratio: float | None = None

    def __getitem__(self, key: str):
        return getattr(self, key)

    def __setitem__(self, key: str, value) -> None:
        setattr(self, key, value)


def measure(bars: Bars, days: Sessions, window: Window, cutoff: date) -> Measured | None:
    """A window's change, volatility and path; None when a bar is missing or it has not begun."""
    shown = [day for day in window.days if day <= cutoff]
    if not shown:
        return None
    previous = days.before(shown[0], 1)
    points = [bars.position(day) for day in (*previous, *shown)]
    if len(previous) != 1 or any(point is None for point in points):
        return None
    closes = [bars.close[point] for point in points]
    base = closes[0]
    returns = [closes[k] / closes[k - 1] - 1 for k in range(1, len(closes))]
    normal = bars.normal_rms(points[1])
    rms = math.sqrt(sum(value * value for value in returns) / len(returns))
    return Measured(label=window.label, start=shown[0], end=shown[-1],
                    running=len(shown) < len(window.days), length=len(window.days),
                    change=closes[-1] / base - 1, raw_vol=rms / normal if normal else None,
                    path=array("d", (close / base - 1 for close in closes[1:])),
                    points=array("l", points), marks=window.marks, split=window.split)


def quartiles(values: list[float]) -> tuple[float, float, float]:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0], ordered[0], ordered[0]
    low, middle, high = statistics.quantiles(ordered, n=4, method="inclusive")
    return low, middle, high


def baseline(bars: Bars, length: int, start: int) -> dict | None:
    """Every window of ``length`` bars starting at bar ``start`` or later: up share, median and
    mean absolute change, and the median volatility ratio."""
    close, squares = bars.close, bars.squares
    changes, ratios = [], []
    for first in range(max(start, 1), len(close) - length + 1):
        changes.append(close[first + length - 1] / close[first - 1] - 1)
        normal = bars.normal_rms(first)
        if normal:
            rms = math.sqrt((squares[first + length] - squares[first]) / length)
            ratios.append(rms / normal)
    if not changes:
        return None
    return {"length": length, "n": len(changes),
            "up_ratio": sum(value > 0 for value in changes) / len(changes),
            "median": statistics.median(changes),
            "mean_abs": statistics.fmean(abs(value) for value in changes),
            "vol": statistics.median(ratios) if ratios else None}


def summarize(done: list[dict], base: dict | None) -> dict | None:
    if not done:
        return None
    changes = [item["change"] for item in done]
    count, up = len(changes), sum(value > 0 for value in changes)
    low, high = wilson_interval(up, count)
    q25, median, q75 = quartiles(changes)
    vols = [item["raw_vol"] for item in done if item["raw_vol"] is not None]
    mean_abs = statistics.fmean(abs(value) for value in changes)
    best = max(done, key=lambda item: item["change"])
    worst = min(done, key=lambda item: item["change"])
    vol_base = base and base["vol"]
    return {
        "n": count, "up": up, "up_ratio": up / count, "up_low": float(low), "up_high": float(high),
        "median": median, "q25": q25, "q75": q75, "mean": statistics.fmean(changes),
        "mean_abs": mean_abs,
        "vol_ratio": statistics.median(vols) / vol_base if vols and vol_base else None,
        "amplitude_ratio": mean_abs / base["mean_abs"] if base and base["mean_abs"] else None,
        "best": {"label": best["label"], "change": best["change"]},
        "worst": {"label": worst["label"], "change": worst["change"]},
        "first_year": min(item["year"] for item in done),
        "last_year": max(item["year"] for item in done),
        "small_sample": count < SMALL_SAMPLE, "baseline": base,
    }


def _year_range(event: EventSpec, bars: Bars) -> int | None:
    first = bars.first_year()
    return None if first is None else max(first, event.first_year)


def event_windows(event: EventSpec, bars: Bars, days: Sessions, cutoff: date,
                  first: int | None) -> list[Measured]:
    """The event's windows measured for one code, from year ``first`` (none when None) through
    the windows labelled with the year after the cutoff, each with its year."""
    measured = []
    for year in range(first, cutoff.year + 2) if first is not None else ():
        for window in event.windows(year, days):
            item = measure(bars, days, window, cutoff)
            if item is not None:
                item["year"] = year
                measured.append(item)
    return measured


def study_event(event: EventSpec, bars: Bars, days: Sessions, cutoff: date,
                bases: dict | None = None) -> dict:
    """Every window of the event for one code, and their statistics. A window labelled with the
    next year (a New Year's window) may already be running; ``bases`` keeps the random baselines
    of the code's events by length and first bar."""
    first = _year_range(event, bars)
    measured = event_windows(event, bars, days, cutoff, first)
    done = [item for item in measured if not item["running"]]
    base = None
    if done:
        start = next((position for position, day in enumerate(bars.dates) if day.year >= first), 0)
        length = int(statistics.median(item["length"] for item in done))
        bases = {} if bases is None else bases
        if (length, start) not in bases:
            bases[length, start] = baseline(bars, length, start)
        base = bases[length, start]
    vol_base = base["vol"] if base else None
    for item in measured:
        item["vol_ratio"] = item["raw_vol"] / vol_base if item["raw_vol"] is not None and vol_base \
            else None
    running = next((item for item in measured if item["running"]), None)
    return {"windows": measured, "stats": summarize(done, base), "running": running}


def compute_symbol(bars: Bars, cutoff: date, found: tuple[EventGroup, ...]) -> dict:
    days, bases = session_list(bars, calendar_sessions(cutoff)), {}
    events = {event.key: study_event(event, bars, days, cutoff, bases)
              for group in found for event in group.events}
    return {"bars": bars, "days": days, "events": events, "cutoff": cutoff}


# --- figures for one event -----------------------------------------------------------------

def single_days(study: dict, bars: Bars) -> dict | None:
    """The session before a holiday and the session after it, each close to close."""
    figures = {"before": [], "after": []}
    for item in study["windows"]:
        if item["running"] or item["split"] is None:
            continue
        for name, offset in (("before", item["split"]), ("after", item["split"] + 1)):
            point = item["points"][offset]
            previous = item["points"][offset - 1]
            figures[name].append(bars.close[point] / bars.close[previous] - 1)
    if not figures["before"]:
        return None
    return {name: {"n": len(values), "up": sum(value > 0 for value in values),
                   "median": statistics.median(values)} for name, values in figures.items()}


def barometer(study: dict, bars: Bars, days: Sessions, cutoff: date) -> dict | None:
    """After the window rose and after it fell: the years, how many of them the rest of the year
    (the window's year-end close against the close at the end of January) rose, and its median."""
    split = {"up": [], "down": []}
    for item in study["windows"]:
        if item["running"]:
            continue
        year = item["start"].year
        january, december = days.month(year, 1), days.month(year, 12)
        if not january or not december or december[-1] > cutoff:
            continue
        points = [bars.position(january[-1]), bars.position(december[-1])]
        if None in points:
            continue
        rest = bars.close[points[1]] / bars.close[points[0]] - 1
        split["up" if item["change"] > 0 else "down"].append(rest)
    if not split["up"] and not split["down"]:
        return None
    return {name: {"n": len(values), "rest_up": sum(value > 0 for value in values),
                   "rest_median": statistics.median(values) if values else None}
            for name, values in split.items()}


def median_path(study: dict) -> list[dict]:
    paths = [item["path"] for item in study["windows"] if not item["running"]]
    if not paths:
        return []
    length = int(statistics.median(len(path) for path in paths))
    found = []
    for offset in range(length):
        values = [path[offset] for path in paths if len(path) > offset]
        q25, median, q75 = quartiles(values)
        found.append({"offset": offset + 1, "q25": q25, "median": median, "q75": q75})
    return found


def window_bars(item: dict, bars: Bars, days: Sessions) -> dict:
    """The window's daily bars with ``CONTEXT`` bars on each side, against the close before it;
    the dates to mark: closures in that span and the window's own marks."""
    first, last = item["points"][1], item["points"][-1]
    low, high = max(0, first - CONTEXT), min(len(bars.dates) - 1, last + CONTEXT)
    base = bars.close[item["points"][0]]

    def ratio(value):
        return None if value is None or math.isnan(value) else _round(value / base - 1)
    rows = [{"date": bars.dates[k], "open": ratio(bars.open[k]), "high": ratio(bars.high[k]),
             "low": ratio(bars.low[k]), "close": ratio(bars.close[k])} for k in range(low, high + 1)]
    start, end = bars.dates[low], bars.dates[high]
    marks = [{"date": day, "kind": "closed"} for day in days.closed(start, end)]
    marks += [{"date": day, "kind": kind} for kind, day in item["marks"]
              if kind != "holiday" and start <= day <= end]
    return {"lead": first - low, "candles": rows, "marks": marks}


# --- reads ---------------------------------------------------------------------------------

_memory: dict[tuple, tuple[datetime, dict]] = {}
_memory_lock = threading.Lock()
# A code's computation takes at most about 6 MB (^GSPC from 1948, the longest history read).
MEMORY_SIZE = 12


def forget() -> None:
    global _memory
    with _memory_lock:
        _memory = {}


def _remember(key: tuple, at: datetime, value: dict) -> None:
    with _memory_lock:
        for old in [old for old, (made, _) in _memory.items() if made + LIFETIME <= at]:
            del _memory[old]
        while len(_memory) >= MEMORY_SIZE:
            del _memory[min(_memory, key=lambda old: _memory[old][0])]
        _memory[key] = (at, value)


def _recall(key: tuple, at: datetime) -> tuple[datetime, dict] | None:
    with _memory_lock:
        found = _memory.get(key)
    return found if found and found[0] + LIFETIME > at else None


# One computation of a key at a time: a second request for it waits and takes the result.
_building: dict[tuple, threading.Lock] = {}


def _kept(key: tuple, at: datetime, make: Callable[[], dict]) -> tuple[datetime, dict]:
    remembered = _recall(key, at)
    if remembered is not None:
        return remembered
    with _memory_lock:
        lock = _building.setdefault(key, threading.Lock())
    try:
        with lock:
            remembered = _recall(key, at)
            if remembered is None:
                remembered = (at, make())
                _remember(key, at, remembered[1])
            return remembered
    finally:
        with _memory_lock:
            if _building.get(key) is lock:
                del _building[key]


def through(row: LongPriceSeries, at: datetime) -> date:
    """The last session whose bar a code's figures use: the last saved session
    (``long_prices.final_session``), and not past the series' complete bars. After the close the
    day's bar is saved only by the evening update; until then a window reaching today is still
    running, not missing a bar."""
    from iirp.market.long_prices import final_session

    final = final_session(at)
    return min(final, row.complete_through) if row.complete_through else final


def parse_symbols(text: str | None) -> list[str]:
    """Codes from a comma-separated list, upper case, each once, at most ``MAX_SYMBOLS``."""
    if text is None or not text.strip():
        return list(DEFAULT_SYMBOLS)
    found = []
    for part in text.split(","):
        symbol = part.strip().upper()
        if symbol and symbol not in found:
            found.append(symbol)
    if not found or len(found) > MAX_SYMBOLS or any(len(symbol) > 20 for symbol in found):
        raise UserError("analysis.calendar_symbols_invalid", limit=MAX_SYMBOLS)
    return found


def _load(s, row: LongPriceSeries, cutoff: date,
          start: date = date(EARLIEST_YEAR - 2, 1, 1)) -> Bars:
    query = (select(LongPriceBar.session_date, LongPriceBar.open, LongPriceBar.high,
                    LongPriceBar.low, LongPriceBar.close)
             .where(LongPriceBar.cache_id == row.id, LongPriceBar.status == "VALID",
                    LongPriceBar.close.is_not(None),
                    LongPriceBar.session_date.between(start, cutoff))
             .order_by(LongPriceBar.session_date))
    rows = s.execute(query).all()

    def number(value):
        return None if value is None else float(value)
    return Bars(row.symbol, [item.session_date for item in rows], [number(item.open) for item in rows],
                [number(item.high) for item in rows], [number(item.low) for item in rows],
                [float(item.close) for item in rows])


def _studies(s, symbols: list[str], at: datetime,
             found) -> tuple[list[dict], dict, datetime, date]:
    """Each code's state and computation (kept or made now), the oldest computation time and
    the earliest of the codes' last sessions used (``through``)."""
    from iirp.market.long_prices import final_session, guest_hidden

    rows = list(s.scalars(select(LongPriceSeries).where(
        LongPriceSeries.symbol.in_(symbols), LongPriceSeries.active.is_(True),
        LongPriceSeries.fetched_at.is_not(None))))
    # A guest reads a series kept only for the owner (or holding licensed bars) as absent, so
    # the answer never tells which codes the owner watches.
    hidden = guest_hidden(s, rows)
    series = {row.symbol: row for row in rows if row.symbol.upper() not in hidden}
    states, computed, oldest = [], {}, at
    for symbol in symbols:
        row = series.get(symbol)
        if row is None:
            states.append({"symbol": symbol, "status": "not_kept",
                           "message": msg("analysis.calendar_not_kept", symbol=symbol)})
            continue
        cutoff = through(row, at)
        key = (symbol, cutoff, row.generation, str(row.complete_through), str(row.fetched_at),
               tuple(event.key for group in found for event in group.events))
        made, value = _kept(key, at, lambda: compute_symbol(_load(s, row, cutoff), cutoff, found))
        oldest = min(oldest, made)
        bars = value["bars"]
        state = {"symbol": symbol, "status": "available" if bars.dates else "no_prices",
                 "message": None if bars.dates else msg("analysis.calendar_no_prices", symbol=symbol),
                 "first_year": bars.first_year(),
                 "complete_through": row.complete_through, "through": cutoff}
        states.append(state)
        if bars.dates:
            computed[symbol] = value
    used = [state["through"] for state in states if state["symbol"] in computed]
    return states, computed, oldest, min(used, default=final_session(at))


def _next(event: EventSpec, days: Sessions, cutoff: date, today: date) -> dict | None:
    """The event's running window or the next one to begin."""
    coming = [window for year in range(cutoff.year - 1, cutoff.year + AHEAD_YEARS + 1)
              for window in event.windows(year, days) if window.days and window.days[-1] > cutoff]
    if not coming:
        return None
    window = min(coming, key=lambda item: item.days[0])
    running = window.days[0] <= cutoff
    starts_in = (window.days[0] - today).days
    return {"label": window.label, "start": window.days[0], "end": window.days[-1],
            "sessions": len(window.days), "running": running, "starts_in_days": starts_in,
            "upcoming": running or 0 <= starts_in <= UPCOMING_DAYS}


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, PLACES)


def _rounded(value):
    if isinstance(value, float):
        return _round(value)
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_rounded(item) for item in value]
    return value


def _running(item: dict | None) -> dict | None:
    if item is None:
        return None
    return _rounded({"label": item["label"], "start": item["start"], "end": item["end"],
                     "change": item["change"], "sessions": len(item["path"]),
                     "length": item["length"]})


def _event_head(event: EventSpec, days: Sessions, cutoff: date, today: date) -> dict:
    return {"key": event.key, "group": event.group, "source": event.source,
            "first_year": event.first_year, "single_days": event.single_days,
            "barometer": event.barometer, "next": _next(event, days, cutoff, today)}


def read_overview(s, symbols: list[str] | None = None, *, at: datetime | None = None) -> dict:
    """Every event's statistics for each code, grouped, with its next window."""
    at = at or now()
    symbols = symbols or list(DEFAULT_SYMBOLS)
    found = groups()
    states, computed, made, cutoff = _studies(s, symbols, at, found)
    today = at.astimezone(ET).date()
    days = _calendar(cutoff)
    output = []
    for group in found:
        events = []
        for event in group.events:
            cells = [{"symbol": symbol,
                      "stats": _rounded(computed[symbol]["events"][event.key]["stats"]),
                      "running": _running(computed[symbol]["events"][event.key]["running"])}
                     for symbol in symbols if symbol in computed]
            events.append({**_event_head(event, days, cutoff, today), "cells": cells})
        output.append({"key": group.key, "events": events})
    return {"symbols": states, "cutoff_date": cutoff, "computed_at": made,
            "expires_at": made + LIFETIME, "groups": output}


def read_event(s, key: str, symbols: list[str] | None = None, *, at: datetime | None = None) -> dict:
    """One event in full for each code: every window, the latest windows' daily bars, the median
    path, and the single-day or barometer figures where the event has them."""
    at = at or now()
    symbols = symbols or list(DEFAULT_SYMBOLS)
    found = groups()
    event = next((item for group in found for item in group.events if item.key == key), None)
    if event is None:
        raise NotFoundError("analysis.calendar_event_not_found", key=key)
    states, computed, made, cutoff = _studies(s, symbols, at, found)
    today = at.astimezone(ET).date()
    days = _calendar(cutoff)
    output = []
    for symbol in symbols:
        if symbol not in computed:
            continue
        value = computed[symbol]
        study, bars = value["events"][key], value["bars"]
        newest = sorted(study["windows"], key=lambda item: item["start"], reverse=True)
        long = bool(newest) and max(item["length"] for item in newest) > LONG_WINDOW
        limit = SHOWN_LONG if long else SHOWN
        windows = [_rounded({
            "label": item["label"], "year": item["year"], "start": item["start"], "end": item["end"],
            "running": item["running"], "sessions": len(item["path"]), "length": item["length"],
            "change": item["change"], "vol_ratio": item["vol_ratio"], "path": list(item["path"]),
            "bars": window_bars(item, bars, value["days"]) if position < limit else None,
        }) for position, item in enumerate(newest)]
        output.append({
            "symbol": symbol, "stats": _rounded(study["stats"]), "windows": windows,
            "path": _rounded(median_path(study)),
            "single_days": _rounded(single_days(study, bars)) if event.single_days else None,
            "barometer": _rounded(barometer(study, bars, value["days"], value["cutoff"]))
            if event.barometer else None,
        })
    return {"event": _event_head(event, days, cutoff, today), "symbols": states,
            "cutoff_date": cutoff, "computed_at": made, "expires_at": made + LIFETIME,
            "results": output}
