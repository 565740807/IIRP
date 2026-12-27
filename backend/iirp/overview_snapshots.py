"""Watched companies' overview reads, computed ahead by the worker.

Read cold from the disk, a company page's history (six months of filings, every page),
Insider summary, price windows, seasonality, chart bars and classification are its slowest
blocks. For each watched code's company the worker reads them ahead (``BLOCKS``) and keeps
every response with the inputs it depends on (``OverviewSnapshot``). A read with exactly the
page's default parameters (``params``; a later history page: its cursor in the snapshot's
reading session) is answered from it, reading that row only: while its inputs are current it
is the read at its ``read_at``, which is its ``as_of`` (a later filing is not in it and stays
unseen). The scheduler compares the inputs every minute; a snapshot whose inputs changed (or
whose day passed) is answered marked stale (``HEADER``) while a new read is queued. Expired,
it is not used; a code removed from the watchlist loses its snapshots.

Inputs: the day (the window starts six months before today, US Eastern), the company's
trades accepted in the window (newest acceptance and count), the price check settings, the
24-hour price caches of the codes read and the result of each price checked against the
latest quote, so a quote moving a trade across the threshold makes it stale.

The windows, the seasonality, the chart's bars and the classification (``PRICE_BLOCKS``) keep
the read from storage alone (``insider_windows.stored_windows``, ``seasonality.stored``,
``iirp.market.cache.chart_bars``, ``iirp.market.classification.classify``); a request
finishes the first two with today's quote as a read does (``with_today``). A windows snapshot
answers exactly the trades and n it was read for (those the page asks for from the history);
the seasonality and the classification answer its code, the bars its code from six months
back. Their inputs are the day and what the read takes from storage besides the bars, with
the bars' version (``bars_version``: the daily update moves a series' fetch time and latest
session), so the 17:30 update makes them stale; the classification's (sector and indexes, a
few small reads) are the read itself. An optional feature's blocks
(``iirp.extensions.OverviewBlock``) are read and checked the same way for the stock's code.

One company per job (``KIND``); a job gives way to SEC work (filings, imports) and a busy
disk, and a database wait only reserves its own company. It gives way to SEC work at most
SEC_TIMES times or SEC_SECONDS in all (``SecWaits``, kept in its checkpoint across claims), then
reads while SEC work runs; a busy disk still makes it wait, however often (``busy_for``, which
the page snapshot job shares).
A guest process (``iirp.access.guest``) neither reads them nor queues a read: only watched companies
have snapshots, so an answer from one (its header, its read time) would tell which; a guest's
read computes.
"""

import hashlib
import json
import logging
import time
import traceback
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta

from dateutil.relativedelta import relativedelta
from fastapi.encoders import jsonable_encoder
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import defer

from iirp.access import guest
from iirp.analysis.calendar import ET
from iirp.db import READ_ONLY, session, statement_head
from iirp.messages import UserError, msg
from iirp.models import (
    ACTIVE,
    Job,
    OverviewSnapshot,
    PriceCache,
    Security,
    SourcePoll,
    TransactionEvent,
    WatchlistItem,
    now,
)

KIND = "overview_snapshot"
BLOCKS = ("history", "summary", "windows", "seasonality", "bars", "classification")
PRICE_BLOCKS = ("windows", "seasonality", "bars", "classification")
# Responses are cached at most this long (analysis results expire after 24 hours); a
# history also ends with the reading session its later pages need (12 hours).
HOURS = 24
SESSION_MARGIN = timedelta(minutes=10)
# The history pages the page reads at most (frontend readHistory).
MAX_ROWS = 2000
# The response header naming the snapshot served: "current" or "stale".
HEADER = "X-Overview-Snapshot"
CHECK_SECONDS = 60
# A company whose read failed waits this long before it is read again.
FAILED_WAIT = timedelta(minutes=15)
SEC_WAIT, PRESSURE_WAIT, PRESSURE_FULL_AVG10 = 60, 120, 10.0
# A job gives way to SEC work until it has done so SEC_TIMES times or for more than SEC_SECONDS.
SEC_TIMES, SEC_SECONDS = 2, 120
SEC_KEY = "sec_waits"
_last_check = 0.0


