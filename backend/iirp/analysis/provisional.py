"""Today's session as a provisional daily bar in studies that include it.

During the session, and after the close until the session's daily bar is saved,
a study can end with today: the session's open, high and low so far and the
latest price, from the saved quote snapshot the charts' provisional candle
uses (``iirp.market.today``; a home-strip index from its own saved quote). The
bar is used only when today is a session that has opened, the snapshot is of
today and has an open, high, low and price, the saved bars end on the previous
session (no gap) in the same shares (on a split's first day they are adjusted only
in the evening), and in the session the snapshot is at most
``[today_candle] cache_seconds`` old. After the close only a snapshot of the
closing price is used, until the daily bar is saved. These are the rules of the
charts' provisional candle. A series of the study whose saved bars already hold
today's daily bar (saved on demand after the close, or early in the daily update)
reads that bar as today's value and asks no quote; the others keep their snapshots.

A due snapshot is asked for with one coalesced quote request for all stocks
and ETFs of the study (``request_stock_quotes``), and one quote of a home-strip
index used as a benchmark, at most once per ``cache_seconds`` each, in the
existing Yahoo lane; in a guest process (``iirp.access.guest``) the stocks' as a guest's
request for work and no index quote, the snapshots otherwise as saved. The bar lives in memory only: it is never written to the
long-term prices, the 24-hour cache or a saved result. A study computed with it
is kept per snapshot time for a short while in this process, never in the database.
"""

import threading
from collections import OrderedDict
from datetime import date, datetime, timedelta

from sqlalchemy import select, text

from iirp.access import guest
from iirp.analysis.calendar import ET, previous_session, session_bounds, sessions
from iirp.clock import elapsed
from iirp.market.quotes import _timestamp
from iirp.market.splits import other_shares
from iirp.market.today import config, stock_candle, strip_candle, wanted
from iirp.market.yahoo import MARKETS, digest
from iirp.models import ACTIVE, Job, Subscription

# Read by request threads at once: every access holds the lock.
_computed: OrderedDict = OrderedDict()
_computed_lock = threading.Lock()
KEEP = 256
# How often a page reads a study again while a quote it uses is on its way.
WAITING_SECONDS = 3


def opened(stamp) -> bool:
    """Whether today is a session that has opened (it may have closed)."""
    day = stamp.astimezone(ET).date()
    return bool(sessions(day, day)) and stamp >= session_bounds(day)[0]


def closing_quote(symbol, row, candle, stamp) -> bool:
    """Whether a saved snapshot holds the price of today's close (taken at or after the bell)."""
    from iirp.market.stock_quotes import completed_close
    closing = session_bounds(stamp.astimezone(ET).date())[1]
    if symbol not in MARKETS:
        return completed_close(row.data or {}, stamp, closing=closing)
    # Yahoo timestamps the final regular trade a few seconds before the bell.
    quoted = _timestamp(candle["quoted_at"]) if candle else None
    return quoted is not None and quoted >= elapsed(closing, -timedelta(minutes=1))


def _strip_wanted(symbol, row, stamp) -> bool:
    if row is None or row.fetched_at is None:
        return True
    closing = session_bounds(stamp.astimezone(ET).date())[1]
    candle = strip_candle(row.data, row.fetched_at, None, stamp)
    if stamp >= closing and closing_quote(symbol, row, candle, stamp):
        return False
    return row.fetched_at <= stamp - timedelta(seconds=config()["cache_seconds"])


def request(s, symbols, stamp) -> list[str]:
    """Ask for the due snapshots; the ids of the quote jobs (still) fetching them."""
    from iirp.market.stock_quotes import request_stock_quotes
    if not opened(stamp):
        return []
    from iirp.market.stock_quotes import shown_quotes
    # A quote a guest does not read is due for them: their read asks for it (``ask_quotes``).
    rows = shown_quotes(s, symbols)
    stocks = [symbol for symbol in symbols if symbol not in MARKETS and wanted(rows.get(symbol), stamp)]
    jobs = list(request_stock_quotes(s, stocks)) if stocks else []
    if guest():
        # A guest's stocks go through their request for work; index quotes stay as saved.
        return jobs
    for symbol in symbols:
        if symbol in MARKETS and _strip_wanted(symbol, rows.get(symbol), stamp):
            jobs.append(_strip_quote(s, symbol, stamp))
    return jobs


