"""Reading the covered companies' SEC company facts while the machine is otherwise idle.

Covered companies (``covered``): every S&P 500 and Nasdaq-100 member (``[fetch] indexes``) since
the kept price history starts, former members too, and the watched stocks' companies. Each gets
a ``sec_xbrl_issuer`` row, due at once; one no longer covered is not read again (its facts stay)
until it is covered again. The coverage is compared with the rows every ``sync_minutes``.

A round (``POLL``, a lane of its own) takes its turn on the idle-window lease before every step
(``iirp.jobs.idle``: the window, no SEC or manual work waiting, IO and disk) and ends after
``run_seconds``. A step is either

1. SEC's daily index of the next weekday since ``sec_xbrl_state.index_through`` (the first round
   starts from yesterday, every company being due anyway): a covered company that filed an
   annual or quarterly report that day (``FORMS``) is due;
2. the company due longest: its facts not kept yet are added (``iirp.sec.xbrl_facts``),
   ``rows_per_write`` to a transaction, oldest filing first, each write fenced by the lease.
   It is due again after ``refetch_days``, or ``quiet_refetch_days`` once its newest filing is
   older than ``quiet_after_days`` (it stopped filing); sooner while they lack a report; or,
   with no company due,
3. a report company facts lack, read from the report itself (``iirp.sec.xbrl_late``).

Skip federal holidays and request only indexes listed in SEC's quarter directory, read once
per round. A missing weekday counts as closed when the listing has a later index or the day is
over ``index_wait_days`` old. Otherwise, or without a readable listing, try again next round.
A provider failure pauses index requests for ``index_retry_hours`` in this poll's ``last_result``.
Company reads continue subject to the shared SEC rate limit.

A file with fewer than ``partial_share`` of the facts last read, or without the newest filing
already read, is taken as SEC returning part of it: nothing is added and it is read again after
``partial_retry_hours`` (``partial_payload``). Kept facts are never changed or removed. SEC
having no facts (404) makes a company never read ``none``, asked again after ``none_days``; one
read before keeps its state and facts (reason ``no_xbrl_facts``). Another failure of its own (an
HTTP error, a file too large, unreadable or another company's) waits ``retry_hours`` doubled
after each failure, at most ``retry_max_days``. Failures and partial files count in
``failures`` from ``failing_since`` until a full read. SEC's wait, a missing contact or a
network error ends the round for every company. Requests go through the shared SEC rate limit
(``fetch_sec``).

The poll's ``last_result`` holds the covered companies by state (``counts``: ``ok``, ``new``,
``failed``, ``partial``, ``none`` and ``overdue``, see ``standing``) and the running totals of the
facts left out of files read (``skipped``: unreadable; ``repeated``: the same fact twice in a
filing). The data page shows the counts (``summary``); more than ``overdue_warn_share`` of the
covered companies overdue is a health warning (``overdue_warning``). ``enabled_since`` is when a
round last found collection on after finding it off (or for the first time): overdue time
counts from then, so turning collection back on does not raise a warning at once.
"""

import json
import logging
import time
from datetime import date, datetime, timedelta

import httpx
from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from iirp.analysis.calendar import ET
from iirp.db import session
from iirp.extensions import PollSpec
from iirp.jobs import idle
from iirp.jobs.operations import ProviderFailure, fetch_sec
from iirp.jobs.providers import sec_configured
from iirp.market.long_prices import history_start
from iirp.messages import decode
from iirp.models import (
    CollectionStrategy,
    IndexConstituent,
    IndexMembership,
    LongPriceSeries,
    Security,
    SecXbrlIssuer,
    SecXbrlState,
    SourcePoll,
    WatchlistItem,
    now,
)
from iirp.sec import daily_index, xbrl_facts, xbrl_late

KIND = "sec_xbrl_facts"
LANE = "sec_facts"
URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
FORMS = frozenset(f"{form}{suffix}" for form in ("10-K", "10-Q", "10-KT", "10-QT", "20-F", "40-F")
                  for suffix in ("", "/A"))
LAST = date(9999, 12, 31)


def config() -> dict:
    return xbrl_facts.config()["fetch"]


def _valid(cik) -> bool:
    return isinstance(cik, str) and len(cik) == 10 and cik.isascii() and cik.isdecimal() \
        and int(cik) > 0


def _key(code: str) -> str:
    return code.strip().upper().replace(".", "-")


def _overlaps(start, end, stretch) -> bool:
    """Whether saved prices from ``start`` through ``end`` overlap a membership stretch; a
    series with no prices saved yet (no start) overlaps nothing."""
    return start is not None and start < (stretch.removed_on or LAST) and (
        end or LAST) >= stretch.joined_on


