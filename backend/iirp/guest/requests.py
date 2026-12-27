"""Guests' requests for work: routes marked ``guest_request(kind)`` (``iirp.access``).

A guest cannot write the shared tables, so in a guest process such a route saves the guest's
call, its validated arguments, as a ``guest_request`` in their sandbox (``submit``) and answers
202 with the request's id in ``X-IIRP-Guest-Request``. ``GET /api/v1/guest/requests/{id}`` reads
it; once done, its ``reply`` is what the owner's route answers.

The worker takes queued requests each round (``tick``), oldest first, with the owner's role:

- a request waits while the guest's batches still open number ``MAX_OPEN_REQUESTS``, while all
  guests' work holds ``MAX_GUEST_JOBS`` active jobs, or, for an SEC kind, while any guest's SEC
  work is open; one queued for ten minutes fails (``iirp.guest.cleanup``);
- a counted kind counts against the guest's limits for the US Eastern day (``guest_usage``) and
  is refused past them;
- it then calls the business function the owner's route calls (``KINDS``). What that creates is
  the guest's: a batch is ``trigger='guest'`` (its request id the sandbox's own, so the owner's
  and the guest's never meet), a new job waits at ``GUEST_TIER`` as automatic work, a
  subscription is ``guest``. Each batch and job is recorded in ``guest_ref``: the guest reads
  it (row-level security on ``batch``), and the cleanup cancels and removes it with the sandbox.

Nothing is loosened: the work goes through the same lanes, budgets and limits, ranked after the
owner's manual work and the daily updates.
"""
import hashlib
import json
import logging
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException
from pydantic_core import to_jsonable_python
from sqlalchemy import event, func, inspect, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from iirp.analysis.calendar import ET
from iirp.db import WRITABLE, session
from iirp.guest import (
    ASKED,
    DAILY_LIMITS,
    DAILY_REQUESTS,
    GUEST_TIER,
    MAX_GUEST_JOBS,
    MAX_OPEN_REQUESTS,
    REQUEST,
    open_sandbox,
    sandbox,
)
from iirp.messages import NotFoundError, UserError, decode, msg
from iirp.models import (
    ACTIVE,
    Batch,
    GuestRef,
    GuestRequest,
    GuestSandbox,
    GuestUsage,
    Job,
    Subscription,
    now,
    uid,
)
from iirp.models.jobs import SETTLED_STATES

HEADER = "X-IIRP-Guest-Request"
OPEN = ("queued", "running")
OPEN_ROWS = "status IN ('queued', 'running')"
# Requests one round starts (one per guest), among the oldest LOOK queued (all of them: each
# guest has at most MAX_OPEN_REQUESTS), and about how many seconds it may take of the round.
BATCH, LOOK, BUDGET = 5, 60, 1.0
MAX_PAYLOAD = 65536
# Not started this close to the sandbox's end: what it made would outlive the sandbox.
MARGIN = timedelta(minutes=1)
# A kind not counted asks for a code (or the same thing) at most once in this time.
MERGE = timedelta(minutes=1)
# The daily limit every counted request also counts against.
ALL = "requests"

_SETTLED = ", ".join(f"'{state}'" for state in SETTLED_STATES)
_ACTIVE = ", ".join(f"'{state}'" for state in ACTIVE)
# All from guest_ref, which is small, then by key.
OWN_OPEN = text(
    "SELECT count(*) FROM guest_ref r JOIN batch b ON b.id = r.ref_id WHERE r.kind = 'batch'"
    f" AND r.sandbox_id = :sandbox AND b.status NOT IN ({_SETTLED})")
# Guests' batches by ``ix_batch_guest``, whether or not a sandbox still refers to them; active
# jobs any of their active links holds.
GUEST_JOBS = text(
    "SELECT count(*) FROM (SELECT r.ref_id AS id FROM guest_ref r WHERE r.kind = 'job' UNION"
    " SELECT l.job_id FROM batch b JOIN request_scope c ON c.batch_id = b.id"
    " JOIN batch_job l ON l.scope_id = c.id AND l.active"
    # Settled ones too: a PARTIAL batch is planned again, and its links count while active.
    " WHERE b.trigger = 'guest') AS w"
    f" JOIN job j ON j.id = w.id WHERE j.status IN ({_ACTIVE})")
# Guests' batches not planned yet: their jobs are still to come.
GUEST_UNPLANNED = text(
    "SELECT count(*) FROM batch b WHERE b.trigger = 'guest' AND b.last_planned_at IS NULL"
    f" AND b.status NOT IN ({_SETTLED})")
