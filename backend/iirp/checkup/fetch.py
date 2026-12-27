"""Reading the covered companies' SEC company facts while the machine is otherwise idle.

Covered companies (``covered``): the current S&P 500 and Nasdaq-100 members and the watched
stocks' companies. Each has a ``checkup_financials`` row, added once seen, due at once. A run
(``KIND``, one job at a time in a lane of its own) first reads SEC's daily index of each weekday
since ``checkup_state.index_through`` (the first run starts from yesterday, every company being
due anyway): a covered company that filed an annual or quarterly report that day is due. Then
it reads each due company's facts (``iirp.checkup.facts``), oldest due first, and keeps the
values with their newest filing date; the company is due again after ``refetch_days``. A
company SEC has no facts for (404) is ``none`` and asked again after ``none_days``; a read that
fails otherwise waits longer after each failure. A company reorganized under a new number
(``iirp.market.predecessors``) is read with the facts of the one it replaced. A company no
longer covered is not read. With nothing left to read, the run computes every covered stock's
checkup (``iirp.checkup.compute``) once what it reads has changed: the day, the newest saved
session, the facts read, the covered companies.

Every step takes its turn on the idle-window lease (``iirp.jobs.idle``): the window, no SEC or
manual work waiting, disk and IO; each write is fenced by the lease. Requests go through the
shared SEC rate limit (``fetch_sec``).

``[fetch] source``: with ``own`` (the default) the run downloads each company's file as above
and also reads the SEC company facts kept by ``iirp.sec.xbrl_fetch`` the same way
(``iirp.sec.xbrl_parallel``); the run's result counts how the two compared (``parallel``). With
``table`` no daily index is read: a covered company is due once the kept facts were read again
after its values were (``fetched_at``) with a filing newer than its ``latest_filed``, or SEC
has no facts for it; its ``fetched_at`` is then the kept facts' read. A company the kept facts
cannot stand in for (not covered by them, never read, or overdue there) is downloaded as with
``own`` when its own time comes.
"""

import json
import logging
import time
import tomllib
from datetime import date, datetime, timedelta
from functools import cache

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from iirp.analysis.calendar import ET
from iirp.checkup import compute, facts
from iirp.checkup.models import CheckupFinancials, CheckupState
from iirp.config import ROOT
from iirp.db import session
from iirp.jobs import idle as lease
from iirp.market.predecessors import predecessors
from iirp.messages import UserError, msg
from iirp.models import (
    ACTIVE,
    CollectionStrategy,
    IndexConstituent,
    Job,
    Security,
    SecXbrlFiling,
    SecXbrlIssuer,
    WatchlistItem,
    now,
)
from iirp.sec import daily_index, xbrl_facts, xbrl_parallel

KIND = "checkup_financials"
LANE = "checkup"
FACTS = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
# The coverage is compared with the saved rows at most this often.
SYNC_SECONDS = 600
# Computed checkups are saved this many companies to a transaction.
WRITE_GROUP = 100
_planned = 0.0
_synced: float | None = None


@cache
def config() -> dict:
    with (ROOT / "config/checkup.toml").open("rb") as source:
        return tomllib.load(source)


def source() -> str:
    """``own`` or ``table`` (``[fetch] source``)."""
    return xbrl_parallel.source(config()["fetch"].get("source", "own"))


def participant() -> lease.IdleParticipant:
    return lease.IdleParticipant(KIND, config()["idle"]["priority"], config()["idle"].get("share"))


def _key(code: str) -> str:
    return code.strip().upper().replace(".", "-")


def covered(s) -> dict[str, str]:
    """Covered companies: CIK → the stock code read for prices."""
    found = {}
    watched = {_key(code) for code in s.scalars(select(WatchlistItem.ticker))}
    if watched:
        rows = s.execute(select(Security.issuer_id, Security.symbol).where(
            Security.issuer_id.is_not(None),
            func.replace(func.upper(Security.symbol), ".", "-").in_(watched)))
        found.update({issuer: _key(symbol) for issuer, symbol in rows})
    members = s.execute(select(IndexConstituent.cik, IndexConstituent.ticker).where(
        IndexConstituent.index_name.in_(("sp500", "nasdaq100")),
        IndexConstituent.cik.is_not(None)).order_by(
            # Of a company's share classes the last code: GOOGL, FOXA, NWSA.
            IndexConstituent.index_name.desc(), IndexConstituent.ticker))
    found.update({cik: _key(ticker) for cik, ticker in members})
    return found


