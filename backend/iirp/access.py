"""Read-only guest mode: a web process for people who may look but not change anything.

With ``IIRP_GUEST`` set, the application answers a route only when the route is marked for
guests; every other route returns 403 before its handler runs. The marks:

- ``guest_read``: a GET that guests may call;
- ``guest_post_read(reason)``: a POST that only reads (a query with a typed body), with the
  reason it changes nothing;
- ``owner_only``: a GET guests never see (personal settings, operations);
- ``guest_sandbox``: a write that saves into the guest's own sandbox (``iirp.guest``);
- ``guest_request(kind)``: a write a guest makes as a request for work, of ``kind``: in a guest
  process the handler saves the route's arguments for the worker and answers 202 with the
  request's id in ``X-IIRP-Guest-Request`` (``iirp.guest.requests``); the owner's call runs the
  route as before.

The last two need a guest with an identity: an anonymous guest gets 403
``guest.identity_required``, and while the owner has paused guests' saving (``iirp.guest.owner``)
403 ``guest.paused``. Their transactions may write. Every other guest transaction is
read-only, except a reading session's (``iirp.insider.feed.reading_sessions``), which may write
only ``feed_session`` among the public tables; so a route that writes elsewhere without its mark
is refused by the database as well (25006 or 42501). Sandbox rows also need the principal: in
an anonymous guest's transaction the sandboxes' row-level security matches nothing.

Write methods need no mark: without one of the write marks they are refused. A GET without
either GET mark is refused too, and ``tests/api/test_guest.py`` asks for one: a new page or
endpoint is hidden from guests until someone decides it is fit for them. Optional features
mark their own routes with the same decorators; once one of a feature's routes carries a
mark, the test asks the same of all its GET routes. Without ``IIRP_GUEST`` nothing changes.
"""
import functools

from fastapi import HTTPException, Request

from iirp.config import settings
from iirp.db import PRINCIPAL, WRITABLE
from iirp.guest import ASKED, FOUND, PLANNING, REQUEST, identify
from iirp.messages import msg

GUEST_READ, GUEST_POST_READ, OWNER_ONLY = "read", "post_read", "owner"
GUEST_SANDBOX, GUEST_REQUEST = "sandbox", "request"
MARK, REASON, KIND = "iirp_guest", "iirp_guest_reason", "iirp_guest_kind"
READ_METHODS = frozenset({"GET", "HEAD"})
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def guest_read(endpoint):
    setattr(endpoint, MARK, GUEST_READ)
    return endpoint


def guest_post_read(reason: str):
    if not reason.strip():
        raise ValueError("a read-only POST names why it changes nothing")

    def mark(endpoint):
        setattr(endpoint, MARK, GUEST_POST_READ)
        setattr(endpoint, REASON, reason)
        return endpoint
    return mark


def owner_only(endpoint):
    setattr(endpoint, MARK, OWNER_ONLY)
    return endpoint


def guest_sandbox(endpoint):
    setattr(endpoint, MARK, GUEST_SANDBOX)
    return endpoint


def guest_request(kind: str, exclude_unset: bool = False):
    """``exclude_unset``: the saved body leaves out the fields the guest did not give, for a
    route whose omitted fields mean "keep as it is"."""
    if not kind.strip():
        raise ValueError("a guest request names its kind")

    def mark(endpoint):
        # FastAPI reads the parameters through ``__wrapped__``: the arguments come validated.
        @functools.wraps(endpoint)
        def handler(*args, **kwargs):
            if not guest():
                return endpoint(*args, **kwargs)
            from fastapi.encoders import jsonable_encoder

            from iirp.guest.requests import submit
            return submit(kind, jsonable_encoder(kwargs, exclude_unset=exclude_unset))
        setattr(handler, MARK, GUEST_REQUEST)
        setattr(handler, KIND, kind)
        return handler
    return mark


def mark_of(endpoint) -> str | None:
    return getattr(endpoint, MARK, None)


def guest() -> bool:
    return settings().guest


def for_guest() -> bool:
    """Whether the current work answers a guest: a guest process, the worker carrying out a
    guest's request (``iirp.guest.requests``), whose answer the guest reads, or the worker
    planning a guest's batch. Each sees the shared data as if the owner kept no watchlist
    (``iirp.market.long_prices.owner_only``)."""
    return guest() or REQUEST.get() is not None or PLANNING.get()


def guest_allowed(endpoint, method: str) -> bool:
    mark = mark_of(endpoint)
    if mark == GUEST_READ:
        return method in READ_METHODS
    if mark in (GUEST_SANDBOX, GUEST_REQUEST):
        return method in WRITE_METHODS
    return mark == GUEST_POST_READ and method == "POST"


async def guest_gate(request: Request):
    """Refuse what guests may not call, before the handler and its body validation run.

    It runs in the request's own context, which the handler inherits: the guest's principal
    and whether the route saves reach every transaction of the request (``iirp.db``).
    """
    if not guest():
        return
    endpoint = request.scope["route"].endpoint
    if not guest_allowed(endpoint, request.method):
        reading = request.method in READ_METHODS
        raise HTTPException(403, msg("guest.owner_only" if reading else "guest.read_only"))
    principal = identify(request.scope["headers"])
    saves = mark_of(endpoint) in (GUEST_SANDBOX, GUEST_REQUEST)
    if saves and principal is None:
        raise HTTPException(403, msg("guest.identity_required"))
    if saves:
        from starlette.concurrency import run_in_threadpool

        from iirp.guest.owner import saving_paused

        if await run_in_threadpool(saving_paused):
            raise HTTPException(403, msg("guest.paused"))
    PRINCIPAL.set(principal)
    WRITABLE.set(saves)
    FOUND.set({} if saves else None)


async def guest_after(request: Request):
    """After a guest's read: ask for the stock quotes it found due, as the guest's request
    (``iirp.guest.requests.ask_quotes``), once the read's connection is back in the pool."""
    if not guest() or PRINCIPAL.get() is None or WRITABLE.get():
        yield
        return
    asked = set()
    ASKED.set(asked)
    yield
    if asked:
        from starlette.concurrency import run_in_threadpool

        from iirp.guest.requests import ask_later

        await run_in_threadpool(ask_later, asked)


def documentation_urls() -> dict:
    """FastAPI's own pages (OpenAPI, Swagger, ReDoc) take no route marks; guests get none."""
    return {"openapi_url": None} if guest() else {}