GUEST_SEC = text(
    "SELECT EXISTS (SELECT 1 FROM guest_ref r JOIN batch b ON b.id = r.ref_id"
    f" WHERE r.kind = 'batch' AND left(b.kind, 4) = 'sec_' AND b.status NOT IN ({_SETTLED}))"
    " OR EXISTS (SELECT 1 FROM guest_ref r JOIN job j ON j.id = r.ref_id"
    f" WHERE r.kind = 'job' AND left(j.kind, 4) = 'sec_' AND j.status IN ({_ACTIVE}))")


@dataclass(frozen=True)
class Kind:
    """How the worker carries out a kind: ``run(payload)`` calls the owner's route's business
    function and returns its answer. ``limit``: its group in ``DAILY_LIMITS``; None for cheap,
    coalesced work that is not counted. ``sec``: one at a time for all guests. ``cost``: how
    much of its group a request uses, such as the codes it asks prices for (one by default)."""
    run: Callable[[dict], Any]
    limit: str | None = None
    sec: bool = False
    cost: Callable[[dict], int] = lambda _payload: 1


KINDS: dict[str, Kind] = {}


def kind(name, limit=None, sec=False, cost=None):
    def register(run):
        KINDS[name] = Kind(run, limit, sec, *([cost] if cost else []))
        return run
    return register


def view(row) -> dict:
    return {"id": row.id, "kind": row.kind, "status": row.status, "message": decode(row.message),
            "reply": row.reply, "created_at": row.created_at, "finished_at": row.finished_at}


def submit(kind, payload):
    """Save the current guest's request of ``kind``, unless the same one is still open (or, of
    a kind not counted, was asked within MERGE); the route's answer, 202. At most
    MAX_OPEN_REQUESTS of a guest's requests, of any kind, wait or run at a time (409
    ``guest.busy``)."""
    from fastapi.responses import JSONResponse

    if len(json.dumps(payload).encode()) > MAX_PAYLOAD:
        raise HTTPException(422, msg("guest.request_too_large", limit=MAX_PAYLOAD))
    with session() as s, s.begin():
        answer = view(_save(s, open_sandbox(s), kind, payload))
    return JSONResponse(to_jsonable_python(answer), status_code=202, headers={HEADER: answer["id"]})


def _save(s, sandbox, kind, payload):
    """The sandbox's open request of ``kind`` with this payload, or a new one."""
    if KINDS[kind].limit is None:
        payload, earlier = _merged(s, select(GuestRequest).where(
            GuestRequest.sandbox_id == sandbox.id, GuestRequest.kind == kind), payload)
        if earlier is not None:
            return earlier
    key = hashlib.sha256(
        f"{kind}:{json.dumps(payload, sort_keys=True, separators=(',', ':'))}".encode()
    ).hexdigest()
    mine = select(GuestRequest).where(GuestRequest.sandbox_id == sandbox.id,
                                      GuestRequest.status.in_(OPEN))
    same = mine.where(GuestRequest.kind == kind, GuestRequest.request_key == key)
    if (found := s.scalar(same)) is not None:
        return found
    if s.scalar(select(func.count()).select_from(mine.subquery())) >= MAX_OPEN_REQUESTS:
        raise HTTPException(409, msg("guest.busy", limit=MAX_OPEN_REQUESTS))
    # The same request from another tab at the same moment is that one. The index's condition
    # is written out: as bound values, a statement the driver prepares on the server after a
    # few runs no longer matches the partial index.
    s.execute(insert(GuestRequest).values(
        id=uid(), sandbox_id=sandbox.id, kind=kind, request_key=key, payload=payload,
        status="queued", created_at=now()).on_conflict_do_nothing(
        index_elements=["sandbox_id", "kind", "request_key"], index_where=text(OPEN_ROWS)))
    return s.scalar(same)


def _merged(s, recent, payload):
    """A request of a kind not counted, less what the sandbox asked within MERGE: its codes
    asked already, or, without codes, all of it. ``(payload, None)``, or ``(None, the newest
    earlier request)`` when nothing is left."""
    rows = s.scalars(recent.where(GuestRequest.created_at > func.now() - MERGE)
                     .order_by(GuestRequest.created_at.desc())).all()
    symbols = (payload.get("body") or {}).get("symbols")
    if symbols is None:
        same = [row for row in rows if row.payload == payload]
        return (None, same[0]) if same else (payload, None)
    asked = {symbol for row in rows for symbol in row.payload["body"]["symbols"]}
    left = sorted(set(symbols) - asked)
    if not left:
        return None, rows[0]
    return {**payload, "body": {**payload["body"], "symbols": left}}, None


