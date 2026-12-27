"""Calendar events by sector: how each sector ETF did against SPY in every calendar event window.

The events, their windows and the sessions come from ``iirp.analysis.calendar_events`` unchanged
(the built-in groups and those an installed feature adds). For each event and sector ETF, a
window's excess is the ETF's change minus SPY's over the same window (the last session's close
against the close of the session before the window, as the calendar events count it); windows
missing a bar of either code, and windows still running, are left out. A cell gives the median
excess, how many windows (n), how many were ahead of SPY and how many were up, and marks n below
10 as a small sample.

Years start with 1999 (the sector SPDRs began trading in December 1998), the ETF's first complete
stored year and the event's own first year, whichever is latest; a year is the one the calendar
events page labels the window with. An ETF with a comparable start in config/sector-map.toml
(``comparable_from``: XLRE, XLC, filled by later sector reshuffles) counts the windows beginning
on or after it, from that start's year rather than its first complete year. Prices are read from
the long-term daily store only: one read per code, every window cut from it in memory. The table
is kept in this process for 24 hours and redone when a code's series changes or a session
completes. Nothing here asks a provider.
"""

import statistics
import threading
from datetime import date, datetime

from sqlalchemy import select

from iirp.analysis import calendar_events as calendar
from iirp.analysis.sectors import chart_rows, comparable_starts
from iirp.models import LongPriceSeries, now

BENCHMARK = "SPY"
FIRST_YEAR = 1999
PLACES = calendar.PLACES


def _complete(event, bars, days, cutoff: date, first: int | None) -> dict[tuple, tuple]:
    """The event's finished windows for one code: (first session, last session) → (the
    window's year as the calendar events label it, its change)."""
    return {(item["start"], item["end"]): (item["year"], item["change"])
            for item in calendar.event_windows(event, bars, days, cutoff, first)
            if not item["running"]}


def _first(event, bars, start: date | None = None) -> int | None:
    """The first year counted: 1999, the event's first year and the code's first complete year
    (or, for an ETF with a comparable start, that start's year: its windows from that day on
    count even when it began trading earlier in the year), whichever is latest."""
    found = bars.first_year()
    if found is None:
        return None
    return max(FIRST_YEAR, event.first_year, start.year if start is not None else found)


def cell(changes: dict[tuple, tuple], benchmark: dict[tuple, tuple],
         start: date | None = None) -> dict | None:
    """One ETF's windows of one event against SPY's same windows."""
    kept = [(year, change, change - benchmark[span][1]) for span, (year, change) in changes.items()
            if span in benchmark and (start is None or span[0] >= start)]
    if not kept:
        return None
    excess = [value for _, _, value in kept]
    years = [year for year, _, _ in kept]
    return {"n": len(kept), "median": round(statistics.median(excess), PLACES),
            "beat": sum(value > 0 for value in excess),
            "up": sum(change > 0 for _, change, _ in kept),
            "first_year": min(years), "last_year": max(years),
            "small_sample": len(kept) < calendar.SMALL_SAMPLE}


def table(etfs: list[dict], bars: dict, cutoff: date, found, starts: dict[str, date]) -> list[dict]:
    """Every group's events with one cell per ETF (None without a window to compare)."""
    spy = bars.get(BENCHMARK)
    days = calendar.session_list(spy, calendar.calendar_sessions(cutoff)) if spy else None
    output = []
    for group in found:
        events = []
        for event in group.events:
            benchmark = _complete(event, spy, days, cutoff, _first(event, spy)) if spy else {}
            cells = []
            for row in etfs:
                own = bars.get(row["etf"])
                start = starts.get(row["etf"])
                changes = _complete(event, own, days, cutoff, _first(event, own, start)) \
                    if own is not None and benchmark else {}
                cells.append(cell(changes, benchmark, start))
            events.append({"key": event.key, "cells": cells})
        output.append({"key": group.key, "events": events})
    return output


# --- reads ---------------------------------------------------------------------------------

_memory: dict[tuple, tuple[datetime, dict]] = {}
_memory_lock = threading.Lock()
# One table is computed at a time; a second reader waits for it and takes the kept result.
_building = threading.Lock()


def forget() -> None:
    with _memory_lock:
        _memory.clear()


def _recall(key: tuple, at: datetime) -> tuple[datetime, dict] | None:
    with _memory_lock:
        found = _memory.get(key)
    return found if found and found[0] + calendar.LIFETIME > at else None


def _remember(key: tuple, at: datetime, value: dict) -> None:
    with _memory_lock:
        _memory.clear()  # Only the newest table is worth keeping.
        _memory[key] = (at, value)


def read_sector_events(s, *, at: datetime | None = None) -> dict:
    """The calendar events by sector table, from local prices."""
    from iirp.market.long_prices import final_session, guest_hidden

    at = at or now()
    etfs = chart_rows("sector")
    symbols = [row["etf"] for row in etfs] + [BENCHMARK]
    rows = list(s.scalars(select(LongPriceSeries).where(
        LongPriceSeries.symbol.in_(symbols), LongPriceSeries.active.is_(True),
        LongPriceSeries.fetched_at.is_not(None))))
    hidden = guest_hidden(s, rows)
    series = {row.symbol: row for row in rows if row.symbol.upper() not in hidden}
    # One cutoff for every code, so a window finished for SPY is finished for each ETF too.
    cutoff = min((calendar.through(row, at) for row in series.values()), default=final_session(at))
    found = calendar.groups()
    starts = comparable_starts()
    key = (cutoff, tuple(sorted((symbol, row.generation, str(row.complete_through),
                                 str(row.fetched_at)) for symbol, row in series.items())),
           tuple(event.key for group in found for event in group.events))
    remembered = _recall(key, at)
    if remembered is None:
        with _building:
            remembered = _recall(key, at)
            if remembered is None:
                # From the year before the first: a 1999 window needs the close before it.
                loaded = {symbol: calendar._load(s, row, cutoff, date(FIRST_YEAR - 1, 1, 1))
                          for symbol, row in series.items()}
                value = {"groups": table(etfs, {symbol: bars for symbol, bars in loaded.items()
                                                if bars.dates}, cutoff, found, starts),
                         "first_dates": {symbol: bars.dates[0] if bars.dates else None
                                         for symbol, bars in loaded.items()},
                         "rows": sum(len(bars.dates) for bars in loaded.values())}
                remembered = (at, value)
                _remember(key, at, value)
    made, value = remembered
    items = [{**row, "status": "available" if value["first_dates"].get(row["etf"]) else "no_prices",
              "first_date": value["first_dates"].get(row["etf"]),
              "comparable_from": starts.get(row["etf"])} for row in etfs]
    return {"benchmark": BENCHMARK,
            "benchmark_status": "available" if value["first_dates"].get(BENCHMARK) else "no_prices",
            "first_year": FIRST_YEAR, "cutoff_date": cutoff, "computed_at": made,
            "expires_at": made + calendar.LIFETIME, "items": items, "groups": value["groups"]}