def covered(s, at: datetime) -> set[str]:
    """The covered companies' CIKs. A membership stretch without a recorded CIK counts the
    issuer of the security now under its ticker only when that security's saved prices overlap
    the stretch: a ticker reused by a later company is left out."""
    indexes = config()["indexes"]
    first = history_start(at)
    stretches = s.execute(select(
        IndexMembership.ticker, IndexMembership.cik, IndexMembership.joined_on,
        IndexMembership.removed_on).where(
        IndexMembership.index_name.in_(indexes),
        or_(IndexMembership.removed_on.is_(None), IndexMembership.removed_on > first))).all()
    found = {row.cik for row in stretches if _valid(row.cik)}
    unlinked = {}
    for row in stretches:
        if not _valid(row.cik):
            unlinked.setdefault(row.ticker, []).append(row)
    if unlinked:
        rows = s.execute(select(Security.symbol, Security.issuer_id, LongPriceSeries.start_date,
                                LongPriceSeries.end_date)
                         .join(LongPriceSeries, LongPriceSeries.security_id == Security.id)
                         .where(Security.symbol.in_(sorted(unlinked)),
                                Security.issuer_id.is_not(None)))
        found |= {issuer for symbol, issuer, start, end in rows
                  if any(_overlaps(start, end, stretch) for stretch in unlinked[symbol])}
    found |= set(s.scalars(select(IndexConstituent.cik).where(
        IndexConstituent.index_name.in_(indexes), IndexConstituent.cik.is_not(None))))
    watched = {_key(code) for code in s.scalars(select(WatchlistItem.ticker))}
    if watched:
        # Exact symbols, so the symbol index serves it: a watched BRK-B is saved as either.
        spellings = sorted(watched | {code.replace("-", ".") for code in watched})
        found |= {issuer for symbol, issuer in s.execute(
            select(Security.symbol, Security.issuer_id).where(
                Security.symbol.in_(spellings), Security.issuer_id.is_not(None)))
            if _key(symbol) in watched}
    return {cik for cik in found if _valid(cik)}


def sync(s, at: datetime) -> int:
    """A row, due now, for each newly covered company; one covered again is due now and one no
    longer covered is not due. Returns how many are covered (with none, nothing changes: the
    index lists are not loaded yet)."""
    issuers = sorted(covered(s, at))
    if not issuers:
        return 0
    s.execute(insert(SecXbrlIssuer).values([
        {"cik": cik, "status": "new", "taxonomies": [], "facts": 0, "attempted_at": at,
         "failures": 0, "due_at": at} for cik in issuers]).on_conflict_do_nothing())
    s.execute(update(SecXbrlIssuer).where(
        SecXbrlIssuer.cik.in_(issuers), SecXbrlIssuer.due_at.is_(None)).values(due_at=at))
    s.execute(update(SecXbrlIssuer).where(
        SecXbrlIssuer.cik.not_in(issuers), SecXbrlIssuer.due_at.is_not(None)).values(due_at=None))
    return len(issuers)


def overdue_at(row, at: datetime, since: datetime | None = None) -> datetime | None:
    """When a covered company became overdue (None while it is not): not read in full (failing,
    partial or never read) for over ``overdue_days``, or a partial file more than
    ``partial_overdue_reads`` times in a row (from its latest try). One SEC has no facts for is
    never overdue. With ``since`` (``enabled_since``), time before it does not count: a company
    due while collection was off becomes overdue ``overdue_days`` after it was turned on."""
    fetch = config()
    if row.status == "none" or row.reason == "no_xbrl_facts":
        return None
    late = timedelta(days=fetch["overdue_days"])
    starts = [start for start in (row.due_at, row.failing_since) if start is not None]
    found = [max(start, since or start) + late for start in starts]
    if row.reason == "partial_payload" and row.failures > fetch["partial_overdue_reads"]:
        tried = row.attempted_at
        found.append(tried if since is None or tried >= since else since + late)
    return min((moment for moment in found if moment < at), default=None)


def enabled_since(s, at: datetime) -> datetime | None:
    """Since when the poll has found collection on (``enabled_since`` in its result): ``at``
    while its last round found collection off, None before any round recorded it."""
    row = s.get(SourcePoll, KIND)
    result = (row.last_result or {}) if row else {}
    if "enabled_since" not in result:
        return None
    value = result["enabled_since"]
    return datetime.fromisoformat(value) if value else at