@dataclass(frozen=True)
class SecWaits:
    """How long a job has given way to SEC work, kept in its checkpoint (``SEC_KEY``): the
    waits, their seconds until the claims that followed them, and while it waits for SEC work,
    when that wait began (``since``) and the claim it gave back (``attempt``)."""

    times: int = 0
    seconds: float = 0.0
    since: str | None = None
    attempt: int | None = None

    @classmethod
    def claimed(cls, checkpoint, attempts, at):
        """The waits as the job's claim number ``attempts`` at ``at`` finds them: the last one
        counts until now when this claim is the one that followed it (not one after a database
        wait)."""
        saved = cls(**((checkpoint or {}).get(SEC_KEY) or {}))
        if saved.since is None or saved.attempt != attempts - 1:
            return replace(saved, since=None, attempt=None)
        waited = (at - datetime.fromisoformat(saved.since)).total_seconds()
        return cls(saved.times, round(saved.seconds + max(waited, 0.0), 1))

    def done(self):
        """Whether the job no longer gives way to SEC work."""
        return self.times >= SEC_TIMES or self.seconds > SEC_SECONDS

    def waiting(self, attempts, at):
        """The waits with one more for SEC work beginning at ``at``."""
        return replace(self, times=self.times + 1, since=at.isoformat(), attempt=attempts)

    def result(self):
        """The waits as a finished job's result records them (none when it never waited)."""
        return {SEC_KEY: {"times": self.times, "seconds": self.seconds}} if self.times else {}


def _features():
    """The optional features' blocks by key."""
    from iirp.extensions import provided

    return {spec.key: spec for spec in provided("OVERVIEW_BLOCKS")}


def blocks():
    """Every block read for a watched company: the overview's own, then the features'."""
    return (*BLOCKS, *_features())


def priced(block):
    """Whether a block keeps a read finished on request (``PRICE_BLOCKS``, features')."""
    return block in PRICE_BLOCKS or block in _features()


def params(block, at):
    """The request parameters a block's snapshot answers: the page's defaults."""
    day = at.astimezone(ET).date()
    if block == "history":
        return {"start_date": (day - relativedelta(months=6)).isoformat(),
                "end_date": day.isoformat(), "limit": 200}
    return {"months": 6}


def _compute(s, block, issuer_id, at):
    """[(block, response)]: the summary, or each page of the history (``history``, then
    ``history:200``, ... as its cursors name them, up to the page's 2000 rows)."""
    from iirp.api.insider_schemas import EntityHistoryOutput
    from iirp.api.overview import InsiderSummaryOutput
    from iirp.insider import transactions
    from iirp.insider.summary import insider_summary

    if block == "summary":
        result = jsonable_encoder(insider_summary(s, issuer_id, months=6, at=at))
        return [(block, InsiderSummaryOutput.model_validate(result).model_dump(mode="json"))]
    query, pages, cursor = params(block, at), [], ""
    while True:
        result = transactions.entity_history("company", issuer_id, query["start_date"],
                                             query["end_date"], 0, "transaction", cursor,
                                             query["limit"])
        pages.append(EntityHistoryOutput.model_validate(result).model_dump(mode="json"))
        cursor = pages[-1]["data"]["next_cursor"] or ""
        if not cursor or len(pages) * query["limit"] >= MAX_ROWS:
            return [(f"{block}:{offset}" if offset else block, page) for offset, page in
                    zip(range(0, MAX_ROWS, query["limit"]), pages)]


# Raised when a block's response gains fields: a snapshot saved without them is then stale.
SHAPE = 2


def _settings():
    from iirp.insider.prices import overview_settings

    return json.loads(json.dumps({**overview_settings(), "shape": SHAPE}, sort_keys=True,
                                 default=str))


