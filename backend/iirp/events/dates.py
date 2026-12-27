"""Source-backed earnings dates. SEC acceptance is an observation, not a press-release clock."""

import re
from bisect import bisect_left
from datetime import date, datetime, time
from decimal import Decimal

from iirp.analysis.calendar import next_session, session_bounds, sessions
from iirp.sec.clock import ET, acceptance_candidates


def closing_time(day):
    """Regular close of an exchange day: 13:00 on early-close sessions, otherwise 16:00."""
    return session_bounds(day)[1].time() if sessions(day, day) else time(16)


def announcement_time(value):
    if not value:
        return None, None, "unknown"
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    stamp = stamp.replace(tzinfo=ET) if stamp.tzinfo is None else stamp.astimezone(ET)
    clock = stamp.time()
    session = ("before_open" if clock < time(9, 30)
               else "during" if clock < closing_time(stamp.date()) else "after_close")
    return str(stamp.date()), stamp.isoformat(), session


def submission_time(row):
    """Publish only date/session consensus; exact clocks require a header.

    No issuer-wide clock is inferred from another filing: even adjacent years
    may mix encodings. A conflicting or absent stamp stays pending until its
    own header supplies evidence. filingDate is only an internal sorting key
    when the acceptance date itself is pending.
    """
    readings = [announcement_time(value) for value in acceptance_candidates(row.get("acceptanceDateTime"))]
    dates = {r[0] for r in readings}
    parts = {(r[0], r[2]) for r in readings}
    date_pending = len(dates) != 1
    pending = len(parts) != 1
    day = readings[0][0] if not date_pending else row.get("filingDate")
    stamp = readings[0][1] if len(readings) == 1 else None
    return day, stamp, readings[0][2] if not pending else "unknown", pending, date_pending


def submissions(data):
    """Keep all metadata, including amendments and report periods, across old pages."""
    columns = data.get("filings", {}).get("recent", data)
    rows = [{key: values[i] for key, values in columns.items() if isinstance(values, list) and i < len(values)}
            for i in range(len(columns.get("accessionNumber", [])))]
    return rows


REPORT_FORMS = frozenset({"10-Q", "10-K"})


def report_index(reports):
    """Original 10-Q/K rows with a report period, ordered by (filing date, accession).

    ``fiscal_period`` takes the first of these filed on or after an announcement. A
    ticker's submissions can hold a hundred thousand rows (structured-note issuers), so
    one ordering shared by all of its announcements replaces a full scan per release.
    The sort is stable: rows with the same filing date and accession keep input order.
    """
    ordered = sorted((r for r in reports if r.get("form") in REPORT_FORMS and r.get("reportDate")
                      and isinstance(r.get("filingDate"), str)),
                     key=lambda r: (r["filingDate"], r.get("accessionNumber") or ""))
    return [r["filingDate"] for r in ordered], ordered


def fiscal_period(announcement, reports, fiscal_end, *, index=None):
    """Nearest subsequent original 10-Q/K; 52/53-week years tolerate a month boundary.

    The period must precede the announcement and be no more than 150 days old.
    Fiscal year ends in the next occurrence of the issuer's fiscal-end month;
    rounding the month distance tolerates late/early weekly fiscal boundaries.
    ``index`` is ``report_index(reports)``, passed when one list serves many calls.
    """
    # Filing dates come from the same submissions response and do not depend on
    # its clock encoding. Same-day reports count even after a header replaces
    # the announcement's timestamp with an explicit Eastern offset.
    announced = announcement.get("filingDate")
    if not announced or not re.fullmatch(r"\d{4}", fiscal_end or ""):
        return None, None
    filed, ordered = report_index(reports) if index is None else index
    first = bisect_left(filed, announced)
    if first == len(ordered):
        return None, None
    report = ordered[first]
    period = date.fromisoformat(report["reportDate"])
    if not 0 <= (date.fromisoformat(announced) - period).days <= 150:
        return None, None
    end_month = int(fiscal_end[:2])
    if not 1 <= end_month <= 12:
        return None, None
    # Nearest quarter-end to the declared annual end (weekly calendars can cross months).
    end = date(period.year, end_month, 15)
    delta = (end.year - period.year) * 12 + end.month - period.month
    if delta < -1:
        end = end.replace(year=end.year + 1)
        delta += 12
    quarter = 4 - round(delta / 3)
    if report["form"] == "10-K":
        quarter = 4
    return (end.year, quarter) if 1 <= quarter <= 4 else (None, None)


def trading_distance(a, b):
    a, b = sorted((next_session(date.fromisoformat(a)), next_session(date.fromisoformat(b))))
    return len(sessions(a, b)) - 1


