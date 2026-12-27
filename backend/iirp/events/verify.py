"""Compare earnings dates with the SEC 8-K records already kept here.

Saved SEC dates recover their session comparison from a local header by exact
accession. Only new analyses freeze this comparison; old results keep their notes.

Earnings dates come from SEC 8-K Item 2.02 by default; a list pasted from an
AI (no ``date_source``, or ``ai``) is shown as AI-sourced. Each such event is
compared with the 8-K records stored in ``earnings_source`` for its ticker.
Nothing is fetched here: without local records the event
stays ``unchecked`` and the page offers the ordinary 8-K fetch.

The counterpart is the nearest original 8-K 2.02 that is either labelled
with the event's fiscal year and quarter or lies within ``SAME_QUARTER_DAYS``
calendar days; an earlier release of the same quarter never hides a nearer
one. Exchange sessions apart (holidays and weekends roll forward)
and the release session decide the status:

- ``match``: the same session on the same trading day;
- ``near``: the same session, one trading day apart;
- ``review``: more than one trading day apart (reason ``date``), or another
  session (reason ``session``; ``session_unknown`` when the AI gave none);
- ``missing``: local records hold no 8-K 2.02 nearby;
- ``unchecked``: no local records exist, or they were fetched before the event's date.
"""

import copy
import threading
from datetime import date

from sqlalchemy import select

from iirp.events.collection import apply_headers, saved_pages
from iirp.events.dates import ET, announcement_time, merge_dates, trading_distance
from iirp.events.input import conflict_note, read_conflict
from iirp.models import EarningsSource

SAME_QUARTER_DAYS = 45
# Tickers whose records were read last: symbol → (their stored rows' keys, hashes and fetch
# times; the records). Bounded, oldest use dropped first. Web requests and worker threads read
# it at once: its steps run under ``_RECORDS_LOCK``, the database reads outside it.
RECORDS_KEPT = 64
_records = {}
_RECORDS_LOCK = threading.Lock()


def is_ai(event):
    return event.get("date_source") in (None, "", "ai")


def local_records(s, symbol):
    """The ticker's stored 8-K 2.02 releases and the filing dates they cover, or None.

    A result is kept for the ticker's stored rows it came from: a fetch rewrites a row
    with a new source hash and fetch time, and adding or removing a row changes the
    list, so an unchanged list always reads the same records.
    """
    stored = tuple(tuple(row) for row in s.execute(
        select(EarningsSource.provider, EarningsSource.key, EarningsSource.source_hash,
               EarningsSource.fetched_at)
        .where(EarningsSource.symbol == symbol,
               EarningsSource.provider.in_(("sec_page", "sec_document")))
        .order_by(EarningsSource.provider, EarningsSource.key)))
    if not stored:
        return None
    with _RECORDS_LOCK:
        kept = _records.pop(symbol, None)
    found = kept[1] if kept and kept[0] == stored else _read_records(s, symbol)
    with _RECORDS_LOCK:
        _records[symbol] = (stored, found)
        while len(_records) > RECORDS_KEPT:
            del _records[next(iter(_records))]
    return copy.deepcopy(found)


def _read_records(s, symbol):
    """From the rows ``merge_dates`` reads (``saved_pages``), in page order; the covered span
    still starts at the earliest filing date of any form."""
    pages = sorted(saved_pages(s, symbol), key=lambda p: p.key)
    filed = [p.first_filed for p in pages if p.first_filed]
    if not filed:
        return None
    rows = [r for p in pages for r in p.data["rows"]]
    headers = s.execute(
        select(EarningsSource.key, EarningsSource.data["accepted_at_header"].astext)
        .where(EarningsSource.symbol == symbol, EarningsSource.provider == "sec_document")).all()
    apply_headers(rows, dict(headers))
    start = min(filed)
    end = str(max(p.fetched_at for p in pages).astimezone(ET).date())
    fiscal_end = next((p.data["fiscalYearEnd"] for p in sorted(
        pages, key=lambda p: p.fetched_at, reverse=True) if p.data["fiscalYearEnd"]), None)
    records = [r for r in merge_dates(symbol, rows, [], fiscal_end, start, end)
               if r["date_source"] == "sec"]
    return {"start": start, "end": end, "records": records}