def state(s, request_id) -> dict | None:
    """A request as its guest reads it (row-level security shows them only their own)."""
    row = s.get(GuestRequest, request_id)
    return view(row) if row is not None else None


def made(s, kind, ref_id) -> bool:
    """Whether the current guest's requests made this (row-level security shows theirs only)."""
    return s.scalar(select(func.count()).select_from(GuestRef).where(
        GuestRef.kind == kind, GuestRef.ref_id == ref_id)) > 0


def own_batch(column):
    """The condition that a batch is one the current guest's requests made (row-level security
    shows a guest only their own references)."""
    return select(GuestRef.ref_id).where(GuestRef.kind == "batch", GuestRef.ref_id == column
                                         ).exists()


def own_refs(s, kind):
    """The ids of what the current guest's requests made of ``kind`` ("batch" or "job"), as a
    subquery, by their sandbox: the one of the request the worker carries out, or the guest's
    in a guest process. Explicit rather than by row-level security, so the worker on the
    owner's role reads the same. None without a sandbox."""
    from iirp.guest import sandbox

    asked = REQUEST.get()
    found = asked["sandbox"] if asked is not None else getattr(sandbox(s), "id", None)
    if found is None:
        return None
    return select(GuestRef.ref_id).where(GuestRef.sandbox_id == found, GuestRef.kind == kind)


def tick():
    """Each round of the worker; a failure is logged and the next round tries again."""
    try:
        run()
    except Exception:
        logging.exception("guest requests failed")


def run(limit=BATCH, budget=BUDGET) -> int:
    """Start up to ``limit`` queued requests within about ``budget`` seconds: each guest's
    oldest one that need not wait (one that waits does not hold back the guest's others),
    guests in turn; how many started. The rest wait for the next round. While the owner has
    paused guests' saving, every queued one is refused instead."""
    from iirp.guest.owner import paused

    deadline = time.monotonic() + budget
    with session() as s:
        queued = s.execute(select(GuestRequest.id, GuestRequest.sandbox_id)
                           .where(GuestRequest.status == "queued")
                           .order_by(GuestRequest.created_at).limit(LOOK)).all()
        if queued and paused(s):
            return _refuse_all(s)
    started = set()
    for request_id, sandbox_id in queued:
        if len(started) >= limit or time.monotonic() >= deadline:
            break
        if sandbox_id not in started and _serve(request_id):
            started.add(sandbox_id)
    return len(started)


def _refuse_all(s) -> int:
    s.execute(update(GuestRequest).where(GuestRequest.status == "queued").values(
        status="refused", message=msg("guest.paused"), finished_at=func.now()))
    s.commit()
    return 0


def _serve(request_id) -> bool:
    """Carry out one request, unless it waits; whether it started."""
    with session() as s, s.begin():
        row = s.scalar(select(GuestRequest).where(
            GuestRequest.id == request_id, GuestRequest.status == "queued")
            .with_for_update(skip_locked=True))
        # A kind this worker does not know (a newer guest process) waits, then times out.
        if row is None or (spec := KINDS.get(row.kind)) is None:
            return False
        sandbox = s.get(GuestSandbox, row.sandbox_id)
        if sandbox.expires_at <= now() + MARGIN:
            refused = msg("guest.sandbox_expired")
        elif _waits(s, sandbox.id, spec):
            return False
        else:
            counting = s.begin_nested()
            refused = _count(s, sandbox.principal, spec, row.payload)
            # Neither group counts a refused request.
            (counting.commit if refused is None else counting.rollback)()
        if refused is not None:
            row.status, row.message, row.finished_at = "refused", refused, func.now()
            return False
        row.status = "running"
        kind, payload, made_at = row.kind, row.payload, row.created_at
    asked = {"sandbox": sandbox.id, "made": set(), "at": made_at}
    token = REQUEST.set(asked)
    try:
        reply, status, message = to_jsonable_python(spec.run(payload)), "done", None
    except (UserError, NotFoundError) as error:
        reply, status, message = None, "failed", str(error)
    except Exception:
        logging.exception("guest request failed kind=%s", kind)
        reply, status, message = None, "failed", msg("guest.request_failed")
    finally:
        REQUEST.reset(token)
    with session() as s, s.begin():
        refs = _refs(asked, reply)
        # Shared while the references are written: the cleanup skips a locked sandbox.
        if s.scalar(select(GuestSandbox.id).where(GuestSandbox.id == sandbox.id)
                    .with_for_update(read=True)) is not None:
            for name, ref in sorted(refs):
                s.execute(insert(GuestRef).values(sandbox_id=sandbox.id, kind=name, ref_id=ref)
                          .on_conflict_do_nothing())
            s.execute(update(GuestRequest).where(GuestRequest.id == request_id).values(
                status=status, reply=reply, message=message, finished_at=func.now()))
            return True
    # Removed meanwhile (an early purge): what the request made goes as the sandbox's would.
    logging.warning("guest request outlived its sandbox kind=%s made=%s", kind, len(refs))
    from iirp.guest.cleanup import release

    release([ref for name, ref in refs if name == "batch"])
    return True