def sync(s, at: datetime) -> None:
    """A row, due now, for each covered company without one; one covered again is due now, and
    so is one whose values an earlier way of reading its file gave (``facts.READING``)."""
    issuers = sorted(covered(s))
    if issuers:
        s.execute(insert(CheckupFinancials).values([
            {"issuer_id": issuer, "status": "new", "values": {}, "attempted_at": at,
             "failures": 0, "due_at": at} for issuer in issuers
        ]).on_conflict_do_nothing(index_elements=[CheckupFinancials.issuer_id]))
        s.execute(update(CheckupFinancials).where(
            CheckupFinancials.issuer_id.in_(issuers), CheckupFinancials.due_at.is_(None))
            .values(due_at=at))
        reading = func.coalesce(CheckupFinancials.values["reading"].as_integer(), 1)
        s.execute(update(CheckupFinancials).where(
            CheckupFinancials.issuer_id.in_(issuers), CheckupFinancials.status == "ok",
            CheckupFinancials.due_at > at, CheckupFinancials.failures == 0,
            reading < facts.READING).values(due_at=at))


def _today() -> date:
    return now().astimezone(ET).date()


def pending_days(through: date | None, today: date) -> list[date]:
    """Weekdays after ``through`` and before today, oldest first, at most a run's worth."""
    if through is None:
        return []
    days, day = [], through + timedelta(days=1)
    while day < today and len(days) < config()["fetch"]["index_days_per_run"]:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


def filers(payload: bytes) -> set[str]:
    """CIKs of the annual and quarterly reports listed in a daily master index."""
    lines = payload.decode("latin-1").splitlines()
    try:
        start = next(index for index, line in enumerate(lines)
                     if line.strip().lower().startswith("cik|company name|form type"))
    except StopIteration:
        raise ValueError("checkup_index_header") from None
    found = set()
    for line in lines[start + 1:]:
        parts = line.split("|")
        if len(parts) == 5 and parts[2].strip() in facts.FORMS and parts[0].strip().isdigit():
            found.add(parts[0].strip().zfill(10))
    return found


def _state(s) -> CheckupState:
    state = s.get(CheckupState, 1, with_for_update=True)
    if state is None:
        state = CheckupState(id=1, computed={}, updated_at=now())
        s.add(state)
        s.flush()
    return state


def rules(s, job_id: str | None, at: datetime) -> tuple[str, float] | None:
    from iirp.jobs.providers import sec_configured

    strategy = s.get(CollectionStrategy, "sec")
    if not config()["fetch"]["enabled"] or not strategy or not strategy.enabled \
            or not sec_configured():
        return "disabled", 3600
    if not lease.in_window(at):
        return "outside_window", lease.until_window(at)
    reason = lease.busy(s, job_id, exclude=(KIND,))
    return (reason, lease.SEC_WAIT) if reason else lease.pressured(s)


def turn(s, job_id: str | None, at: datetime | None = None) -> lease.Claim:
    at = at or now()
    return lease.claim(s, KIND, blocked=rules(s, job_id, at), at=at)


def _due(s, at: datetime, seen=frozenset()) -> str | None:
    """The next company to read. From the kept facts (``table``): first one they have news of,
    then, as with ``own``, the one due longest (read from the kept facts when they can stand
    in, else downloaded)."""
    if source() == "table" and (followed := _followed(s, seen)) is not None:
        return followed
    if (late := _late(s)) is not None:
        return late
    return s.scalar(select(CheckupFinancials.issuer_id).where(
        CheckupFinancials.due_at <= at).order_by(CheckupFinancials.due_at).limit(1))


