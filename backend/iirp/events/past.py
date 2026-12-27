"""A stock's past earnings releases and how it moved on each one's reaction day.

Local records only, asking no source: the company's saved 8-K filings with item 2.02
(``verify.local_records``) and the saved Yahoo earnings dates with their EPS figures. A Yahoo
release within one trading day of a filing is the same one; one without a filing stands alone.

Companies file item 2.02 for more than their results (delivery figures, preliminary results, a
restated year). Of releases that each come within ``RUN_DAYS`` of the next one, one stands for
the results: the latest that carries an EPS figure, else the latest. A filing that close before
the next expected release, and without an EPS figure, is no results yet.

The move is the reaction day's close against the close before it (``event_windows``): a release
after the close counts on the next session. A release whose session is not known, or without both
closes, is listed without a move.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from statistics import median

from sqlalchemy import select

from iirp.analysis.calendar import ET, previous_session
from iirp.analysis.event_windows import _change, _number, expectations, reaction_day
from iirp.events.dates import announcement_time, trading_distance
from iirp.events.verify import local_records
from iirp.market.cache import display_cache, price_bars
from iirp.models import EarningsSource, Security, now
from iirp.watchlist_marks import next_earnings

LIMIT = 8
RUN_DAYS = 45
# Quarters enough for ``LIMIT`` with the filings between them.
REACH = timedelta(days=3 * 366)
# Moves enough for a typical size.
LEAST = 4
SESSIONS = {"before_open": "pre", "during": "during", "after_close": "post"}


def _yahoo(s, codes, first, last):
    """Day → the saved Yahoo release of that day, the newest snapshot's when several name it."""
    found = {}
    for records in s.scalars(select(EarningsSource.data["records"]).where(
            EarningsSource.provider == "yahoo", EarningsSource.symbol.in_(codes))
            .order_by(EarningsSource.fetched_at)):
        for record in records or []:
            day, stamp, session = announcement_time(record.get("announced_at"))
            if day and first <= day <= last:
                found[day] = {"date": day, "announced_at": stamp, "session": session,
                              "earnings": record.get("earnings") or {}}
    return found


def _releases(filings, yahoo):
    """The filings with the Yahoo figures of the same release, and the Yahoo releases left over."""
    releases = [{"date": row["date"], "announced_at": row.get("announced_at"),
                 "session": row["session"], "earnings": {}, "url": row.get("source_url")}
                for row in filings]
    for day, record in yahoo.items():
        near = [(trading_distance(row["date"], day), row) for row in releases if row["url"]]
        apart, row = min(near, key=lambda item: item[0], default=(None, None))
        if row is None or apart > 1:
            releases.append({**record, "url": None})
            continue
        row["earnings"] = record["earnings"]
        if row["session"] == "unknown" and record["date"] == row["date"]:
            row.update(session=record["session"], announced_at=record["announced_at"])
    return sorted(releases, key=lambda row: row["date"])


def _reported(row):
    return row["earnings"].get("eps_actual") is not None


def _results(releases, coming):
    """One release per run of close ones, oldest first; ``coming``: the next expected day."""
    runs = []
    for row in releases:
        day = date.fromisoformat(row["date"])
        if runs and (day - date.fromisoformat(runs[-1][-1]["date"])).days <= RUN_DAYS:
            runs[-1].append(row)
        else:
            runs.append([row])
    chosen = [next((row for row in reversed(run) if _reported(row)), run[-1]) for run in runs]
    if chosen and coming and not _reported(chosen[-1]) \
            and (coming - date.fromisoformat(chosen[-1]["date"])).days <= RUN_DAYS:
        chosen.pop()
    return chosen


def _closes(s, codes, first):
    """Session → close, from the bars the stock's charts read."""
    security = s.scalar(select(Security).where(Security.symbol.in_(codes))
                        .order_by(Security.id).limit(1))
    cache = display_cache(s, security.id) if security else None
    bars = price_bars(s, security.id, cache.id, ranges=[(first, date.max)])[0] if cache else []
    return {date.fromisoformat(bar["date"]): _number(bar["close"])
            for bar in bars if bar.get("status") == "VALID"}


def past_earnings(s, symbol, at=None):
    """``{items, typical_move, moves}``: the last ``LIMIT`` releases, newest first; the median
    size of their moves with how many there are, None below ``LEAST``."""
    at = at or now()
    today = at.astimezone(ET).date()
    code = symbol.strip().upper()
    codes = list(dict.fromkeys([code, code.replace(".", "-"), code.replace("-", ".")]))
    first, last = (today - REACH).isoformat(), today.isoformat()
    local = next((found for key in codes if (found := local_records(s, key))), None)
    filings = [row for row in (local or {"records": []})["records"] if first <= row["date"] <= last]
    # A release still to come today has a time ahead of now.
    yahoo = {day: row for day, row in _yahoo(s, codes, first, last).items()
             if datetime.fromisoformat(row["announced_at"]) <= at}
    coming = next_earnings(s, symbol, at=at)
    chosen = _results(_releases(filings, yahoo), coming and coming["day"])[-LIMIT:][::-1]
    closes = _closes(s, codes, date.fromisoformat(chosen[-1]["date"]) - timedelta(days=10)) \
        if chosen else {}
    items = []
    for row in chosen:
        session = SESSIONS.get(row["session"])
        reaction = reaction_day(row["date"], row["session"]) if session else None
        change = _change(closes.get(previous_session(reaction)), closes.get(reaction)) \
            if reaction else None
        group = expectations(row)["surprise_group"]
        items.append({"day": row["date"], "at": row["announced_at"] if session else None,
                      "session": session, "reaction_day": reaction, "change": change,
                      "eps_actual": row["earnings"].get("eps_actual"),
                      "eps_estimate": row["earnings"].get("eps_estimate"),
                      "surprise": None if group == "no_data" else group, "source_url": row["url"]})
    moves = [abs(Decimal(item["change"])) for item in items if item["change"] is not None]
    return {"items": items, "moves": len(moves),
            "typical_move": str(median(moves)) if len(moves) >= LEAST else None}
