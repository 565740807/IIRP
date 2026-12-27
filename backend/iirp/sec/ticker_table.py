"""SEC's ticker table (company_tickers_exchange.json), read weekly to notice a tracked stock whose
code SEC now gives to another company, or whose company SEC now lists under another code.

One request a week through the shared SEC budget (``iirp.jobs.operations``), conditional while
SEC gives an ETag or Last-Modified date. Only the rows about the stocks with long-term prices are
kept, in the poll's ``last_result``; ``iirp.market.identity`` compares them with the saved
companies every day and the system health tells what differs. The read changes no company's
identity, codes or names, with one exception: a new CIK that is proven
(``iirp.market.predecessors.record_listed``: matching names and a saved successor registration).

A failed read, or a table with fewer than ``KEPT`` of the rows read before, leaves the last one in
use and is tried again after a day. The system health tells only a table not read for ``STALE``.
"""
import logging
from datetime import datetime, timedelta

import httpx

from iirp.db import session
from iirp.extensions import PollSpec
from iirp.jobs.operations import ProviderFailure, fetch_sec_changed
from iirp.market.membership import key
from iirp.messages import msg
from iirp.models import CollectionStrategy, SourcePoll, now
from iirp.sec.parse import TICKERS_URL, SecSourceError, parse_company_tickers

KIND = "sec_ticker_table"
EVERY, RETRY, STALE = timedelta(days=7), timedelta(days=1), timedelta(days=14)
KEPT = 0.9


def enabled(s) -> bool:
    from iirp.jobs.providers import sec_configured

    policy = s.get(CollectionStrategy, "sec")
    return bool(policy and policy.enabled and sec_configured())


def due() -> bool:
    with session() as s:
        row = s.get(SourcePoll, KIND)
        return (row is None or row.next_poll_at <= now()) and enabled(s)


def release() -> None:
    """The poll holds no lease: a run cut short is made again."""


def _tracked(table, linked) -> dict:
    """What is kept of a table: its row count, the stocks asked about, and the rows (code, CIK,
    name) with one of their codes or companies."""
    companies = {cik for cik in linked.values() if cik}
    rows = [[key(row["ticker"]), str(row["cik"]).zfill(10), row.get("name")] for row in table]
    return {"count": len(rows), "asked": sorted(linked),
            "rows": [row for row in rows if row[0] in linked or row[1] in companies]}


def run(stopping=lambda: False) -> None:
    from iirp.market.identity import linked_stocks
    from iirp.market.predecessors import follow, record_listed

    at = now()
    with session() as s:
        row = s.get(SourcePoll, KIND)
        saved = dict(row.last_result or {}) if row else {}
        linked = linked_stocks(s)
    # A stock tracked since the last read needs the whole table.
    known = "rows" in saved and set(linked) <= set(saved["asked"])
    validators = (saved.get("etag"), saved.get("last_modified")) if known else (None, None)
    if stopping():
        return
    try:
        body, etag, modified = fetch_sec_changed(TICKERS_URL, *validators)
        found = saved if body is None else {**_tracked(parse_company_tickers(body), linked),
                                            "etag": etag, "last_modified": modified}
        if found["count"] < KEPT * saved.get("count", 1):
            raise ValueError("ticker_table_partial")
    except (httpx.HTTPError, ProviderFailure, SecSourceError, KeyError, ValueError) as exc:
        logging.warning("sec ticker table not read type=%s", type(exc).__name__)
        wait = max(RETRY, timedelta(seconds=getattr(exc, "retry_seconds", 0) or 0))
        _save(at, wait, error=type(exc).__name__,
              result={**saved, "since": saved.get("since") or at.isoformat()})
        return
    _save(at, EVERY, result={name: value for name, value in found.items() if name != "since"})
    with session() as s, s.begin():
        if record_listed(s, [{"ticker": code, "cik": cik} for code, cik, _ in found["rows"]]):
            follow(s)


def _save(at, wait, *, result, error=None) -> None:
    with session() as s, s.begin():
        row = s.get(SourcePoll, KIND, with_for_update=True)
        if row is None:
            row = SourcePoll(source=KIND)
            s.add(row)
        row.last_polled_at, row.next_poll_at, row.last_result = at, at + wait, result
        if error is None:
            row.last_success_at, row.failures, row.last_error = at, 0, None
        else:
            row.failures = (row.failures or 0) + 1
            row.last_error = msg("health.sec_ticker_table_error", error=error)


def rows(s) -> list[list]:
    """The kept rows (code, CIK, name) of the last table read."""
    row = s.get(SourcePoll, KIND)
    return (row.last_result or {}).get("rows", []) if row else []


def health_groups(s, current) -> list[dict]:
    """A table not read for ``STALE``: since the last read, or the first failure without one."""
    row = s.get(SourcePoll, KIND)
    if row is None or not row.failures or not enabled(s):
        return []
    since = row.last_success_at or datetime.fromisoformat(row.last_result["since"])
    if current - since <= STALE:
        return []
    return [{"key": KIND, "severity": "warning", "since": since, "raised": since + STALE,
             "message": msg("health.sec_ticker_table_stale", time=since.isoformat()), "action": None}]


POLL = PollSpec(KIND, "maintenance", due, run, release)