def _followed(s, seen=frozenset()) -> str | None:
    """A covered company (one with a due time, here and in the kept facts) whose kept facts
    were read again after its values, with a newer filing, or never read while SEC has none
    for it. Not one already read in this run (``seen``): a file that cannot be read waits for
    the next read of the kept facts."""
    row, kept = CheckupFinancials, SecXbrlIssuer
    newer = (row.fetched_at.is_(None) | (kept.fetched_at > row.fetched_at)) & (
        row.latest_filed.is_(None) | (kept.latest_filed > row.latest_filed))
    none = kept.fetched_at.is_(None) & (kept.status == "none") & (row.status != "none")
    return s.scalar(select(row.issuer_id).join(kept, kept.cik == row.issuer_id).where(
        row.due_at.is_not(None), kept.due_at.is_not(None),
        (kept.fetched_at.is_not(None) & newer) | none, row.issuer_id.not_in(sorted(seen)))
        .order_by(row.issuer_id).limit(1))


def _late(s) -> str | None:
    """A covered company with a report read from the report itself (``iirp.sec.xbrl_late``)
    since its values were last read."""
    row, filing = CheckupFinancials, SecXbrlFiling
    return s.scalar(select(row.issuer_id).join(filing, filing.cik == row.issuer_id).where(
        filing.read_at.is_not(None), filing.read_at > row.attempted_at,
        row.due_at.is_not(None)).order_by(row.issuer_id).limit(1))


def _work(s, at: datetime) -> bool:
    """Daily indexes to read, companies due, or checkups to compute."""
    state = s.get(CheckupState, 1)
    if state and source() == "own" and not daily_index.paused(state.computed, at) and \
            pending_days(state.index_through, _today()):
        return True
    if _due(s, at) is not None:
        return True
    return compute.due(s, compute.inputs(s, covered(s), _today()))


def schedule(s) -> None:
    """Once a minute: add newly covered companies, then queue a run while idle with work to do."""
    global _planned, _synced
    from iirp.jobs.queue import enqueue

    clock = time.monotonic()
    if clock - _planned < 60:
        return
    _planned = clock
    at = now()
    if _synced is None or clock - _synced >= SYNC_SECONDS:
        _synced = clock
        sync(s, at)
    if s.scalar(select(Job.id).where(Job.kind == KIND, Job.status.in_(ACTIVE)).limit(1)):
        return
    blocked = rules(s, None, at)
    if blocked:
        if blocked[0] == "disabled":
            lease.release(s, KIND, "disabled")
        return
    if not _work(s, at):
        return lease.release(s, KIND)
    try:
        enqueue(s, KIND, {"run": "financials"}, trigger="automatic")
    except UserError:
        return


def _retry(failures: int) -> timedelta:
    fetch = config()["fetch"]
    return min(timedelta(hours=fetch["retry_hours"] * 2 ** max(failures - 1, 0)),
               timedelta(days=fetch["retry_max_days"]))


def _values(payload: bytes) -> dict:
    return facts.read(json.loads(payload))


