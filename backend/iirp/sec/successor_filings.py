"""Whether a company that files under a stock's code with a new CIK registered as a successor.

A new holding company files an 8-K12B (or 8-K12G3) when it takes over the registration of the old
one. The application only reads the filing lists of companies its stocks are linked to, so this
evidence was never saved before the two were joined. Once a day the companies the daily check
finds for a stock under another CIK (``candidates``) and whose list was not read yet are looked
up: one request each through the shared SEC budget, ``MOST`` a day, and the answer is kept in the
poll's ``last_result`` ({CIK: the earliest registration, or None}), so none is asked twice. A
failed read is tried again the next day. A company whose names match and that registered is then
joined (``iirp.market.predecessors.record_listed``); any other stays told by the check.
"""
import json
import logging
from datetime import timedelta

import httpx
from sqlalchemy import select

from iirp.analysis.calendar import ET
from iirp.db import session
from iirp.extensions import PollSpec
from iirp.jobs.operations import ProviderFailure, fetch_sec
from iirp.market.company_size import SUBMISSIONS
from iirp.market.membership import key
from iirp.market.predecessors import (
    REGISTRATIONS,
    SUCCESSION_FORMS,
    follow,
    record_listed,
    same_name,
    successor,
)
from iirp.models import IndexConstituent, Issuer, SourcePoll, now
from iirp.sec import ticker_table

EVERY = timedelta(days=1)
MOST = 5


def candidates(s, day) -> dict[str, str]:
    """{CIK: code} of the companies that SEC's table, a saved list or their own filings name
    for a stock linked to another one of the same name."""
    from iirp.market.identity import linked_stocks, new_ciks

    linked = linked_stocks(s)
    found = {item["cik"]: item["code"] for item in new_ciks(s, linked, day)}
    named = [(code, cik) for code, cik, _ in ticker_table.rows(s)] + [
        (key(ticker), cik) for ticker, cik in s.execute(
            select(IndexConstituent.ticker, IndexConstituent.cik)
            .where(IndexConstituent.cik.is_not(None)))]
    for code, cik in named:
        if not linked.get(code) or linked[code] == cik or cik in found:
            continue
        old, new = s.get(Issuer, linked[code]), s.get(Issuer, cik)
        if new is not None and same_name(old.name, new.name) and successor(s, cik) is None:
            found[cik] = code
    return found


def registration(payload, cik) -> dict | None:
    """The earliest successor registration in a company's filing list, or None."""
    data = json.loads(payload)
    if str(data["cik"]).zfill(10) != cik:
        raise ValueError("submissions_cik_conflict")
    recent = data["filings"]["recent"]
    found = [{"form": form, "filing_date": filed, "accession": accession}
             for form, filed, accession in zip(recent["form"], recent["filingDate"],
                                               recent["accessionNumber"], strict=True)
             if form in SUCCESSION_FORMS]
    return min(found, key=lambda row: (row["filing_date"], row["accession"]), default=None)


def due() -> bool:
    with session() as s:
        row = s.get(SourcePoll, REGISTRATIONS)
        return (row is None or row.next_poll_at <= now()) and ticker_table.enabled(s)


def run(stopping=lambda: False) -> None:
    at = now()
    with session() as s:
        row = s.get(SourcePoll, REGISTRATIONS)
        known = dict(row.last_result or {}) if row else {}
        found = candidates(s, at.astimezone(ET).date())
    failed = 0
    for cik in [cik for cik in sorted(found) if cik not in known][:MOST]:
        if stopping():
            return
        try:
            known[cik] = registration(fetch_sec(SUBMISSIONS.format(cik=cik)), cik)
        except (httpx.HTTPError, ProviderFailure, KeyError, TypeError, ValueError) as exc:
            logging.warning("successor filing list not read cik=%s type=%s", cik, type(exc).__name__)
            failed += 1
    with session() as s, s.begin():
        row = s.get(SourcePoll, REGISTRATIONS, with_for_update=True)
        if row is None:
            row = SourcePoll(source=REGISTRATIONS)
            s.add(row)
        row.last_polled_at, row.next_poll_at, row.last_result = at, at + EVERY, known
        row.failures = (row.failures or 0) + 1 if failed else 0
        if not failed:
            row.last_success_at = at
        s.flush()
        if record_listed(s, [{"ticker": code, "cik": cik} for cik, code in found.items()]):
            follow(s)


def release() -> None:
    """The poll holds no lease: a run cut short is made again."""


POLL = PollSpec(REGISTRATIONS, "maintenance", due, run, release)
