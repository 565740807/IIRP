"""First-screen reads, served before their worker refresh touches cold fact tables.

The existing overview lane serializes these reads with company read-ahead. Its SEC/IO
yield (``overview_snapshots.busy_for``: at most SEC_TIMES waits or SEC_SECONDS for SEC work, a
busy disk however often) and failure backoff apply unchanged. Only the worker compares inputs;
a request reads its own row and serves stale data for at most 24 hours. Board data contains facts
alone; its request overlays current quotes and time-dependent marks. A guest process
(``iirp.access.guest``) only reads: a missing parameter set is computed by its request and
never registered, so a guest's filters neither queue work nor evict the owner's snapshots. Nor
is a guest answered from one: the worker reads them as the owner, whose watchlist decides which
series hold sizes and splits, and whether one is served (its header, its read time) would tell
a guest so; a guest's read computes.
"""
import hashlib
import inspect
import json
import logging
import time
from datetime import timedelta
from decimal import Decimal

from fastapi.encoders import jsonable_encoder
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import defer

from iirp import overview_snapshots as company
from iirp.access import guest
from iirp.analysis.calendar import ET
from iirp.db import READ_ONLY, session
from iirp.messages import msg
from iirp.models import (
    FeedRevision,
    IndexConstituentState,
    Job,
    LongPriceSeries,
    MarketQuote,
    PageSnapshot,
    PriceCache,
    SourcePoll,
    StockSize,
    WatchlistItem,
    now,
)

KIND = "page_snapshot"
MAX_SNAPSHOTS = 32
KINDS = ("board", "overview")
RECHECK = timedelta(minutes=5)
MONEY = ("min_amount", "min_market_cap", "min_price", "min_dollar_volume")
_last_check = 0.0


def normalized(kind, query):
    """Explicit defaults, decimal spellings and argument order share one key."""
    from iirp.insider.overview import overview

    defaults = inspect.signature(overview).parameters
    result = {}
    for key, value in query.items():
        value = Decimal(str(value)) if key in MONEY else value
        if value != defaults[key].default:
            if key in MONEY:
                value = format(value, "f")
                value = value.rstrip("0").rstrip(".") if "." in value else value
            result[key] = value
    return result


def key_for(kind, query):
    return hashlib.sha256(json.dumps([kind, query], sort_keys=True).encode()).hexdigest()


def _stale(row, at):
    return row.stale_at is not None or row.expires_at <= at or row.read_at + RECHECK <= at \
        or row.inputs.get("day") != str(at.astimezone(ET).date()) \
        or row.inputs.get("settings") != company._settings()


def lookup(kind, query, response, at=None):
    """A read never waits for recomputation or probes the underlying fact tables."""
    at = at or now()
    if guest():
        return None
    query = normalized(kind, query)
    key = key_for(kind, query)
    with session() as s:
        row = s.get(PageSnapshot, key)
        if row is not None and row.data is not None \
                and row.read_at + timedelta(hours=company.HOURS) > at:
            response.headers[company.HEADER] = "stale" if _stale(row, at) else "current"
            return row.data
    if READ_ONLY.get():
        return None
    # Register a missing parameter set for the worker. The row lock never queues behind
    # another request; its registration or the next request will arrange the same read.
    try:
        with session() as s, s.begin():
            register(s, kind, query, at)
    except SQLAlchemyError:
        logging.exception("page snapshot registration failed kind=%s", kind)
    return None


def _guard(s):
    """The shared control table serializes only cache registration, never computation."""
    s.execute(insert(SourcePoll).values(source="page_snapshots").on_conflict_do_nothing())
    return s.scalar(select(SourcePoll.source).where(SourcePoll.source == "page_snapshots")
                     .with_for_update(skip_locked=True)) is not None


def register(s, kind, query, at, *, request=True):
    if not _guard(s):
        return
    key = key_for(kind, query)
    row = s.get(PageSnapshot, key, options=[defer(PageSnapshot.data)])
    if row is None:
        rows = s.execute(select(PageSnapshot.key).where(
            PageSnapshot.kind.in_(KINDS)).order_by(PageSnapshot.read_at)).scalars().all()
        if len(rows) >= MAX_SNAPSHOTS:
            defaults = {key_for(name, {}) for name in KINDS}
            victim = next(item for item in rows if item not in defaults)
            s.execute(delete(PageSnapshot).where(PageSnapshot.key == victim))
        s.add(PageSnapshot(key=key, kind=kind, query=query, inputs={}, data=None,
                           read_at=at, expires_at=at, stale_at=at))
        s.flush()
    if request and (row is None or _stale(row, at)):
        waiting = company.pending(s, KIND, "key", at)
        if waiting is not None and key not in waiting:
            _request(s, key, at)


def _request(s, key, at):
    latest = s.scalar(select(Job).where(Job.idempotency_key == key)
                      .order_by(Job.created_at.desc()).limit(1))
    if latest and latest.status == "FAILED" and latest.finished_at > at - company.FAILED_WAIT:
        return
    s.add(Job(kind=KIND, title=msg("job.title.page_snapshot"), target={"key": key},
              idempotency_key=key, trigger="automatic", priority=40))
    return True


def _quoted(s, symbols):
    """The newest quote among an overview's own codes (``quote_symbols``), read by primary key:
    at most ``max_quote_symbols`` lookups however many codes the quote cache holds."""
    if not symbols:
        return None
    return s.scalar(select(func.max(MarketQuote.fetched_at))
                    .where(MarketQuote.symbol.in_(symbols)))


