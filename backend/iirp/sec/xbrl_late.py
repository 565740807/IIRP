"""Reports SEC's company facts leave out, read from the reports themselves.

After each full read of a company's facts (``after_read``) the newest annual or quarterly report
in them is compared with the newest one SEC's daily index listed (``report_filed``); a quarterly
filer's that is over ``report_after_days`` old must have a later one too. Company facts may only
be late: a report just listed gets ``report_wait_days`` and another read of the file. Still
missing, it is looked for (``step``, once no company waits to be read): the list of the
company's filings names the newest report, one more request reads its facts
(``iirp.sec.xbrl_report``), and they are kept with the filing's ``read_at``. The older missing
ones are left: a report gives the year to date and last year's.

A company with a missing report is read again every ``report_refetch_days``; company facts' own
rows replace the report's once they list it (``xbrl_facts.write``). At most ``report_requests``
requests are answered in a calendar quarter, counted in the poll's result (``reports``).
"""

import json
import logging
from datetime import date, datetime, timedelta

import httpx
from sqlalchemy import func, select

from iirp.analysis.calendar import ET
from iirp.db import session
from iirp.jobs import idle
from iirp.jobs.operations import ProviderFailure, fetch_sec
from iirp.messages import decode
from iirp.models import SecXbrlFiling, SecXbrlIssuer, SourcePoll, now
from iirp.sec import xbrl_facts, xbrl_report

SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik}.json"
INSTANCE = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{name}_htm.xml"
REPORTS = ("10-K", "10-Q", "10-KT", "10-QT")
# The requests of one step: the list of filings and the report.
STEP = 2


def config() -> dict:
    return xbrl_facts.config()["fetch"]


def _day(at: datetime) -> date:
    return at.astimezone(ET).date()


def newest(filings: dict[str, xbrl_facts.Filing], forms) -> xbrl_facts.Filing | None:
    return max((filing for filing in filings.values() if filing.form in forms),
               key=lambda filing: filing.filed, default=None)


def after_read(s, row: SecXbrlIssuer, parsed: xbrl_facts.Parsed, forms, at: datetime
               ) -> datetime | None:
    """After a full read at ``at``: when a missing report is looked for (``reports_due_at``),
    and when company facts are read again for one they lack, None when they lack none."""
    fetch, today = config(), _day(at)
    last = newest(parsed.filings, forms)
    own = s.scalar(select(func.max(SecXbrlFiling.filed)).where(
        SecXbrlFiling.cik == row.cik, SecXbrlFiling.read_at.is_not(None)))
    have = max(filter(None, (last and last.filed, own)), default=None)
    listed = row.report_filed is not None and (have is None or have < row.report_filed)
    quarterly = last is not None and last.form in REPORTS
    old = quarterly and fetch["report_after_days"] < (today - have).days \
        and (today - last.filed).days <= fetch["quiet_after_days"]
    again = at + timedelta(days=fetch["report_refetch_days"])
    if not listed and not old:
        row.reports_due_at = None
        return again if own is not None else None
    if listed and (today - row.report_filed).days < fetch["report_wait_days"]:
        row.reports_due_at = at + timedelta(days=fetch["report_wait_days"])
        return row.reports_due_at
    row.reports_due_at = min(row.reports_due_at or at, at)
    return again


def _quarter(at: datetime) -> str:
    day = _day(at)
    return f"{day.year}Q{(day.month - 1) // 3 + 1}"


def used(result: dict | None, at: datetime) -> int:
    """This calendar quarter's requests, from the poll's result."""
    saved = (result or {}).get("reports") or {}
    return saved.get("requests", 0) if saved.get("quarter") == _quarter(at) else 0


def due(s, at: datetime, poll: str) -> str | None:
    """The company whose missing report is looked for next, while the quarter's requests last."""
    cik = s.scalar(select(SecXbrlIssuer.cik).where(
        SecXbrlIssuer.reports_due_at <= at, SecXbrlIssuer.due_at.is_not(None),
        SecXbrlIssuer.fetched_at.is_not(None))
        .order_by(SecXbrlIssuer.reports_due_at, SecXbrlIssuer.cik).limit(1))
    if cik is None:
        return None
    row = s.get(SourcePoll, poll)
    left = config()["report_requests"] - used(row.last_result if row else None, at)
    return cik if left >= STEP else None