def standing(row, at: datetime, since: datetime | None = None) -> tuple[str, bool]:
    """A covered company's state for ``counts`` and whether it is overdue (``overdue_at``)."""
    if row.status == "none" or row.reason == "no_xbrl_facts":
        return "none", False
    label = ("partial" if row.reason == "partial_payload" else "failed" if row.failures
             else "new" if row.status == "new" else "ok")
    return label, overdue_at(row, at, since) is not None


def _covered_rows(s):
    return s.execute(select(SecXbrlIssuer.status, SecXbrlIssuer.reason, SecXbrlIssuer.failures,
                            SecXbrlIssuer.due_at, SecXbrlIssuer.failing_since,
                            SecXbrlIssuer.attempted_at)
                     .where(SecXbrlIssuer.due_at.is_not(None))).all()


def counts(s, at: datetime, rows=None) -> dict[str, int]:
    """The covered companies by ``standing``, and how many of them are overdue."""
    found = dict.fromkeys(("ok", "new", "failed", "partial", "none", "overdue"), 0)
    since = enabled_since(s, at)
    for row in _covered_rows(s) if rows is None else rows:
        label, overdue = standing(row, at, since)
        found[label] += 1
        found["overdue"] += overdue
    return found


def summary(s, at: datetime) -> dict | None:
    """The data page's line: the covered companies (``covered``), their ``counts``, the latest
    full read of any company (``latest_read``), ``overdue_days``, ``overdue_warn_share`` and whether
    the overdue ones are a warning (``overdue_warning``). None before any company is covered."""
    rows = _covered_rows(s)
    if not rows:
        return None
    latest = s.scalar(select(func.max(SecXbrlIssuer.fetched_at)))
    return {"covered": len(rows), **counts(s, at, rows), "latest_read": latest,
            "overdue_days": config()["overdue_days"],
            "overdue_warn_share": config()["overdue_warn_share"],
            "overdue_warning": overdue_warning(s, at, rows) is not None}


def overdue_warning(s, at: datetime, rows=None) -> tuple[int, int, datetime] | None:
    """(overdue, covered, since) when more than ``overdue_warn_share`` of the covered
    companies are overdue, else None. ``since`` is when the share was passed: the time the
    company that took it over became overdue."""
    rows = _covered_rows(s) if rows is None else rows
    since = enabled_since(s, at)
    moments = sorted(filter(None, (overdue_at(row, at, since) for row in rows)))
    allowed = int(config()["overdue_warn_share"] * len(rows))
    if len(moments) <= allowed:
        return None
    return len(moments), len(rows), moments[allowed]


def _today() -> date:
    return now().astimezone(ET).date()


def pending_days(through: date | None, today: date) -> list[date]:
    """Weekdays after ``through`` and before today, oldest first, at most a run's worth."""
    days, day = [], (through or today) + timedelta(days=1)
    while day < today and len(days) < config()["index_days_per_run"]:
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
        raise ValueError("sec_index_header") from None
    found = set()
    for line in lines[start + 1:]:
        parts = line.split("|")
        if len(parts) == 5 and parts[2].strip() in FORMS and parts[0].strip().isdigit():
            found.add(parts[0].strip().zfill(10))
    return found


def read(cik: str) -> tuple[str, xbrl_facts.Parsed | None, str | None]:
    """(status, parsed facts, reason) of one company; a failure every company would meet
    (SEC's wait, no contact, the network) raises."""
    try:
        payload = fetch_sec(URL.format(cik=cik))
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return "none", None, "no_xbrl_facts"
        return "failed", None, f"http_{exc.response.status_code}"
    except ProviderFailure as exc:
        if (decode(str(exc)) or {}).get("code") == "source.sec.file_too_large":
            return "failed", None, "file_too_large"
        raise
    try:
        return "ok", xbrl_facts.parse(json.loads(payload), cik), None
    except (ValueError, TypeError, AttributeError, KeyError) as exc:
        reason = "cik_conflict" if str(exc) == "sec_facts_cik_conflict" else "unreadable"
        logging.warning("sec facts unreadable cik=%s reason=%s", cik, reason)
        return "failed", None, reason


def _partial(row: SecXbrlIssuer, parsed: xbrl_facts.Parsed) -> bool:
    fewer = len(parsed.facts) < config()["partial_share"] * row.facts
    older = row.latest_filed is not None and (
        parsed.latest_filed is None or parsed.latest_filed < row.latest_filed)
    return bool(row.facts) and (fewer or older)


def _next(row: SecXbrlIssuer, at: datetime) -> datetime:
    fetch = config()
    quiet = row.latest_filed is not None and (
        at.astimezone(ET).date() - row.latest_filed).days > fetch["quiet_after_days"]
    return at + timedelta(days=fetch["quiet_refetch_days" if quiet else "refetch_days"])