def _events(s, issuer_id, at):
    """Newest acceptance and count of the company's trades accepted in the window, with its
    predecessors' accepted before they were replaced. Each issuer's part is one range of the
    (issuer, acceptance) index, read from the index alone; one statement over every part (an
    OR) is a bitmap scan, which reads each row of the window from the wide table."""
    from iirp.market.predecessors import issuer_parts

    start = datetime.combine(at.astimezone(ET).date() - relativedelta(months=6),
                             datetime.min.time(), ET)
    accepted_day = func.date(func.timezone("America/New_York", TransactionEvent.accepted_at))
    # The parts are different issuers' rows, so their counts add up.
    reads = [s.execute(select(func.max(TransactionEvent.accepted_at), func.count())
                       .where(part, TransactionEvent.accepted_at >= start)).one()
             for part in issuer_parts(s, issuer_id, day=accepted_day)]
    newest = max((latest for latest, _ in reads if latest), default=None)
    return [newest.isoformat() if newest else None, sum(count for _, count in reads)]


def _caches(s, symbols, at):
    """Ids and earliest expiry of the live 24-hour price caches of these codes."""
    codes = sorted({symbol.replace(".", "-") for symbol in symbols if symbol})
    if not codes:
        return [], None
    rows = s.execute(select(PriceCache.id, PriceCache.expires_at)
                     .join(Security, Security.id == PriceCache.security_id)
                     .where(Security.symbol.in_(codes), PriceCache.expires_at > at)).all()
    return sorted(row.id for row in rows), min((row.expires_at for row in rows), default=None)


def _checks_hold(s, checks):
    """Whether every price checked against the latest quote gives the same result now."""
    from iirp.insider.prices import price_check
    from iirp.market.stock_quotes import stock_quote_views

    if not checks:
        return True
    quotes = {item["symbol"]: item for item in stock_quote_views(s, sorted({c[0] for c in checks}))}
    return all(price_check(price, None, quotes.get(symbol))["status"] == status
               for symbol, price, status in checks)


def inputs(s, issuer_id, at, symbols):
    """Everything but the quote checks that a read at ``at`` depends on."""
    return {"day": at.astimezone(ET).date().isoformat(), "events": _events(s, issuer_id, at),
            "settings": _settings(), "caches": _caches(s, symbols, at)[0]}


def price_inputs(s, block, query, at):
    """A windows, seasonality or chart read's inputs from storage now (``PRICE_BLOCKS``)."""
    from iirp.analysis import insider_windows, seasonality
    from iirp.market.cache import chart_inputs
    from iirp.market.classification import classify

    if block == "windows":
        return insider_windows.stored_inputs(s, _items(query["items"]))
    if block == "bars":
        return chart_inputs(s, query["ticker"])
    if block == "classification":
        # A handful of small reads: the inputs are the read itself.
        return jsonable_encoder(classify(s, query["symbol"]))
    if block == "seasonality":
        return seasonality.inputs(s, query["symbol"], at)
    return _features()[block].inputs(s, query["symbol"], at)


def _items(param):
    """The windows request's items, read as the request reads them."""
    from iirp.api.insider import _keys

    return _keys(param)


def window_query(pages, n):
    """The windows request the page makes from these history pages (frontend ``tradeKeys``
    and ``windowParam``): each code and day once, in the browser's order of their keys."""
    unique = {}
    for page in pages:
        for row in page["data"]["items"]:
            day = None if row.get("date_anomaly") else row.get("transaction_date")
            if row.get("ticker") and day:
                unique[f"{row['ticker'].upper()}|{day[:10]}"] = {**row, "day": day[:10]}
    rows = [unique[key] for key in sorted(unique, key=_collation)]
    return {"items": ",".join(f"{row['ticker']}|{row['day']}|{row.get('issuer_id') or ''}"
                              for row in rows), "n": n}


