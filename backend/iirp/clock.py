"""Keep elapsed durations separate from timezone-local calendar appointments."""
from datetime import date, datetime, time, timedelta, timezone, tzinfo


def elapsed(stamp: datetime, duration: timedelta) -> datetime:
    """Advance an aware instant by real elapsed time, returning UTC."""
    return stamp.astimezone(timezone.utc) + duration


def local_time(day: date, clock: time, zone: tzinfo) -> datetime:
    """Resolve a calendar appointment, choosing the first occurrence of a fold.

    A missing time moves forward by the DST gap (02:30 becomes 03:30 for a
    one-hour gap). Round-tripping through UTC also clears inherited fold bits.
    """
    stamp = datetime.combine(day, clock, zone).replace(fold=0)
    return stamp.astimezone(timezone.utc).astimezone(zone)
