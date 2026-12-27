"""Index membership before recording began, from a public dataset, from 2016 on.

The dataset is unliftedq/index-constitution (MIT licence), read at one pinned commit:
one CSV per index with each company's membership spans (``opt-in``, ``opt-out``, the
first day out). Against fja05680/sp500 (daily lists under the tickers of the time) its
S&P 500 spans from 2016 match apart from ticker names in about 98% of member-days; the
rest are mostly multi-step renames (SYMC, NLOK, GEN) and a few dates.
It lists every span under the company's current ticker (Meta Platforms as META for
its FB years), the ticker Yahoo serves the whole price history under, so a renamed
company is one interval here while the weekly lists record a rename as a removal and
an addition. ``event/us.csv``, its record of renames and delistings, is saved with
each list as a source object.

The import runs once per index, after the first saved list (``needed``): spans that
ended after ``START`` and began before recording are added (``source = "imported"``);
a span still open when recording began extends the interval opened that day, or is
closed on that day when the saved list no longer had the ticker. Members the dataset
does not know keep their observed first day. ``membership_from`` then becomes ``START``.

Those two rules blur the days just before recording began. A current member the
dataset does not know is a member only from that day, though it joined earlier; a
ticker the dataset still lists but the first saved list no longer has is closed on
that day, though it may have left a week or two before. Against lists saved in late
October 2026, the pinned commit had one of each kind in the S&P 500 (VMRK unknown,
EQR still listed) and KHC still listed in the Nasdaq-100.
"""
import csv
import io
from datetime import date

from sqlalchemy import select

from iirp.messages import UserError, msg
from iirp.models import ACTIVE, IndexConstituentState, IndexMembership, Job, Subscription, now

COMMIT = "b724386d375f281fa693032772221f0d2e2a144f"
BASE = f"https://raw.githubusercontent.com/unliftedq/index-constitution/{COMMIT}/"
FILES = {"sp500": "history/sp500.csv", "nasdaq100": "history/nasdaq100.csv"}
EVENTS = "event/us.csv"
START = date(2016, 1, 1)
# A failed download is tried again after this long.
RETRY_HOURS = 24


def _download(client, path):
    with client.stream("GET", BASE + path) as response:
        response.raise_for_status()
        chunks, size = [], 0
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > 5_000_000:
                raise UserError("index.parse_failed", index=path, reason="response_too_large")
            chunks.append(chunk)
    return b"".join(chunks)


def parse(index_name, text):
    """Spans as (ticker, first day, first day out or None) that ended after ``START``."""
    from iirp.market.membership import key
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    if not {"symbol", "opt-in", "opt-out"} <= set(reader.fieldnames or []):
        raise UserError("index.parse_failed", index=index_name, reason="missing_columns")
    spans = []
    for row in reader:
        try:
            joined = date.fromisoformat(row["opt-in"])
            removed = date.fromisoformat(row["opt-out"]) if row["opt-out"] else None
        except (TypeError, ValueError) as exc:
            raise UserError("index.parse_failed", index=index_name, reason="invalid_date") from exc
        if not row["symbol"] or (removed is not None and removed < joined):
            raise UserError("index.parse_failed", index=index_name, reason="invalid_member")
        # Added and removed on one day (three such S&P 500 rows): never a member at a close.
        if removed != joined and (removed is None or removed > START):
            spans.append({"ticker": key(row["symbol"]), "joined_on": str(joined),
                          "removed_on": str(removed) if removed else None})
    if len(spans) < 100:
        raise UserError("index.parse_failed", index=index_name, reason="unexpected_count",
                        count=len(spans))
    return spans


def fetch(index_name):
    """Download one index's spans and the rename record; the raw files are kept as sources."""
    import httpx

    from iirp.source_requests import client as counted
    try:
        with counted("index_lists", timeout=12, follow_redirects=True, headers={
                "User-Agent": "IIRP/1.0 (https://github.com/565740807/IIRP)"}) as client:
            files = {path: _download(client, path) for path in (FILES[index_name], EVENTS)}
        spans = parse(index_name, files[FILES[index_name]].decode("utf-8-sig"))
    except httpx.HTTPError as exc:
        reason = (f"http_{exc.response.status_code}" if isinstance(exc, httpx.HTTPStatusError)
                  else type(exc).__name__)
        return {"index_name": index_name, "history": True,
                "error": msg("index.download_failed", index=index_name, reason=reason)}
    except (UserError, UnicodeDecodeError) as exc:
        return {"index_name": index_name, "history": True,
                "error": str(exc) if isinstance(exc, UserError)
                else msg("index.parse_failed", index=index_name, reason="invalid_encoding")}
    return {"index_name": index_name, "history": True, "spans": spans, "commit": COMMIT,
            "source_documents": [{"url": BASE + path, "payload": payload.decode("utf-8-sig"),
                                  "media_type": "text/csv"} for path, payload in files.items()]}


def persist(s, index_name, spans):
    """Add the dataset's spans before recording began, inside the caller's fenced transaction."""
    state = s.get(IndexConstituentState, index_name, with_for_update=True)
    first = state.membership_from if state else None
    if first is None or first <= START:
        return {"imported": 0}
    seeded = {row.ticker: row for row in s.scalars(select(IndexMembership).where(
        IndexMembership.index_name == index_name, IndexMembership.joined_on == first,
        IndexMembership.source == "observed"))}
    added = extended = 0
    for span in spans:
        joined = date.fromisoformat(span["joined_on"])
        removed = date.fromisoformat(span["removed_on"]) if span["removed_on"] else None
        if joined >= first:
            continue
        if removed is None or removed > first:
            # Still a member when recording began: one interval, or gone by that day's list.
            if span["ticker"] in seeded:
                row = seeded.pop(span["ticker"])
                row.joined_on, row.source = joined, "imported"
                extended += 1
                continue
            removed = first
        s.add(IndexMembership(index_name=index_name, ticker=span["ticker"], joined_on=joined,
                              removed_on=removed, source="imported"))
        added += 1
    state.membership_from = START
    s.flush()
    return {"imported": added, "extended": extended, "unmatched": sorted(seeded)}


def needed(s):
    """Indexes with a saved list whose membership is not yet known from ``START``."""
    return [state.index_name for state in s.scalars(select(IndexConstituentState).where(
        IndexConstituentState.membership_from > START)) if state.index_name in FILES]


def enqueue(s):
    """One import per index that needs it, unless one is active or failed within a day."""
    from datetime import timedelta
    from uuid import uuid4

    from iirp.market.yahoo import digest
    for index in needed(s):
        recent = s.scalar(select(Job.id).where(
            Job.kind == "index_constituents", Job.target["index_name"].astext == index,
            Job.target["history"].as_boolean().is_(True),
            Job.status.in_(ACTIVE) | (Job.updated_at > now() - timedelta(hours=RETRY_HOURS)))
            .limit(1))
        if recent:
            continue
        target = {"index_name": index, "history": True}
        job = Job(kind="index_constituents", title=msg("job.title.index_history", index=index),
                  target=target, idempotency_key=digest(["index_history", target, str(uuid4())]),
                  trigger="automatic", priority=50, progress_total=1)
        s.add(job)
        s.flush()
        s.add(Subscription(job_id=job.id, source="automatic"))