def _collation(key):
    """``localeCompare``'s order of these characters: punctuation (``-`` before ``.``), the
    ``|`` symbol, digits, letters. Another order only means the page's request is computed."""
    return [(0, "-.".index(c)) if c in "-." else (1, c) if c == "|" else (2, c) if c.isdigit()
            else (3, c) for c in key]


def current(s, row, at):
    """Whether a snapshot's inputs are still those of a read now."""
    saved = row.inputs
    if priced(row.block):
        return saved["day"] == str(at.astimezone(ET).date()) \
            and saved["prices"] == price_inputs(s, row.block, saved["query"], at)
    now_inputs = inputs(s, row.issuer_id, at, saved["symbols"])
    return all(saved[key] == value for key, value in now_inputs.items()) \
        and _checks_hold(s, saved["checks"])


def lookup(block, issuer_id, query, at=None, cursor=""):
    """(response, stale) of a watched company's block for exactly the default ``query``
    (a later history page: its ``cursor`` in the snapshot's reading session), else None: the
    caller computes, as in a guest process. The owner page can queue a new read for a stale
    snapshot."""
    from iirp.insider.common import _cik

    at = at or now()
    session_id, _, offset = cursor.partition(":")
    if guest() or query != params(block, at) or (cursor and not offset.isdigit()):
        return None
    try:
        issuer_id = _cik(issuer_id)
    except UserError:
        return None  # the read reports it
    with session() as s:
        row = s.get(OverviewSnapshot, (issuer_id, f"{block}:{offset}" if cursor else block))
        # The snapshot's own parameters: a history of an earlier day does not answer today's.
        if row is None or row.expires_at <= at or query != params(block, datetime.combine(
                date.fromisoformat(row.inputs["day"]), datetime.min.time(), ET)) \
                or (cursor and row.data["data"]["session_id"] != session_id):
            return None
        # Only this row is read: the scheduler compares the inputs read from the disk.
        data, stale = row.data, row.stale_at is not None or row.inputs["day"] != str(
            at.astimezone(ET).date()) or row.inputs["settings"] != _settings()
    if stale:
        request(issuer_id, row.ticker)
    return data, stale


def lookup_prices(block, issuer_id, query, at=None):
    """(saved read, stale) of a watched company's windows or seasonality for exactly the
    ``query`` it was read for, else None (also in a guest process); the caller finishes it with
    today's quote. A stale snapshot can queue a new read for the owner page."""
    at = at or now()
    if guest() or not issuer_id:
        return None
    with session() as s:
        row = s.get(OverviewSnapshot, (issuer_id, block))
        if row is None or row.expires_at <= at or row.inputs["query"] != query:
            return None
        data, stale = row.data, row.stale_at is not None or row.inputs["day"] != str(
            at.astimezone(ET).date())
    if stale:
        request(issuer_id, row.ticker)
    return data, stale


def pending(s, kind, field, at):
    """Targets reserved by database waits, or None if a job already takes the next turn."""
    from iirp.jobs.queue import DB_RETRY

    waiting = set()
    jobs = select(Job.status, Job.available_at, Job.target[field].astext.label("key"),
                  Job.checkpoint[DB_RETRY].is_not(None).label("retry"))
    for job in s.execute(jobs.where(Job.kind == kind, Job.status.in_(ACTIVE))):
        if job.status != "RETRY_WAIT" or not job.retry or job.available_at <= at:
            return None
        waiting.add(job.key)
    return waiting


def request(issuer_id, ticker, s=None):
    """Queue one company read from the owner page."""
    if guest() or READ_ONLY.get():
        return None
    if s is None:
        with session() as s, s.begin():
            return request(issuer_id, ticker, s)
    waiting = pending(s, KIND, "issuer_id", now())
    if waiting is None or issuer_id in waiting:
        return None
    return _queue(s, issuer_id, ticker)