def _replaced(issuer: str) -> list[tuple[str, date]]:
    """The registrants this company replaced within the years its history shows, with the day
    (``iirp.market.predecessors``)."""
    since = _today() - timedelta(days=366 * facts.HISTORY // 4)
    with session() as s:
        return [(old, day) for old, day in predecessors(s, issuer) if day and day >= since]


def _continued(issuer: str, payload: bytes, values: dict) -> dict:
    """``values`` read together with the facts filed before the company got its number, and those
    of reports SEC's file leaves out, read from the reports themselves (``iirp.sec.xbrl_late``)."""
    from iirp.jobs.operations import fetch_sec

    doc = own = json.loads(payload)
    for old, day in _replaced(issuer):
        try:
            earlier = json.loads(fetch_sec(FACTS.format(cik=old)))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            continue
        doc = facts.continued(doc, earlier, day)
    with session() as s:
        doc = xbrl_facts.with_reports(s, issuer, doc)
    return values if doc is own else facts.read(doc)


def read_company(issuer: str, kept: dict | None = None) -> tuple[str, dict | None, str | None]:
    """(status, values, reason) for one company; a source cooldown raises ``ProviderFailure``.
    With ``kept`` (a dict), the kept facts are read beside the download into ``kept["label"]``
    and ``kept["seconds"]`` (``iirp.sec.xbrl_parallel.side_by_side``)."""
    from iirp.jobs.operations import fetch_sec

    try:
        payload = fetch_sec(FACTS.format(cik=issuer))
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return "none", None, "no_xbrl_facts"
        return "failed", None, f"http_{exc.response.status_code}"
    except httpx.HTTPError as exc:
        return "failed", None, type(exc).__name__[:64]
    read_at = now()
    try:
        own = _values(payload)
        values = _continued(issuer, payload, own)
    except httpx.HTTPStatusError as exc:
        return "failed", None, f"http_{exc.response.status_code}"
    except httpx.HTTPError as exc:
        return "failed", None, type(exc).__name__[:64]
    except (ValueError, TypeError, AttributeError) as exc:
        logging.warning("checkup facts unreadable issuer=%s error=%s", issuer, type(exc).__name__)
        return "failed", None, "unreadable"
    if kept is not None:
        kept["label"], kept["seconds"] = xbrl_parallel.side_by_side(
            issuer, payload, own, _values, read_at)
    return "ok", values, None


def _servable(issuer: str) -> bool:
    """Whether the kept facts can be read instead; a replaced registrant's are not kept."""
    return not _replaced(issuer) and xbrl_parallel.servable(xbrl_parallel.reading(issuer), now())


def read_kept(issuer: str) -> tuple[str, dict | None, str | None, datetime | None]:
    """(status, values, reason, when the facts were read) from the kept facts alone."""
    row, doc = xbrl_parallel.state(issuer, reports=True)
    if doc is None:
        return "none", None, "no_xbrl_facts", None
    try:
        return "ok", _values(json.dumps(doc).encode()), None, row.fetched_at
    except (ValueError, TypeError, AttributeError) as exc:
        logging.warning("checkup kept facts unreadable issuer=%s error=%s", issuer,
                        type(exc).__name__)
        return "failed", None, "unreadable", None


def save(s, issuer: str, status: str, values: dict | None, reason: str | None, at: datetime,
         fetched: datetime | None = None):
    """Record one company's read; ``fetched`` is when its facts were read (``at`` when not
    given)."""
    row = s.get(CheckupFinancials, issuer, with_for_update=True)
    if row is None:
        return
    fetch = config()["fetch"]
    row.attempted_at, row.reason = at, reason
    if status == "ok":
        row.status, row.values, row.fetched_at, row.failures = status, values, fetched or at, 0
        latest = values.get("latest_filed")
        row.latest_filed = date.fromisoformat(latest) if latest else None
        row.due_at = at + timedelta(days=fetch["refetch_days"])
    elif status == "none":
        row.status, row.failures = status, 0
        row.due_at = at + timedelta(days=fetch["none_days"])
    else:
        # A failed read keeps the values read before.
        row.failures += 1
        row.status = row.status if row.status == "ok" else "failed"
        row.due_at = at + _retry(row.failures)


def run(job, stopping):
    """One bounded run: the pending daily indexes, then the due companies, each on its turn."""
    from iirp.jobs.operations import ProviderFailure, fetch_sec
    from iirp.jobs.queue import fenced

    began, seen = time.monotonic(), set()
    index, listings = source() == "own", {}

    def give_way(wait):
        fenced(job, status="QUEUED", retry_seconds=wait)

    try:
        while not stopping():
            if time.monotonic() - began > config()["fetch"]["run_seconds"]:
                return give_way(0)
            with session() as s, s.begin():
                claim = turn(s, job.id)
                if not claim.token:
                    return give_way(claim.wait)
                state = _state(s)
                if state.index_through is None:
                    state.index_through, state.updated_at = _today() - timedelta(days=1), now()
                index = index and not daily_index.paused(state.computed, now())
                days = pending_days(state.index_through, _today()) if index else []
                issuer = None if days else _due(s, now(), seen)
                wanted = set(covered(s)) if issuer else set()
            if days:
                day = days[0]
                try:
                    found = daily_index.read(day, _today(), listings, fetch_sec, filers)
                except ProviderFailure:
                    found = None
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code != 404:
                        raise
                    found = set()
                if found is None:
                    # Not published yet, or SEC failed: asked again after the pause, as the
                    # schedule would otherwise queue a run every minute for this one day.
                    def pause(s, _job, token=claim.token):
                        lease.fence(s, token)
                        state = _state(s)
                        state.updated_at = now()
                        state.computed = daily_index.pause(state.computed, state.updated_at)

                    if not fenced(job, business_write=pause):
                        return
                    index = False
                    continue

                def mark(s, _job, day=day, found=found, token=claim.token):
                    lease.fence(s, token)
                    if found:
                        s.execute(update(CheckupFinancials).where(
                            CheckupFinancials.issuer_id.in_(sorted(found))).values(due_at=now()))
                    state = _state(s)
                    state.index_through, state.updated_at = day, now()

                if not fenced(job, business_write=mark):
                    return
                continue
            if issuer is None:
                return _compute(job, claim.token)
            if issuer not in wanted:
                def drop(s, _job, issuer=issuer, token=claim.token):
                    lease.fence(s, token)
                    s.get(CheckupFinancials, issuer, with_for_update=True).due_at = None

                if not fenced(job, business_write=drop):
                    return
                continue
            kept, fetched = {}, None
            seen.add(issuer)
            if source() == "own":
                status, values, reason = read_company(issuer, kept)
            elif _servable(issuer):
                status, values, reason, fetched = read_kept(issuer)
            else:
                status, values, reason = read_company(issuer)

            def write(s, _job, issuer=issuer, token=claim.token):
                lease.fence(s, token)
                save(s, issuer, status, values, reason, now(), fetched)
                if kept:
                    _tally(_job, kept)

            if not fenced(job, business_write=write):
                return
    except lease.LeaseLost:
        give_way(lease.SEC_WAIT)
    except ProviderFailure as exc:
        fenced(job, business_write=_waiting, status="RETRY_WAIT", error=str(exc),
               retry_seconds=max(60, exc.retry_seconds))
    except Exception as exc:
        logging.exception("checkup financials run failed type=%s", type(exc).__name__)
        fenced(job, business_write=_waiting, status="FAILED",
               error=msg("job.interrupted", error=type(exc).__name__))


def _compute(job, token: str) -> None:
    """With every due company read: the checkups, when what they read has changed."""
    from iirp.jobs.queue import fenced

    today = _today()
    with session() as s:
        cover = covered(s)
        wanted = compute.inputs(s, cover, today)
        results = compute.judge(compute.gather(s, cover, today)) if compute.due(s, wanted) \
            else None
    at, issuers = now(), sorted(results or {})
    for start in range(0, len(issuers), WRITE_GROUP):
        part = {issuer: results[issuer] for issuer in issuers[start:start + WRITE_GROUP]}

        def write(s, _job, part=part):
            lease.fence(s, token)
            compute.store(s, part, at)

        if not fenced(job, business_write=write):
            return

    def done(s, _job):
        if results is not None:
            lease.fence(s, token)
            compute.finish(s, cover, wanted, at)
        lease.release(s, KIND)
        # The side-by-side counts of the run's reads stay beside the message.
        _job.result = {**(_job.result or {}), "message": msg("checkup.done", count=len(issuers))}

    fenced(job, business_write=done, status="SUCCEEDED")


def _tally(job, kept: dict) -> None:
    """Count a company's side-by-side read in the run's result (``parallel``)."""
    tally = xbrl_parallel.Tally((job.result or {}).get("parallel"))
    tally.add(kept["label"], kept["seconds"])
    job.result = {**(job.result or {}), "parallel": dict(tally)}


def _waiting(s, _job):
    """Wait for a retry without holding the idle window: other backfills go on meanwhile."""
    lease.release(s, KIND, "retry_later")