def _refs(asked, reply):
    """What the guest may read of what the request made: the batches and jobs it created, and
    the job its answer names (the lookup of the guest's own query). Never a batch the answer
    names: it may be the owner's or another guest's."""
    refs = set(asked["made"])
    if isinstance(reply, dict) and isinstance(reply.get("job_id"), str):
        refs.add(("job", reply["job_id"]))
    return refs


def guest_jobs(s) -> int:
    """Active jobs all guests' requests hold: their own and those their open batches link."""
    return s.scalar(GUEST_JOBS)


@contextmanager
def working_for(s, sandbox_id):
    """Work the worker does for a guest between their requests, such as prices read for what
    they saved: what is created in ``s`` meanwhile is the guest's, as when it carries out a
    request, and is recorded for them. Yields whether there may be any: their sandbox is there
    and unexpired, and all guests' work leaves room (``MAX_GUEST_JOBS``)."""
    found = s.scalar(select(GuestSandbox.id).where(
        GuestSandbox.id == sandbox_id, GuestSandbox.expires_at > func.now())
        .with_for_update(read=True, key_share=True, skip_locked=True))
    if found is None or guest_jobs(s) + s.scalar(GUEST_UNPLANNED) >= MAX_GUEST_JOBS:
        yield False
        return
    asked = {"sandbox": sandbox_id, "made": set(), "at": None}
    token = REQUEST.set(asked)
    try:
        yield True
        s.flush()
    finally:
        REQUEST.reset(token)
    for name, ref in sorted(asked["made"]):
        s.execute(insert(GuestRef).values(sandbox_id=sandbox_id, kind=name, ref_id=ref)
                  .on_conflict_do_nothing())


def _waits(s, sandbox_id, spec) -> bool:
    """Whether a request waits for the guest's own open batches, all guests' active jobs (one
    more for each batch not planned yet), or, of an SEC kind, any guest's SEC work."""
    if spec.limit is not None and s.scalar(OWN_OPEN, {"sandbox": sandbox_id}) >= MAX_OPEN_REQUESTS:
        return True
    if guest_jobs(s) + s.scalar(GUEST_UNPLANNED) >= MAX_GUEST_JOBS:
        return True
    return spec.sec and bool(s.scalar(GUEST_SEC))


def _count(s, principal, spec, payload) -> str | None:
    """Count a request against the guest's limits for today, each in one statement that adds
    only while the sum stays within the limit (two workers at once cannot pass it); the refusal
    past one of them."""
    if spec.limit is None:
        return None
    day = now().astimezone(ET).date()
    for group, limit, used in ((ALL, DAILY_REQUESTS, 1),
                               (spec.limit, DAILY_LIMITS[spec.limit], spec.cost(payload))):
        added = s.scalar(insert(GuestUsage).values(
            principal=principal, day=day, kind=group, count=used)
            .on_conflict_do_update(index_elements=["principal", "day", "kind"],
                                   set_={"count": GuestUsage.count + used},
                                   where=GuestUsage.count + used <= limit)
            .returning(GuestUsage.count))
        if added is None or added > limit:
            return msg("guest.daily_limit", limit=limit)
    return None