def _queue(s, issuer_id, ticker):
    # Concurrent page and scheduler requests share the active-key unique index.
    key = hashlib.sha256(f"{KIND}:{issuer_id}".encode()).hexdigest()
    return s.scalar(insert(Job).values(
        kind=KIND, title=msg("job.title.overview_snapshot", symbol=ticker),
        target={"issuer_id": issuer_id, "ticker": ticker}, trigger="automatic",
        idempotency_key=key, priority=40).on_conflict_do_nothing().returning(Job))


def schedule(s):
    """Every CHECK_SECONDS: mark the snapshots whose inputs changed stale and queue the first
    watched company whose snapshot is missing, expired or stale; drop those of codes no longer
    watched (``iirp.watchlist.remove`` drops them at once)."""
    global _last_check
    if time.monotonic() - _last_check < CHECK_SECONDS:
        return
    _last_check = time.monotonic()
    from iirp.watchlist import _names

    at = now()
    s.execute(delete(OverviewSnapshot).where(
        OverviewSnapshot.ticker.not_in(select(WatchlistItem.ticker))))
    order = list(s.scalars(select(WatchlistItem.ticker).order_by(WatchlistItem.position,
                                                                 WatchlistItem.added_at)))
    saved = {}
    for row in s.scalars(select(OverviewSnapshot).options(defer(OverviewSnapshot.data)).where(
            OverviewSnapshot.ticker.in_(order), OverviewSnapshot.block.in_(blocks()))):
        saved.setdefault(row.ticker, {})[row.block] = row
    # Only a code without snapshots yet (just added) is looked up by name.
    names = _names(s, [ticker for ticker in order if ticker not in saved])
    failed = set(s.scalars(select(Job.target["issuer_id"].astext).where(
        Job.kind == KIND, Job.status == "FAILED", Job.finished_at > at - FAILED_WAIT)))
    due = []
    for ticker in order:
        rows = saved.get(ticker, {})
        issuer_id = next(iter(rows.values())).issuer_id if rows else names[ticker][1]
        if issuer_id is None:
            continue
        stale = any(row.stale_at for row in rows.values())
        if rows and not stale and not all(current(s, row, at) for row in rows.values()):
            s.execute(update(OverviewSnapshot).where(OverviewSnapshot.issuer_id == issuer_id)
                      .values(stale_at=at))
            stale = True
        missing = set(rows) != set(blocks()) or any(row.expires_at <= at for row in rows.values())
        if issuer_id not in failed and (stale or missing):
            due.append((issuer_id, ticker))
    if not due or guest() or READ_ONLY.get():
        return
    waiting = pending(s, KIND, "issuer_id", at)
    if waiting is None:
        return
    for issuer_id, ticker in due:
        if issuer_id not in waiting:
            _queue(s, issuer_id, ticker)
            break


def _busy(s):
    """(reason, seconds) when the read gives way: SEC work (filings, imports) running or its
    latest poll under way, or IO pressure on the database server (``_pressure``)."""
    from iirp.extensions import job_specs
    from iirp.jobs.registry import CORE_LANES
    from iirp.sec.poll import SOURCE

    kinds = set(CORE_LANES["sec"][1]) | {kind for kind, spec in job_specs().items()
                                          if spec.provider == "sec"}
    current_time = now()
    if s.scalar(select(Job.id).where(Job.kind.in_(kinds), Job.status == "RUNNING",
                                     Job.lease_until > current_time).limit(1)) \
            or s.scalar(select(SourcePoll.source).where(SourcePoll.source == SOURCE,
                                                       SourcePoll.lease_until > current_time)):
        return "sec_busy", SEC_WAIT
    return _pressure(s)


def _pressure(s):
    """("io_pressure", seconds) while the database server's tasks stall on IO more than
    PRESSURE_FULL_AVG10 % (``jobs.idle.io_pressure``)."""
    from iirp.jobs.idle import io_pressure

    pressure = io_pressure(s)
    if pressure is not None and pressure > PRESSURE_FULL_AVG10:
        return "io_pressure", PRESSURE_WAIT
    return None


