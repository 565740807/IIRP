"""Eastern acceptance clock of SEC filings."""
from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def behind_one_offset(stamp: datetime) -> datetime:
    """The instant a submissions stamp stands for when it runs one Eastern offset ahead.

    The same filing's ``acceptanceDateTime`` fetched from SEC at different times can
    use different encodings: true UTC or marked ``Z`` but ahead of the true instant
    by the Eastern offset at that moment. The latter is twice the offset ahead of
    the header's Eastern clock (+8 hours in daylight time, +10 in standard time).
    The stamp alone cannot distinguish them; the filing header or index page can.
    """
    return stamp + stamp.astimezone(ET).utcoffset()


def sec_clock(value):
    """Eastern acceptance time from a submissions stamp known to run one offset ahead.

    Read as UTC such a stamp lands one offset late: a 06:45 ET release would show as
    10:45, mid-session. Values that already carry a numeric offset (filing headers,
    Yahoo) or none at all pass through.
    """
    if not value or not value.endswith("Z"):
        return value
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return behind_one_offset(stamp).astimezone(ET).isoformat()


def acceptance_candidates(value):
    """Both supported readings; a bare submissions Z stamp cannot identify its clock."""
    if not value:
        return []
    return list(dict.fromkeys((value, sec_clock(value))))


def same_acceptance(recorded: datetime, header: datetime) -> bool:
    """Whether a recorded acceptance time stands for the header's instant.

    True for the same instant and for a stamp that is the header instant read one
    Eastern offset ahead (see ``behind_one_offset``); any other difference is a conflict.
    """
    return recorded == header or behind_one_offset(recorded) == header