def _retry(failures: int) -> timedelta:
    fetch = config()
    return min(timedelta(hours=fetch["retry_hours"] * 2 ** max(failures - 1, 0)),
               timedelta(days=fetch["retry_max_days"]))


def _issuer(s, cik: str, token: str) -> SecXbrlIssuer | None:
    idle.fence(s, token)
    row = s.get(SecXbrlIssuer, cik, with_for_update=True)
    return row if row is not None and row.due_at is not None else None


def keep(cik: str, parsed: xbrl_facts.Parsed, token: str, stopping) -> int:
    """Add the facts not kept yet, then mark the company read. Returns the rows added."""
    at = now()
    with session() as s, s.begin():
        row = _issuer(s, cik, token)
        if row is None:
            return 0
        if _partial(row, parsed):
            row.attempted_at, row.reason = at, "partial_payload"
            row.failures += 1
            row.failing_since = row.failing_since or at
            row.due_at = at + timedelta(hours=config()["partial_retry_hours"])
            logging.warning("sec facts retained reason=partial_payload cik=%s facts=%s kept=%s "
                            "times=%s", cik, len(parsed.facts), row.facts, row.failures)
            return 0
    with session() as s:
        new = xbrl_facts.unsaved(s, cik, parsed)
    added, size = 0, config()["rows_per_write"]
    for start in range(0, len(new), size):
        if stopping():
            raise idle.LeaseLost
        with session() as s, s.begin():
            idle.fence(s, token)
            added += xbrl_facts.write(s, cik, parsed, new[start:start + size])
    with session() as s, s.begin():
        row = _issuer(s, cik, token)
        if row is None:
            return added
        row.status, row.taxonomies, row.facts = "ok", list(parsed.taxonomies), len(parsed.facts)
        row.latest_filed, row.fetched_at, row.attempted_at = parsed.latest_filed, at, at
        row.failures, row.reason, row.failing_since = 0, None, None
        row.due_at = xbrl_late.after_read(s, row, parsed, FORMS, at) or _next(row, at)
    return added


def failed(cik: str, status: str, reason: str, token: str) -> None:
    at = now()
    with session() as s, s.begin():
        row = _issuer(s, cik, token)
        if row is None:
            return
        row.attempted_at, row.reason = at, reason
        if status == "none":
            # A company read before keeps its state; its kept facts stay readable.
            if row.fetched_at is None:
                row.status = "none"
            else:
                logging.warning("sec facts gone cik=%s kept=%s", cik, row.facts)
            row.failures, row.failing_since = 0, None
            row.due_at = at + timedelta(days=config()["none_days"])
        else:
            # A failed read keeps the facts read before.
            row.failures += 1
            row.failing_since = row.failing_since or at
            row.status = row.status if row.status == "ok" else "failed"
            row.due_at = at + _retry(row.failures)


def _state(s) -> SecXbrlState:
    state = s.get(SecXbrlState, 1, with_for_update=True)
    if state is None:
        state = SecXbrlState(id=1, index_through=_today() - timedelta(days=1), updated_at=now())
        s.add(state)
        s.flush()
    return state


def _due(s, at: datetime) -> str | None:
    return s.scalar(select(SecXbrlIssuer.cik).where(SecXbrlIssuer.due_at <= at)
                    .order_by(SecXbrlIssuer.due_at, SecXbrlIssuer.cik).limit(1))


def _index(day: date, token: str, listings: dict) -> bool:
    """Read one day's index; False when SEC has not published it yet (see the module notes)."""
    try:
        found = daily_index.read(day, _today(), listings, fetch_sec, filers)
    except ProviderFailure:
        with session() as s, s.begin():
            idle.fence(s, token)
            row = s.get(SourcePoll, KIND, with_for_update=True)
            row.last_result = daily_index.pause(row.last_result, now())
        return False
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 404:
            raise
        if (_today() - day).days <= config()["index_wait_days"]:
            logging.info("sec facts index missing day=%s", day)
            return False
        found = set()  # SEC was closed that day
    if found is None:
        return False
    with session() as s, s.begin():
        idle.fence(s, token)
        if found:
            s.execute(update(SecXbrlIssuer).where(
                SecXbrlIssuer.cik.in_(sorted(found)), SecXbrlIssuer.due_at.is_not(None))
                .values(due_at=now(), report_filed=day))
        state = _state(s)
        state.index_through, state.updated_at = day, now()
    return True