def busy_for(s, job):
    """(reason, waits): why this claim of ``job`` gives way (``_busy``; None when it reads) and
    its SEC waits (``SecWaits``) counting this one. After SEC_TIMES waits or more than SEC_SECONDS
    of them the job reads while SEC work runs; a busy disk still makes it wait."""
    reason = _busy(s)
    attempts, checkpoint = s.execute(select(Job.attempts, Job.checkpoint)
                                     .where(Job.id == job.id)).one()
    at = now()
    waits = SecWaits.claimed(checkpoint, attempts, at)
    if reason and reason[0] == "sec_busy" and waits.done():
        logging.info("%s reads during SEC work id=%s waits=%s seconds=%.0f",
                     job.kind.replace("_", " "), job.id, waits.times, waits.seconds)
        reason = _pressure(s)
    if reason and reason[0] == "sec_busy":
        waits = waits.waiting(attempts, at)
    return reason, waits


def give_way(job, reason, waits):
    """Hand the job back to the queue for ``reason`` (``busy_for``), keeping its SEC waits."""
    from iirp.jobs.queue import fenced

    saved = {SEC_KEY: asdict(waits)} if waits.times else {}
    return fenced(job, status="QUEUED", retry_seconds=reason[1],
                  checkpoint={"reason": reason[0], **saved})


def _read(block, issuer_id, ticker, symbols):
    """The block's snapshot rows (a history has one per page). Their inputs are read before
    their data, so a change committed meanwhile makes them stale rather than hiding; they are
    saved stale when the codes read (``symbols``: those of the previous snapshot) or their
    caches changed while computing."""
    from iirp.insider.overview import PRICE_READS

    at, reads = now(), {"symbols": set(), "checks": []}
    with session() as s:
        before = inputs(s, issuer_id, at, symbols)
    token = PRICE_READS.set(reads)
    try:
        with session() as s:
            blocks = _compute(s, block, issuer_id, at)
            caches, cache_expiry = _caches(s, reads["symbols"], at)
    finally:
        PRICE_READS.reset(token)
    moved = sorted(reads["symbols"]) != sorted(symbols) or caches != before["caches"]
    expires = min(at + timedelta(hours=HOURS), cache_expiry or at + timedelta(hours=HOURS))
    if block == "history":
        # The history's as_of is the time its reading session froze the filings; later pages
        # are read from that session, which lasts 12 hours.
        at = datetime.fromisoformat(blocks[0][1]["data"]["as_of"])
        expires = min(expires, at + timedelta(hours=12) - SESSION_MARGIN)
    saved = {**before, "symbols": sorted(reads["symbols"]), "checks": reads["checks"]}
    return [{"issuer_id": issuer_id, "block": name, "ticker": ticker, "data": data,
             "inputs": saved, "read_at": at, "expires_at": expires,
             "stale_at": now() if moved else None} for name, data in blocks]


def _read_prices(block, issuer_id, ticker, query):
    """A windows, seasonality or chart snapshot row: the read from the saved prices alone,
    its inputs read before it, so a change committed meanwhile makes it stale rather than
    hiding."""
    from iirp.analysis import insider_windows, seasonality
    from iirp.market.cache import chart_bars
    from iirp.market.classification import classify

    at = now()
    with session() as s:
        before = price_inputs(s, block, query, at)
        if block == "windows":
            data = insider_windows.stored_windows(s, _items(query["items"]), query["n"])
        elif block == "bars":
            data = chart_bars(s, query["ticker"], date.fromisoformat(query["start_date"]))
        elif block == "classification":
            data = classify(s, query["symbol"])
        elif block == "seasonality":
            data = seasonality.stored(s, query["symbol"], at)
        else:
            data = _features()[block].read(s, query["symbol"], at)
    saved = {"day": str(at.astimezone(ET).date()), "query": query, "prices": before}
    return [{"issuer_id": issuer_id, "block": block, "ticker": ticker,
             "data": jsonable_encoder(data), "inputs": saved, "read_at": at,
             "expires_at": at + timedelta(hours=HOURS), "stale_at": None}]