def missing(payload: bytes, kept: dict[str, date]) -> tuple[str, xbrl_facts.Filing, str] | None:
    """The newest report with XBRL data in a company's list of filings, as (accession, filing,
    primary document), when it is not among the reports kept (accession: day filed) and newer."""
    recent = json.loads(payload).get("filings", {}).get("recent", {})
    names = ("form", "accessionNumber", "filingDate", "primaryDocument", "isXBRL")
    for form, accession, filed, document, xbrl in zip(*(recent.get(name, []) for name in names)):
        if form not in REPORTS or not xbrl or not document:
            continue
        day = date.fromisoformat(filed)
        if accession in kept or day <= max(kept.values(), default=date.min):
            return None
        return accession, xbrl_facts.Filing(form, day, None, None), document
    return None


def _look(cik: str, kept: dict[str, date], get) -> tuple[str, xbrl_facts.Parsed | None]:
    """(outcome, the report's facts) of ``step``; ``get`` asks SEC."""
    try:
        found = missing(get(SUBMISSIONS.format(cik=cik)), kept)
        if found is None:
            return "none", None
        accession, filing, document = found
        payload = get(INSTANCE.format(cik=int(cik), accession=accession.replace("-", ""),
                                      name=document.rpartition(".")[0]))
        facts = xbrl_report.parse(payload, cik, accession)
        if facts:
            return "kept", xbrl_facts.Parsed((), {accession: filing}, facts)
        reason = "no_facts"
    except httpx.HTTPStatusError as exc:
        reason = f"http_{exc.response.status_code}"
    except ProviderFailure as exc:
        if (decode(str(exc)) or {}).get("code") != "source.sec.file_too_large":
            raise
        reason = "file_too_large"
    except (ValueError, TypeError, AttributeError, KeyError) as exc:
        reason = str(exc)
    logging.warning("sec report not read cik=%s reason=%s", cik, reason)
    return "unreadable", None


def step(cik: str, token: str, poll: str) -> str:
    """Look for a company's missing report and keep its facts: ``kept``, ``none`` (company facts
    have the newest) or ``unreadable``. An error every company would meet raises, and the
    company is looked at again next round."""
    with session() as s:
        kept = dict(s.execute(select(SecXbrlFiling.accession, SecXbrlFiling.filed).where(
            SecXbrlFiling.cik == cik, SecXbrlFiling.form.in_(REPORTS))).all())
    asked: list[str] = []

    def get(url):
        # Only what SEC answered counts: a night without a network would use up the quarter.
        try:
            payload = fetch_sec(url)
        except httpx.HTTPStatusError:
            asked.append(url)
            raise
        asked.append(url)
        return payload

    try:
        outcome, parsed = _look(cik, kept, get)
    except (httpx.HTTPError, ProviderFailure):
        with session() as s, s.begin():
            idle.fence(s, token)
            _count(s, poll, len(asked))
        raise
    _record(cik, token, poll, len(asked), outcome, parsed)
    logging.info("sec report cik=%s outcome=%s facts=%s", cik, outcome,
                 len(parsed.facts) if parsed else 0)
    return outcome


def _count(s, poll: str, requests: int) -> None:
    """Add to the quarter's requests."""
    state, at = s.get(SourcePoll, poll, with_for_update=True), now()
    if state is not None:
        state.last_result = {**(state.last_result or {}), "reports": {
            "quarter": _quarter(at), "requests": used(state.last_result, at) + requests}}


def _record(cik, token, poll, requests, outcome, parsed) -> None:
    """Count the requests, keep the report's facts and end the look. Company facts are read
    again after ``report_refetch_days``, and a report not read is looked for again then."""
    at = now()
    with session() as s, s.begin():
        idle.fence(s, token)
        _count(s, poll, requests)
        row = s.get(SecXbrlIssuer, cik, with_for_update=True)
        if row is None or row.due_at is None:
            return
        if parsed is not None:
            xbrl_facts.write(s, cik, parsed, parsed.facts, read_at=at)
        row.reports_due_at = None
        if outcome == "none":
            row.report_filed = None
        else:
            row.due_at = min(row.due_at,
                             at + timedelta(days=config()["report_refetch_days"]))