def _round(stopping, totals: dict, index: bool) -> tuple[timedelta, bool]:
    """Steps on the lease's turns until ``run_seconds``: the wait before the next round, and
    whether to give up the lease (not while only waiting for a turn, so it still counts as
    waiting). Adds the facts left out of the files read to ``totals``."""
    began, listings = time.monotonic(), {}
    while not stopping():
        if time.monotonic() - began > config()["run_seconds"]:
            return timedelta(seconds=5), True
        with session() as s, s.begin():
            at = now()
            claim = idle.claim(s, KIND, blocked=idle.rules(s, at, idle.busy(s, None)), at=at)
            if not claim.token:
                return timedelta(seconds=claim.wait or 60), False
            days = pending_days(_state(s).index_through, _today()) if index else []
            cik = None if days else _due(s, at)
            late = None if days or cik else xbrl_late.due(s, at, KIND)
        if days:
            index = _index(days[0], claim.token, listings)
            continue
        if late is not None:
            xbrl_late.step(late, claim.token, KIND)
            continue
        if cik is None:
            return timedelta(minutes=10), True
        status, parsed, reason = read(cik)
        if status == "ok":
            totals["skipped"] += parsed.skipped
            totals["repeated"] += parsed.repeated
            added = keep(cik, parsed, claim.token, stopping)
            logging.info("sec facts read cik=%s facts=%s added=%s skipped=%s repeated=%s",
                         cik, len(parsed.facts), added, parsed.skipped, parsed.repeated)
        else:
            failed(cik, status, reason, claim.token)
    raise idle.LeaseLost


def _enabled(s) -> bool:
    policy = s.get(CollectionStrategy, "sec")
    return bool(config()["enabled"] and policy and policy.enabled and sec_configured())


def _work(s, at: datetime, index: bool) -> bool:
    state = s.get(SecXbrlState, 1)
    if state is None or (index and pending_days(state.index_through, _today())):
        return True
    return _due(s, at) is not None or xbrl_late.due(s, at, KIND) is not None


def due() -> bool:
    stamp = now()
    if not idle.in_window(stamp):
        return False
    with session() as s:
        row = s.get(SourcePoll, KIND)
        return row is None or row.next_poll_at <= stamp


def release() -> None:
    with session() as s, s.begin():
        idle.release(s, KIND)


def run(stopping) -> None:
    stamp = now()
    with session() as s, s.begin():
        row = s.get(SourcePoll, KIND, with_for_update=True)
        if row is None:
            row = SourcePoll(source=KIND, next_poll_at=stamp, last_result={})
            s.add(row)
        row.last_polled_at = stamp
        if not _enabled(s):
            row.last_result = {**(row.last_result or {}), "enabled_since": None}
            row.next_poll_at = stamp + timedelta(minutes=10)
            idle.release(s, KIND, "disabled")
            return
        if not (row.last_result or {}).get("enabled_since"):
            row.last_result = {**(row.last_result or {}), "enabled_since": stamp.isoformat()}
        synced = (row.last_result or {}).get("synced_at")
        if synced is None or stamp - datetime.fromisoformat(synced) >= timedelta(
                minutes=config()["sync_minutes"]):
            row.last_result = {**(row.last_result or {}), "synced_at": stamp.isoformat(),
                               "covered": sync(s, stamp), "counts": counts(s, stamp)}
        index = not daily_index.paused(row.last_result, stamp)
        if not _work(s, stamp, index):
            row.next_poll_at = stamp + timedelta(minutes=10)
            idle.release(s, KIND)
            return
        # Until this round ends; a round left by a stopped worker frees it after the lease.
        row.next_poll_at = stamp + timedelta(seconds=config()["run_seconds"] + 60)
    delay, done = timedelta(seconds=60), True
    totals = {"skipped": 0, "repeated": 0}
    try:
        delay, done = _round(stopping, totals, index)
    except (httpx.HTTPError, ProviderFailure) as exc:
        logging.info("sec facts source retry type=%s", type(exc).__name__)
        delay = timedelta(seconds=max(300, getattr(exc, "retry_seconds", 0) or 0))
    except idle.LeaseLost:
        done = False
    finally:
        # Also after an unexpected error: the next try waits and the idle lease is free at once.
        with session() as s, s.begin():
            row, at = s.get(SourcePoll, KIND, with_for_update=True), now()
            row.next_poll_at = at + delay
            result = dict(row.last_result or {})
            for key, value in totals.items():
                result[key] = result.get(key, 0) + value
            row.last_result = {**result, "counts": counts(s, at)}
            if done:
                idle.release(s, KIND)


POLL = PollSpec(KIND, LANE, due, run, release)