def fetching(s, jobs) -> set[str]:
    """The symbols the quote jobs ``jobs`` (from ``request``) are fetching."""
    if not jobs:
        return set()
    targets = s.scalars(select(Job.target).where(Job.id.in_(jobs)))
    return {symbol for target in targets
            for symbol in target.get("symbols", [target.get("symbol")]) if symbol}


def awaited(snapshots, references, on_way) -> bool:
    """Whether a benchmark or sector reference without a usable snapshot has a quote on its way."""
    return any(symbol in on_way and (snapshots.get(symbol) or (None,))[0] is None
               for symbol in references)


def poll_seconds(s, jobs, stamp) -> int:
    """How soon a page reads a view again: 3 s while a quote it uses is on its way, the time
    to the first retry when every such fetch waits to retry, else ``cache_seconds``."""
    seconds = config()["cache_seconds"]
    if not jobs:
        return seconds
    rows = s.execute(select(Job.status, Job.available_at).where(Job.id.in_(jobs))).all()
    retries = [at for status, at in rows if status == "RETRY_WAIT"]
    if not retries or len(retries) < len(rows):
        return WAITING_SECONDS
    return int(min(max((min(retries) - stamp).total_seconds(), WAITING_SECONDS), seconds))


def _strip_quote(s, symbol, stamp) -> str:
    """One home-strip quote fetch for an index benchmark, shared while it runs."""
    s.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int(digest(["strip_quote", symbol])[:15], 16)})
    running = s.scalar(select(Job.id).where(Job.kind == "market_quote", Job.status.in_(ACTIVE),
                                            Job.target["symbol"].astext == symbol).limit(1))
    if running:
        from iirp.jobs.queue import adopt

        # A guest's refresh of a strip code made it: the page waits for it as its own.
        adopt(s, s.get(Job, running), "page", -20)
        return running
    today = stamp.astimezone(ET).date()
    target = {"symbol": symbol, "start_date": str(today - timedelta(days=40)), "end_date": str(today),
              "round": "provisional:" + stamp.isoformat()[:16]}
    job = Job(kind="market_quote", title=symbol, target=target, idempotency_key=digest(["market_quote", target]),
              priority=-20, trigger="automatic")
    s.add(job)
    s.flush()
    s.add(Subscription(job_id=job.id, source="page"))
    return job.id


def snapshot(s, symbol, stamp):
    """(today's bar, None) from the saved quote, or (None, why not)."""
    from iirp.market.stock_quotes import shown_quote
    row = shown_quote(s, symbol)
    if row is None:
        return None, "no_quote"
    candle = (strip_candle(row.data, row.fetched_at, None, stamp) if symbol in MARKETS
              else stock_candle(row, None, stamp))
    today = stamp.astimezone(ET).date()
    if candle is None or candle["date"] != str(today):
        return None, "no_quote"
    if not candle["complete"]:
        return None, "incomplete"
    closing = session_bounds(today)[1]
    if stamp < closing and (row.fetched_at is None or row.fetched_at < stamp - timedelta(seconds=config()["cache_seconds"])):
        return None, "stale"
    if stamp >= closing and not closing_quote(symbol, row, candle, stamp):
        return None, "stale"  # A snapshot from the session, not of the close: one is asked for.
    return {**candle, "fetched": row.fetched_at.isoformat() if row.fetched_at else None}, None


def same_shares(close, candle: dict) -> bool:
    """Whether today's bar is in the shares of ``close``, the last saved close (not on a
    split's first day, until the evening's update adjusts the saved bars)."""
    return not other_shares(close, candle.get("previous_close"), candle["close"])