def _signature(s, values, row):
    """The inputs a current snapshot holds: the board's leave out caches and sizes (its
    request overlays quotes); an overview's add the newest quote among its own codes, so
    quotes of codes it does not show leave it current."""
    if row.kind == "board":
        return {key: value for key, value in values.items() if key not in ("caches", "sizes")}
    symbols = row.inputs.get("quote_symbols") or []
    return {**values, **jsonable_encoder({"quote_symbols": symbols, "quotes": _quoted(s, symbols)})}


def inputs(s, at, kind="overview"):
    """Bounded metadata and the indexed publication watermark; never count fact tables.

    The five-minute refresh also catches local metadata edits without a publication
    watermark (including optional mark providers). An overview's prices and rankings also
    refresh on new quotes of its own codes (``_signature``).
    """
    values = {
        "day": str(at.astimezone(ET).date()), "settings": company._settings(),
        "filings": s.scalar(select(func.max(FeedRevision.seq))),
        "prices": s.execute(select(LongPriceSeries.id, LongPriceSeries.generation,
                                    LongPriceSeries.fetched_at)).all(),
        "indices": s.execute(select(IndexConstituentState.index_name,
                                     IndexConstituentState.updated_at)).all(),
        "watchlist": s.execute(select(WatchlistItem.ticker, WatchlistItem.added_at,
                                      WatchlistItem.seen_at, WatchlistItem.position)).all(),
    }
    if kind != "board":
        values.update(
            caches=s.execute(select(PriceCache.id, PriceCache.expires_at)
                             .where(PriceCache.expires_at > at)).all(),
            sizes=s.scalar(select(func.max(StockSize.computed_at))))
    return jsonable_encoder({key: sorted(map(tuple, value)) if isinstance(value, list) else value
                             for key, value in values.items()})


def schedule(s):
    global _last_check
    if time.monotonic() - _last_check < company.CHECK_SECONDS:
        return
    _last_check = time.monotonic()
    at = now()
    current = inputs(s, at)
    # Keep control/cache row locks out of the coordinator's metadata reads and the
    # remaining scheduling steps. Registration and publication never share a long lock.
    with session() as pending, pending.begin():
        _schedule(pending, at, current)


def _schedule(s, at, current):
    if not _guard(s):
        return
    # Defaults are read ahead even before a browser first opens them.
    # Registration must not let continuously stale defaults jump older filter reads.
    for kind in KINDS:
        register(s, kind, {}, at, request=False)
    rows = s.scalars(select(PageSnapshot).options(defer(PageSnapshot.data))
                     .where(PageSnapshot.kind.in_(KINDS)).order_by(PageSnapshot.read_at)).all()
    waiting = company.pending(s, KIND, "key", at)
    for row in rows:
        if _stale(row, at) or row.inputs != _signature(s, current, row):
            row.stale_at = row.stale_at or at
            if waiting is not None and row.key not in waiting and _request(s, row.key, at):
                waiting = None


def _compute(s, kind, query, at, checkpoint=None):
    if kind == "board":
        from iirp.watchlist import board_facts

        return board_facts(s, at, checkpoint)
    from iirp.api.overview import InsiderOverview
    from iirp.insider.overview import overview
    from iirp.market.classification import Memberships

    result = overview(s, **{key: Decimal(value) if key in MONEY else value
                            for key, value in query.items()}, at=at, chunk_days=1,
                      checkpoint=checkpoint)
    members = Memberships(s)
    for name in ("cluster_buys", "cluster_sales", "large_buys", "large_sales",
                 "executive_buys", "holding_increases", "companies"):
        members.mark(result[name]["items"])
    return InsiderOverview.model_validate(result).model_dump(mode="json")


def run(job, stopping):
    return company.run_snapshot(job, stopping, _run)


def _run(job, stopping):
    from iirp.insider.overview import PRICE_READS
    from iirp.jobs.queue import fenced

    if stopping() or not fenced(job):
        return None
    key, at, started = job.target["key"], now(), time.monotonic()
    with session() as s:
        row = s.get(PageSnapshot, key)
        busy, waits = company.busy_for(s, job)
        if row is None:
            return fenced(job, status="SUCCEEDED", result={"skipped": "evicted"})
        kind, query = row.kind, row.query
    if busy:
        return company.give_way(job, busy, waits)

    def checkpoint():
        if stopping() or not fenced(job):
            raise InterruptedError

    reads, quoted = {"symbols": set(), "checks": []}, None
    token = PRICE_READS.set(reads)
    try:
        with session() as s:
            before = inputs(s, at, kind)
            checkpoint()
            data = jsonable_encoder(_compute(s, kind, query, at, checkpoint),
                                    custom_encoder={Decimal: str})
            checkpoint()
            _, cache_expiry = company._caches(s, reads["symbols"], at)
            if kind != "board":
                quoted = _quoted(s, data["quote_symbols"])
                before.update(jsonable_encoder({"quote_symbols": data["quote_symbols"],
                                                "quotes": quoted}))
        with session() as s:
            after = inputs(s, now(), kind)
        # A quote of its own codes fetched since the read began may be missing from it.
        moved = any(before[key] != value for key, value in after.items()) \
            or (quoted is not None and quoted > at)
    except InterruptedError:
        return None
    finally:
        PRICE_READS.reset(token)
    if stopping():
        return None

    def write(s, _current):
        # Eviction may have removed this parameter set while it was being read.
        s.execute(PageSnapshot.__table__.update().where(PageSnapshot.key == key).values(
            inputs=before, data=data, read_at=at,
            expires_at=min(at + timedelta(hours=company.HOURS),
                           cache_expiry or at + timedelta(hours=company.HOURS)),
            stale_at=now() if moved else None))

    return fenced(job, business_write=write, status="SUCCEEDED",
                  result={"kind": kind, "seconds": round(time.monotonic() - started, 3),
                          **waits.result()})