@event.listens_for(Session, "before_flush")
def _guests_own(s, _context, _instances):
    """While the worker carries out a guest's request, what it creates is the guest's."""
    if (asked := REQUEST.get()) is None:
        return
    for row in s.new:
        if isinstance(row, Batch):
            row.id = row.id or uid()
            row.trigger = "guest"
            asked["made"].add(("batch", row.id))
        elif isinstance(row, Job):
            row.id = row.id or uid()
            row.trigger, row.priority = "automatic", max(row.priority or 0, GUEST_TIER)
            asked["made"].add(("job", row.id))
        elif isinstance(row, Subscription) and row.source in ("manual", "page"):
            row.source = "guest"
    # A job raised as for a person asking: its own stays after the owner's work, a shared one
    # keeps its rank.
    for row in s.dirty:
        if isinstance(row, Job) and (previous := inspect(row).attrs.priority.history.deleted):
            row.priority = (max(row.priority, GUEST_TIER) if ("job", row.id) in asked["made"]
                            else previous[0])


def _day(value):
    return date.fromisoformat(value) if value else None


@kind("refresh", limit="new_ticker")
def _refresh(payload):
    """``POST /api/v1/prices/refresh``: update one stock now."""
    from iirp.market.refresh import canonical, request_stock

    body = payload["body"]
    with session() as s, s.begin():
        return request_stock(s, canonical(body["symbol"]), _day(body.get("start_date")))


@kind("classification", limit="new_ticker")
def _classification(payload):
    """``POST /api/v1/securities/{symbol}/classification/refresh``."""
    from iirp.market.classification import request_refresh

    with session() as s, s.begin():
        return request_refresh(s, payload["symbol"])


@kind("history", limit="new_ticker")
def _history(payload):
    """``POST /api/v1/market/{symbol}/history``: six months of daily bars for a stock's detail
    page. A home-strip index's comes as saved: its history batch is the kind the owner's home
    quote refresh waits for."""
    from iirp.market.reads import market_detail, request_history
    from iirp.market.yahoo import MARKETS

    if payload["symbol"] in MARKETS:
        return market_detail(payload["symbol"])
    return request_history(payload["symbol"], bool(payload.get("force")))


@kind("price_window", limit="new_ticker")
def _price_window(payload):
    """``POST /api/v1/transactions/{transaction_id}/price-window``."""
    from iirp.insider.transactions import transaction_window

    return transaction_window(payload["transaction_id"], payload["body"]["request_id"])


@kind("trade_prices", limit="new_ticker",
      cost=lambda payload: len({item["ticker"] for item in payload["body"]["items"]}))
def _trade_prices(payload):
    """``POST /api/v1/insider/prices``: prices for a page's trade windows still missing them."""
    from iirp.analysis.insider_windows import request_trade_prices
    from iirp.events.service import window_defaults

    body, limits = payload["body"], window_defaults()
    if not limits["min"] <= body["n"] <= limits["max"]:
        raise UserError("events.n_invalid", min=limits["min"], max=limits["max"])
    keys = [{"ticker": item["ticker"], "date": item["date"], "issuer_id": item.get("issuer_id")}
            for item in body["items"]]
    with session() as s, s.begin():
        return request_trade_prices(s, keys, body["n"], foreground=body.get("foreground", False))


@kind("sector_prices")
def _sector_prices(payload):
    """``POST /api/v1/sectors/prices``: the sector page's ETF prices, coalesced, not counted."""
    from iirp.analysis.sectors import request_prices, sector_ids

    body = payload["body"]
    if body.get("sector") is not None and body["sector"] not in sector_ids():
        raise NotFoundError("sectors.unknown", sector=body["sector"])
    with session() as s, s.begin():
        return request_prices(s, foreground=body.get("foreground", False),
                              level=body.get("level", "sector"), sector=body.get("sector"))


@kind("quotes")
def _quotes(payload):
    """``POST /api/v1/insider/quotes`` and a page's due quotes (``ask_quotes``): one coalesced
    quote request, not counted. A quote saved before the guest asked is fetched again: the
    guest reads only quotes fetched since (``iirp.guest.quotes``), so the owner's fresher ones
    tell nothing."""
    from iirp.market.stock_quotes import request_stock_quotes

    body = payload["body"]
    with session() as s, s.begin():
        request_stock_quotes(s, body["symbols"], manual=bool(body.get("manual")), overnight=True,
                             since=(REQUEST.get() or {}).get("at"))
    return {"requested": sorted(set(body["symbols"]))}


@kind("sec_lookup", limit="sec", sec=True)
def _sec_lookup(payload):
    """``POST /api/v1/insider/lookup``: find a company or person at the SEC."""
    from iirp.insider.lookup import lookup_result, start_sec_lookup
    from iirp.jobs.providers import sec_configured

    if not sec_configured():
        raise UserError("sec.user_agent_required")
    job = start_sec_lookup(payload["body"]["query"])
    with session() as s:
        return lookup_result(s, job.id)