def extend(bars: list[dict], candle: dict | None) -> list[dict] | None:
    """The bars with today's bar appended, or None when they do not end on the previous session
    or are in other shares than today's quote (``same_shares``)."""
    if candle is None or not bars:
        return None
    day = date.fromisoformat(candle["date"])
    if bars[-1]["date"] != str(previous_session(day)) or not same_shares(bars[-1].get("close"), candle):
        return None
    return [*bars, {"date": candle["date"], **{key: candle[key] for key in ("open", "high", "low", "close")},
                    "adj_close": None, "volume": None, "status": "VALID", "reason": None}]


def holds(bars: list[dict], day: date) -> bool:
    """Whether saved bars already end with ``day``'s daily bar (saved on demand after the close)."""
    return bool(bars) and bars[-1]["date"] == str(day)


def through(bars: list[dict], candle: dict | None, day: date) -> list[dict] | None:
    """The bars through ``day``: as saved when they hold its daily bar, which then stands for
    today, else with today's provisional bar appended (``extend``)."""
    return bars if holds(bars, day) else extend(bars, candle)


def remembered(key, compute):
    """A study computed with one set of snapshots, kept while those snapshots are the newest."""
    with _computed_lock:
        if key in _computed:
            _computed.move_to_end(key)
            return _computed[key]
    # Computed outside the lock; two threads may compute the same study, one keeps it.
    value = compute()
    with _computed_lock:
        _computed[key] = value
        while len(_computed) > KEEP:
            _computed.popitem(last=False)
    return value


def state(stamp) -> str:
    today = stamp.astimezone(ET).date()
    return "intraday" if stamp < session_bounds(today)[1] else "closing"


def include(block: dict, stamp, used, references_pending=False) -> None:
    """Mark a today block as included with the snapshots ``used`` (None for a missing one).

    ``quoted_at`` is the oldest quote time among them; ``hold_until`` is the oldest fetch
    time plus twice ``cache_seconds``: a page keeps showing this view while a newer quote is
    on its way only until then. (The fetch time, not the quote time: the last trade of a
    thinly traded stock can be minutes old in a quote just fetched.)
    ``references_pending``: a reference's quote is on its way, so the comparisons with it are
    empty only for now (``awaited``); a page keeps its last view with them until then.
    """
    used = [snap for snap in used if snap]
    fetched = [datetime.fromisoformat(snap["fetched"]) for snap in used if snap.get("fetched")]
    hold = min(fetched) + timedelta(seconds=2 * config()["cache_seconds"]) if fetched else None
    if block.get("hold_until") and hold:
        hold = min(hold, datetime.fromisoformat(block["hold_until"]))
    times = [block.get("quoted_at"), *(snap["quoted_at"] for snap in used)]
    pending = bool(block.get("references_pending")) or references_pending
    block.update(status="included", state=state(stamp), reason=None, references_pending=pending,
                 quoted_at=min(filter(None, times), key=_timestamp, default=None),
                 hold_until=hold.isoformat() if hold else None)


def finish(s, block: dict, jobs, reasons, stamp) -> dict:
    """Close a today block after the views were computed: waiting or unavailable when nothing
    was included, and how soon to read again."""
    if block["status"] != "included" and (jobs or reasons):
        block.update(status="waiting" if jobs else "unavailable",
                     reason=None if jobs else reasons[0])
    # A reference's quote may still be on its way: read again soon, not in two minutes.
    block["refresh_seconds"] = poll_seconds(s, jobs, stamp)
    return block


def idle(stamp, cutoffs) -> dict:
    """The block of a study read without today: ``excluded`` when today could be added."""
    day = stamp.astimezone(ET).date()
    could = opened(stamp) and any(cutoff < str(day) for cutoff in cutoffs)
    return {"status": "excluded" if could else "none", "date": str(day), "state": None,
            "quoted_at": None, "hold_until": None, "reason": None, "references_pending": False,
            "refresh_seconds": config()["cache_seconds"]}
