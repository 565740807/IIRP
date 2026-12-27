"""How active each ETF is in each month, against its own previous year.

For one ETF and one year's month (the research engine's candle: first session
to last session, every session present):

- activity: the root mean square of the month's daily close-to-close returns
  (the first session against the previous session's close), divided by the
  same over the returns of the sessions 255 to 6 before the month's first
  session (the year before, leaving out the last week);
- volume: the month's mean daily volume divided by the mean daily volume of
  the 250 sessions before the month's first session.

Sessions are counted on the exchange calendar, not along the stored bars: a
return needs the session's close and the previous session's close, so a
missing day takes its returns out of the count rather than stretching the
window. A month needs every session's return and a positive volume; a
baseline needs at least 240 returns (or 240 sessions with a volume), so a year
whose previous year is not in the local store is left out (the first kept
year usually). An ETF whose volume changed scale with a sector reshuffle has a
comparable start (``comparable_from`` in config/sector-map.toml): a volume
baseline that begins before it gives no volume ratio; activity is unaffected.
A month's value is the median over the complete past years (the current year
is reported per year only); 1.00 means the same as the year before's usual.
Prices are split-adjusted daily bars, read from the long-term store only.
"""

import math
import statistics
from datetime import date, timedelta

from iirp.analysis.calendar import sessions

ACTIVITY_SESSIONS = 255
ACTIVITY_GAP = 5
VOLUME_SESSIONS = 250
MIN_BASELINE = 240
# Calendar days before a period's first day that hold the baseline sessions, with room for holidays.
LOOKBACK = timedelta(days=380)


def _ratio_text(value: float | None) -> str | None:
    return None if value is None else f"{value:.10f}"


def _usable(bar: dict) -> bool:
    return bar.get("status") == "VALID" and bar.get("close") is not None and float(bar["close"]) > 0


def _volume(bar: dict | None) -> float | None:
    value = (bar or {}).get("volume")
    return float(value) if value is not None and float(value) > 0 else None


def _running(values: list[float | None]) -> tuple[list[float], list[int]]:
    """Prefix sums and counts of the present values: entry j covers positions before j."""
    sums, counts = [0.0], [0]
    for value in values:
        sums.append(sums[-1] + (value or 0.0))
        counts.append(counts[-1] + (value is not None))
    return sums, counts


class Series:
    """One ETF's valid daily bars on the exchange's sessions, with running sums."""

    def __init__(self, bars: list[dict], calendar: str = "XNYS"):
        stored = {bar["date"]: bar for bar in bars if _usable(bar)}
        days = sessions(date.fromisoformat(min(stored)) - LOOKBACK, date.fromisoformat(max(stored)),
                        calendar) if stored else []
        self.days = [day.isoformat() for day in days]
        self.index = {day: position for position, day in enumerate(self.days)}
        squares = []
        for position, day in enumerate(self.days):
            bar, before = stored.get(day), stored.get(self.days[position - 1]) if position else None
            change = float(bar["close"]) / float(before["close"]) - 1 if bar and before else None
            squares.append(None if change is None else change * change)
        self.squares, self.returns = _running(squares)
        self.volumes, self.traded = _running([_volume(stored.get(day)) for day in self.days])

    def span(self, candle: dict) -> tuple[int, int] | None:
        """Positions of a complete candle's first and last session, every session present."""
        if candle.get("status") != "complete" or candle.get("missing_dates"):
            return None
        first = self.index.get(candle.get("start_date"))
        last = self.index.get(candle.get("end_date"))
        if first is None or last is None:
            return None
        return (first, last) if last - first + 1 == candle.get("expected_sessions") else None

    def _rms(self, low: int, high: int, need: int) -> float | None:
        """Root mean square of the returns at positions ``low`` .. ``high - 1``, when at least
        ``need`` of them are there."""
        count = self.returns[high] - self.returns[low]
        if not count or count < need:
            return None
        return math.sqrt((self.squares[high] - self.squares[low]) / count)

    def activity(self, first: int, last: int) -> float | None:
        month = self._rms(first, last + 1, last - first + 1)
        normal = self._rms(max(0, first - ACTIVITY_SESSIONS), max(0, first - ACTIVITY_GAP),
                           MIN_BASELINE)
        return month / normal if month is not None and normal else None

    def volume(self, first: int, last: int, start: date | None = None) -> float | None:
        days = last - first + 1
        if self.traded[last + 1] - self.traded[first] != days:
            return None
        low = max(0, first - VOLUME_SESSIONS)
        if start is not None and self.days[low] < start.isoformat():
            return None  # The year before is not comparable with the month.
        count = self.traded[first] - self.traded[low]
        if count < MIN_BASELINE:
            return None
        month = (self.volumes[last + 1] - self.volumes[first]) / days
        return month / ((self.volumes[first] - self.volumes[low]) / count)


def _summary(values: list[float]) -> tuple[str | None, int]:
    return (_ratio_text(statistics.median(values)) if values else None), len(values)


def measure(bars: list[dict], study: dict | None, volume_from: date | None = None) -> list[dict]:
    """Each period's median activity and volume ratio, and each year's values, by position.
    ``volume_from``: the first day whose volume is comparable with today's."""
    if study is None:
        return []
    series = Series(bars)
    output = []
    for period in study["periods"]:
        years, activities, volumes = {}, [], []
        for candle in period["years"]:
            span = series.span(candle)
            if span is None:
                continue
            activity, volume = series.activity(*span), series.volume(*span, volume_from)
            years[candle["year"]] = {"activity": _ratio_text(activity),
                                     "volume": _ratio_text(volume)}
            if not candle["current"]:
                activities += [activity] if activity is not None else []
                volumes += [volume] if volume is not None else []
        activity, activity_n = _summary(activities)
        volume, volume_n = _summary(volumes)
        output.append({"activity": activity, "activity_n": activity_n, "volume": volume,
                       "volume_n": volume_n, "years": years})
    return output


def center(measures: dict[str, list[dict]], key: str) -> str | None:
    """The median of every ETF's monthly median: the middle of the table's color scale."""
    values = [float(item[key]) for periods in measures.values() for item in periods
              if item[key] is not None]
    return _ratio_text(statistics.median(values)) if values else None