@kind("sec_fetch", limit="sec", sec=True)
def _sec_fetch(payload):
    """``POST /api/v1/insider/fetch``: a company's or person's ownership filings."""
    from iirp.insider.lookup import fetch_entity

    body = payload["body"]
    return fetch_entity(body["cik"], body["kind"], body.get("name"), months=body.get("months"),
                        start_date=_day(body.get("start_date")))


def ask_quotes(s, symbols) -> list:
    """A page's due stock quotes in a guest process, set aside for the guest's ``quotes``
    request that ``ask_later`` saves once the read is over (``iirp.access.guest_after``): the
    read's transaction may not write, and a second connection while it holds one could drain
    the pool. Nothing for an anonymous guest, nor before their first save (reading does not
    start their three hours). No job ids: the worker makes them."""
    from iirp.market.yahoo import MARKETS

    stocks = {symbol for symbol in symbols if symbol not in MARKETS}
    if (pending := ASKED.get()) is not None and stocks and sandbox(s) is not None:
        pending.update(stocks)
    return []


def ask_later(symbols):
    """Save the quotes a read set aside as the guest's ``quotes`` request, in a transaction of
    its own; nothing when the sandbox is gone, the guest has requests enough waiting or the
    owner has paused guests' saving."""
    from iirp.guest.owner import paused

    token = WRITABLE.set(True)
    try:
        with session() as s, s.begin():
            if not paused(s) and (found := sandbox(s)) is not None:
                _save(s, found, "quotes", {"body": {"symbols": sorted(symbols), "manual": False}})
    except (HTTPException, SQLAlchemyError) as refused:
        logging.info("guest quotes not asked: %s", type(refused).__name__)
    finally:
        WRITABLE.reset(token)


def _own_analysis(analysis_id, missing):
    """Refuse (404 ``missing``) an analysis the current guest's requests did not make: the owner's
    route acts on any, and the worker reads as the owner."""
    from iirp.models import AnalysisRequest

    sandbox_id = REQUEST.get()["sandbox"]
    with session() as s:
        if s.scalar(select(func.count()).select_from(AnalysisRequest).join(
                GuestRef, (GuestRef.ref_id == AnalysisRequest.batch_id) & (GuestRef.kind == "batch"))
                .where(AnalysisRequest.id == analysis_id, GuestRef.sandbox_id == sandbox_id)) == 0:
            raise NotFoundError(missing)


@kind("analysis", limit="analysis")
def _analysis(payload):
    """``POST /api/v1/analyses``: a new seasonal analysis."""
    from iirp.analysis.requests import create_analysis
    from iirp.api.schemas import AnalysisInput

    return create_analysis(AnalysisInput.model_validate(payload["body"]).model_dump(mode="json"))


@kind("analysis_refresh", limit="analysis")
def _analysis_refresh(payload):
    """``POST /api/v1/analyses/{analysis_id}/refresh``: the guest's own analysis fetched again."""
    from iirp.analysis.requests import refresh_analysis

    _own_analysis(payload["analysis_id"], "analysis.not_found")
    return refresh_analysis(payload["analysis_id"], force=bool(payload.get("force")))


@kind("event_analysis", limit="analysis")
def _event_analysis(payload):
    """``POST /api/v1/events/sets/{set_id}/analyses``: an analysis of one of the guest's event
    lists (``iirp.events.service`` reads the guest's own while the worker serves them)."""
    from iirp.events.service import create_analysis

    return create_analysis(payload["set_id"], payload["body"])


@kind("event_refresh", limit="analysis")
def _event_refresh(payload):
    """``POST /api/v1/events/analyses/{analysis_id}/refresh``."""
    from iirp.events.service import refresh_analysis

    _own_analysis(payload["analysis_id"], "events.not_found")
    return refresh_analysis(payload["analysis_id"], bool(payload.get("force")))


@kind("event_variant", limit="analysis")
def _event_variant(payload):
    """``POST /api/v1/events/analyses/{analysis_id}/variant``: another n or benchmark; the body
    holds only what the guest gave."""
    from iirp.events.service import analysis_variant

    _own_analysis(payload["analysis_id"], "events.not_found")
    return analysis_variant(payload["analysis_id"], payload["body"])