def _price_query(block, ticker, pages):
    """The query the page asks this block for, from its history pages."""
    from iirp.analysis.insider_windows import provider_symbol
    from iirp.events.service import window_defaults

    if block == "windows":
        return window_query(pages, window_defaults()["insider"])
    ticker = pages[0]["data"]["entity"].get("ticker") or ticker
    if block == "bars":
        # The chart's six months from the page's code, as the windows were read for it.
        return {"ticker": provider_symbol(ticker),
                "start_date": params("history", now())["start_date"]}
    if block not in ("seasonality", "classification"):
        # The company's first listed code ("LEN, LEN.B"), as the page reads the stock.
        return {"symbol": ticker.split(",")[0].strip().upper().replace(".", "-")}
    return {"symbol": ticker.strip().upper().replace(".", "-")}


def run_snapshot(job, stopping, work):
    """Handle errors from preparation through publication, after the transaction rolls back."""
    from iirp.jobs import transient
    from iirp.jobs.queue import fenced

    try:
        return work(job, stopping)
    except SQLAlchemyError as exc:
        # Keep the call site without logging SQL parameters or the snapshot payload.
        logging.error("snapshot interrupted id=%s kind=%s type=%s statement=%s\n%s",
                      job.id, job.kind, type(exc).__name__, statement_head(exc),
                      "".join(traceback.format_tb(exc.__traceback__)))
        if transient.passing(exc):
            return transient.wait_or_fail(job, exc)
        # Report whether the fence accepted the failure, as for other snapshot writes.
        return fenced(job, status="FAILED", error=msg("job.interrupted", error=type(exc).__name__))


def run(job, stopping):
    """Read one company's blocks and save them under the job's lease."""
    return run_snapshot(job, stopping, _run)


def _run(job, stopping):
    from iirp.jobs.queue import fenced

    issuer_id, ticker = job.target["issuer_id"], job.target["ticker"]
    with session() as s:
        reason, waits = busy_for(s, job)
        watched = s.get(WatchlistItem, ticker) is not None
        prior = {row.block: row.inputs["symbols"] for row in s.scalars(
            select(OverviewSnapshot).options(defer(OverviewSnapshot.data)).where(
                OverviewSnapshot.issuer_id == issuer_id, OverviewSnapshot.block.in_(BLOCKS),
                OverviewSnapshot.block.not_in(PRICE_BLOCKS)))}
    if reason:
        return give_way(job, reason, waits)
    if not watched:
        return fenced(job, status="SUCCEEDED", result={"skipped": "not_watched"})
    rows, started = [], time.monotonic()
    for block in blocks():
        if stopping() or not fenced(job):
            return None
        if priced(block):
            pages = [row["data"] for row in rows if row["block"].startswith("history")]
            rows += _read_prices(block, issuer_id, ticker, _price_query(block, ticker, pages))
            continue
        read = _read(block, issuer_id, ticker, prior.get(block, []))
        if read[0]["stale_at"]:
            # Once more with the codes now known (first read of a company, a new code).
            read = _read(block, issuer_id, ticker, read[0]["inputs"]["symbols"])
        rows += read

    def write(s, _current):
        # Pages the history no longer has.
        s.execute(delete(OverviewSnapshot).where(
            OverviewSnapshot.issuer_id == issuer_id,
            OverviewSnapshot.block.not_in([row["block"] for row in rows])))
        statement = insert(OverviewSnapshot).values(rows)
        s.execute(statement.on_conflict_do_update(
            index_elements=[OverviewSnapshot.issuer_id, OverviewSnapshot.block],
            set_={key: statement.excluded[key] for key in
                  ("ticker", "inputs", "data", "read_at", "expires_at", "stale_at")}))

    result = {"blocks": len(rows), "seconds": round(time.monotonic() - started, 3),
              **waits.result()}
    return fenced(job, business_write=write, status="SUCCEEDED", result=result)