def check(event, local):
    # Records fetched before the release cannot speak for it; a nearby unrelated
    # 2.02, such as a deliveries report, must not stand in for the missing one.
    if local is None or event["date"] > local["end"]:
        return {"status": "unchecked", "reasons": []}
    day = date.fromisoformat(event["date"])
    period = (event.get("fiscal_year"), event.get("fiscal_quarter"))
    candidates = []
    for record in local["records"]:
        days = abs((date.fromisoformat(record["date"]) - day).days)
        same_period = all(period) and (record.get("fiscal_year"), record.get("fiscal_quarter")) == period
        if not same_period and days > SAME_QUARTER_DAYS:
            continue
        try:
            apart = trading_distance(event["date"], record["date"])
        except Exception:  # Outside the exchange calendar's range.
            continue
        candidates.append((apart, days, record["date"], record))
    if not candidates:
        return {"status": "missing", "reasons": []}
    apart, _, _, record = min(candidates, key=lambda item: item[:3])
    if record.get("timing_pending"):
        return {"status": "unchecked", "reasons": []}
    session_reason = "session_unknown" if event["session"] == "unknown" else "session"
    reasons = [reason for reason, differs in (("date", apart > 1), (session_reason, record["session"] != event["session"]))
               if differs]
    return {"status": "review" if reasons else "match" if apart == 0 else "near", "reasons": reasons,
            "sessions_apart": apart, "sec_date": record["date"], "sec_session": record["session"],
            "sec_announced_at": record.get("announced_at"), "sec_url": record.get("source_url")}


def manual_sessions(s, events, *, basis=False):
    """Recheck saved SEC sessions by accession, using only permanent local headers.

    The comparison survives clearing its visible warning. Never guess a filing
    from the user's edited date, and never replace the user's session or clock.
    """
    keys = {(e["ticker"], e.get("accession")) for e in events
            if e.get("date_source") in ("sec", "sec_yahoo") and e.get("accession")}
    documents = s.scalars(select(EarningsSource).where(
        EarningsSource.provider == "sec_document",
        EarningsSource.symbol.in_({symbol for symbol, _ in keys}),
        EarningsSource.key.in_({key for _, key in keys}))).all() if keys else []
    headers = {(d.symbol, d.key): d.data.get("accepted_at_header") for d in documents}
    output = []
    for source in events:
        event = dict(source)
        stamp = (headers.get((event["ticker"], event.get("accession")))
                 if event.get("date_source") in ("sec", "sec_yahoo") else None)
        if not stamp:
            output.append(event)
            continue
        _, announced_at, session = announcement_time(stamp)
        saved = read_conflict(event.get("note"))
        note, uncertain = (saved["note"], saved["uncertain"]) if saved else (
            event.get("note"), event.get("uncertain", False))
        event.update(note=note, uncertain=uncertain)
        if event["session"] != session:
            event.update(uncertain=True,
                         note=conflict_note(session, announced_at[11:16], note, uncertain))
        if basis:
            event["source_timing"] = {"session": session, "announced_at": announced_at}
        output.append(event)
    return output


def annotate(s, events, *, manual=True):
    """Copies of earnings events; AI-sourced ones carry ``date_source='ai'`` and ``date_check``."""
    found, output = {}, []
    if manual:
        events = manual_sessions(s, events, basis=True)
    for event in events:
        event = dict(event)
        if is_ai(event):
            if event["ticker"] not in found:
                found[event["ticker"]] = local_records(s, event["ticker"])
            event.update(date_source="ai", date_check=check(event, found[event["ticker"]]))
        output.append(event)
    return output