def merge_dates(symbol, sec_rows, yahoo_rows, fiscal_end, start, end):
    """Pair uniquely within one session; ambiguous/unmatched nearby quarters need review.

    Missing dates from one provider remain usable. A same-quarter mismatch within
    45 calendar days is marked on both rows rather than silently joined.
    """
    originals = {r["accessionNumber"]: r for r in sec_rows if r.get("form") == "8-K"
                 and "2.02" in re.split(r"[,;\s]+", str(r.get("items", "")))}
    secs, index = [], report_index(sec_rows)
    for r in originals.values():
        day, stamp, session, pending, date_pending = submission_time(r)
        day = day or r.get("filingDate")
        if day and start <= day <= end:
            year, quarter = fiscal_period(r, sec_rows, fiscal_end, index=index)
            secs.append({"ticker": symbol, "date": day, "session": session, "name": "8-K 2.02",
                         "fiscal_year": year, "fiscal_quarter": quarter, "announced_at": stamp,
                         "timing_pending": pending, "date_pending": date_pending,
                         "source_keys": [r["accessionNumber"]],
                         "uncertain": bool(r.get("source_warning")), "source_warning": r.get("source_warning"),
                         "date_source": "sec", "source_url": r.get("url"), "accession": r["accessionNumber"]})
    ys = {}
    for row in yahoo_rows:
        day, stamp, session = announcement_time(row.get("announced_at"))
        if day and start <= day <= end:
            ys[day] = {**row, "date": day, "announced_at": stamp, "session": session}
    ys = list(ys.values())
    # Build the same exchange-session distances once for this projection. Long
    # look-backs otherwise enumerate years of sessions again for every pair.
    days = {row["date"] for row in [*secs, *ys]}
    anchors = {day: next_session(date.fromisoformat(day)) for day in days}
    ordinals = ({day: i for i, day in enumerate(sessions(min(anchors.values()), max(anchors.values())))}
                if anchors else {})
    matches = {i: [j for j, y in enumerate(ys)
                   if abs(ordinals[anchors[s["date"]]] - ordinals[anchors[y["date"]]]) <= 1]
               for i, s in enumerate(secs)}
    used = set()
    for i, s in enumerate(secs):
        candidates = matches[i]
        if len(candidates) == 1 and sum(candidates[0] in v for v in matches.values()) == 1:
            j = candidates[0]
            used.add(j)
            y = ys[j]
            s["source_keys"].append(f"{symbol}:yahoo:{y['date']}")
            s.update(earnings=y.get("earnings"), eps_surprise=y.get("eps_surprise"),
                     yahoo_fetched_at=y.get("fetched_at"), date_source="sec_yahoo")
        elif candidates or any(abs((date.fromisoformat(y["date"]) - date.fromisoformat(s["date"])).days) <= 45 for y in ys):
            s["uncertain"] = True
    output = secs
    for j, y in enumerate(ys):
        if j in used:
            continue
        output.append({"ticker": symbol, "date": y["date"], "session": y["session"], "name": symbol,
                       "announced_at": y["announced_at"], "date_source": "yahoo", "earnings": y.get("earnings"),
                       "source_keys": [f"{symbol}:yahoo:{y['date']}"],
                       "eps_surprise": y.get("eps_surprise"), "yahoo_fetched_at": y.get("fetched_at"),
                       "uncertain": any(abs((date.fromisoformat(s["date"]) - date.fromisoformat(y["date"])).days) <= 45 for s in secs)})
    return sorted(output, key=lambda r: (r["date"], r["ticker"]), reverse=True)


def drop_uncertain_duplicates(events):
    """Mark ``dropped_duplicate`` on unmatched uncertain rows of a quarter with one certain row.

    Issuers file Item 2.02 for more than the quarterly release (delivery figures, segment
    recasts, restatement notices); such a filing maps to the quarter of the next report but
    pairs with no market release, so it is uncertain. Only those rows are marked: a filing
    matched to a market release, or one carrying EPS, stays even when uncertain. When a
    quarter holds two certain rows, or none, or a kept uncertain row, the
    one-release-per-quarter check still asks the user.
    """
    quarters = {}
    for event in events:
        if event.get("fiscal_year") and event.get("fiscal_quarter"):
            quarters.setdefault((event["fiscal_year"], event["fiscal_quarter"]), []).append(event)
    for rows in quarters.values():
        if len(rows) > 1 and sum(not row.get("uncertain") for row in rows) == 1:
            for row in rows:
                if row.get("uncertain") and _unmatched(row):
                    row["dropped_duplicate"] = True
    return events


def _unmatched(row):
    """A filing date that pairs with no market release and carries no EPS."""
    return row.get("date_source") == "sec" and (row.get("earnings") or {}).get("eps_actual") is None


def yahoo_records(frame, fetched_at):
    output = []
    if frame is None:
        return output
    for stamp, row in frame.iterrows():
        def number(key):
            value = row.get(key)
            return float(value) if value is not None and Decimal(str(value)).is_finite() else None
        output.append({"announced_at": stamp.isoformat(), "fetched_at": fetched_at,
                       "earnings": {"eps_actual": number("Reported EPS"), "eps_estimate": number("EPS Estimate")},
                       "eps_surprise": number("Surprise(%)")})
    return output
