import json
import logging
import re
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.exc import DataError, SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from iirp import __version__
from iirp.access import (
    READ_METHODS,
    documentation_urls,
    guest,
    guest_after,
    guest_gate,
    guest_read,
    owner_only,
)
from iirp.api.insider_schemas import FeedOutput
from iirp.api.schemas import (
    AccessOutput,
    GenericOutput,
    GuestRequestOutput,
    HomeOutput,
    SearchOutput,
    SystemOutput,
)
from iirp.config import ROOT, settings
from iirp.db import LABEL, READ_ONLY, session, set_process_label, statement_head
from iirp.guest import (
    DAILY_LIMITS,
    DAILY_REQUESTS,
    MAX_OPEN_REQUESTS,
    personal,
    sandbox,
    sandbox_gone,
)
from iirp.guest import current as current_guest
from iirp.jobs.job_views import job_view, list_jobs, policy_view
from iirp.jobs.providers import sec_configured, sec_user_agent_state
from iirp.jobs.queue import control, create_job, ensure_defaults, update_policy
from iirp.messages import NotFoundError, UserError, decode, msg
from iirp.models import Coverage, Job, Policy, SourceObject, now

log = logging.getLogger(__name__)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CollectionRequest(StrictModel):
    kind: Literal["fixture_check", "market_probe", "sec_probe"]
    ticker: str = Field(default="AAPL", pattern=r"^[A-Za-z0-9^][A-Za-z0-9.^=-]{0,14}$")


class ActionRequest(StrictModel):
    action: Literal["pause", "resume", "cancel", "retry"]


class PolicyRequest(StrictModel):
    sec_enabled: bool


class JobSummary(BaseModel):
    """List row: scalar fields only; checkpoint/result/target stay in the detail."""
    id: str
    kind: str
    title: str
    status: str
    trigger: str
    progress_done: int
    progress_total: int
    attempts: int
    error: str | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    requested_action: str | None
    control_version: int
    control_notice: str | None = None


class JobView(JobSummary):
    checkpoint: dict[str, Any]
    result: dict[str, Any] | None


class JobDetailView(JobView):
    target: dict[str, Any]


class CollectionResponse(BaseModel):
    job_id: str
    reused: bool
    job: JobView


class WorkerView(BaseModel):
    online: bool
    last_seen: datetime | None


class JobsResponse(BaseModel):
    items: list[JobSummary]
    worker: WorkerView
    next_cursor: str | None = None


class PolicyView(BaseModel):
    sec_enabled: bool
    version: int
    updated_at: datetime
    next_run_at: datetime | None
    scope: str


@asynccontextmanager
async def lifespan(_app):
    from iirp.extensions import validate_runtime_dependencies

    set_process_label(f"iirp:{process_role()}")
    validate_runtime_dependencies()
    # Build the local exchange calendar before serving stock quote comparisons.
    from iirp.market.stock_quotes import stock_session

    stock_session(datetime.now().astimezone())
    # Read the saved SEC contact before serving, so a burst of first requests that already hold
    # a connection finds it cached (``iirp.sec.contact.saved_contact``).
    from iirp.sec.contact import saved_contact

    try:
        saved_contact()
    except SQLAlchemyError:
        pass
    if guest():
        # A guest process writes nothing; the owner's process keeps the defaults. It serves
        # only on the guest database role: with the owner's role it stops here.
        from iirp.dbroles import refuse_writable_role
        from iirp.guest import refuse_missing_key

        refuse_writable_role()
        refuse_missing_key()
        yield
        return
    # Readiness reports DB/migration failure; web can still explain an outage.
    try:
        ensure_defaults()
        from iirp.jobs.batches import defaults

        with session() as s, s.begin():
            defaults(s)
        from iirp.insider.feed_index import ensure_cluster

        with session() as s, s.begin():
            ensure_cluster(s)
        from iirp.extensions import startup

        startup()
    except SQLAlchemyError:
        pass
    yield


async def label_route(request: Request):
    """Name the request's database sessions by route template, never by its values.

    It runs in the request's own context before the handler, which inherits it in
    the thread pool, so ``iirp:web:/api/v1/jobs/{job_id}`` covers the whole request.
    A guest process names them ``iirp:guest:<route>``.
    """
    LABEL.set(f"iirp:{process_role()}:{request.scope['route'].path_format}")


async def read_only_request(request: Request):
    """Apply the read-only header before the handler opens a database connection."""
    if request.method in READ_METHODS and request.headers.get("x-iirp-read-only") == "1":
        READ_ONLY.set(True)


def process_role() -> str:
    return "guest" if guest() else "web"


def trusted_hosts() -> list[str]:
    """This machine's names plus IIRP_ALLOWED_HOSTS; other Host headers get 400."""
    extra = (name.strip().lower() for name in settings().allowed_hosts.split(","))
    return ["127.0.0.1", "localhost", "testserver", *filter(None, extra)]


def owner_logins() -> frozenset[str]:
    """IIRP_OWNER_LOGINS: the owner's own VPN login names, compared without case or spaces."""
    names = (name.strip().casefold() for name in settings().owner_logins.split(","))
    return frozenset(filter(None, names))


class OwnerLogins:
    """The owner's page answers only the owner: this machine, or a listed VPN login.

    The page listens twice (``iirp.api.serve``): this machine's listener is published on
    127.0.0.1 only, and the VPN's HTTPS proxy points at the other, whose port ``serve`` records
    as ``app.state.proxy_port``; a page started any other way (tests, the e2e server) has no
    proxy listener, whatever port it runs on. ``tailscale serve``
    removes a client's own ``Tailscale-User-Login`` header and sets the login of whoever sent
    the request, people a device is shared with included; for a tagged device it sets none. A
    request on the proxy's listener needs a login listed in IIRP_OWNER_LOGINS: without the
    list, without a login or with another one it gets 403 on every path, pages and assets too,
    so access rules that let a guest or a tagged device reach this port still leave them
    nothing to see or change. Which listener a request arrived on is the connection's, not
    anything the client sends. On this machine's listener a request passes unless it names a
    login that is not listed. The guest process skips the check: guests are who it serves.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and not guest():
            owners = owner_logins()
            logins = [value.decode("latin-1").strip().casefold()
                      for key, value in scope["headers"] if key == b"tailscale-user-login"]
            proxy = getattr(getattr(scope.get("app"), "state", None), "proxy_port", None)
            proxied = proxy is not None and (scope.get("server") or (None, None))[1] == proxy
            another = owners and any(login not in owners for login in logins)
            if another or (proxied and not (owners and logins)):
                refused = JSONResponse({"detail": decode(msg("http.owner_login_only"))},
                                       status_code=403)
                return await refused(scope, receive, send)
        await self.app(scope, receive, send)


# Every route, including those of included routers and optional features.
app = FastAPI(title="IIRP V1", version=__version__, lifespan=lifespan,
              dependencies=[Depends(label_route), Depends(read_only_request),
                            Depends(guest_gate), Depends(guest_after)], **documentation_urls())
app.add_middleware(TrustedHostMiddleware, allowed_hosts=trusted_hosts())
# Inside the header middleware below, which streams every body it passes on: here the
# whole body is known, so bodies under 1 KiB stay plain and keep their length. Level 6
# keeps most of level 9's saving at less CPU on large polled lists. Partial ranges,
# images, archives and event streams are left as they are.
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)


_build: tuple[float, str | None] = (-1.0, None)


def frontend_build() -> str | None:
    """The entry script of the built frontend (``assets/index-<hash>.js``), as index.html loads it.

    Responses carry it so a tab opened before an update can offer a refresh. Read again only
    when the Vite manifest changes; None without a build (tests, the dev server).
    """
    global _build
    manifest = DIST / ".vite/manifest.json"
    try:
        changed = manifest.stat().st_mtime
    except OSError:
        return None
    if changed != _build[0]:
        try:
            entry = json.loads(manifest.read_text())["index.html"]["file"]
        except (OSError, ValueError, KeyError, TypeError):
            entry = None
        _build = (changed, entry if isinstance(entry, str) else None)
    return _build[1]


@app.middleware("http")
async def same_origin(request: Request, call_next):
    if request.method in ("POST", "PATCH", "PUT", "DELETE"):
        origin = request.headers.get("origin")
        if request.headers.get("x-iirp-client") not in ("web", "cli"):
            return JSONResponse({"detail": decode(msg("http.client_header_missing"))}, status_code=403)
        if origin:
            parsed = urlsplit(origin)
            if parsed.scheme not in ("http", "https") or parsed.netloc != request.headers.get(
                "host"
            ):
                return JSONResponse({"detail": decode(msg("http.same_origin_only"))}, status_code=403)
        from iirp.api.limits import request_limit

        limit, pasted = request_limit(request.url.path)

        def too_large(size):
            return JSONResponse(
                {
                    "detail": decode(msg("http.paste_too_large" if pasted else "http.request_too_large",
                                         size=size, limit=limit)),
                    "request_bytes": size,
                    "limit_bytes": limit,
                },
                status_code=413,
            )

        try:
            declared = int(request.headers.get("content-length", "0") or 0)
        except ValueError:
            return JSONResponse({"detail": decode(msg("http.content_length_invalid"))}, status_code=400)
        if declared > limit:
            return too_large(declared)
        chunks, received = [], 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > limit:
                return too_large(received)
            chunks.append(chunk)
        # Starlette's cached request replays this bounded body to the endpoint.
        # Count the real stream, including requests without Content-Length.
        request._body = b"".join(chunks)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
    )
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
        if build := frontend_build():
            response.headers["X-IIRP-Build"] = build
    elif (request.method in ("GET", "HEAD") and request.url.path.startswith("/assets/")
          and response.status_code == 200):
        # Vite gives every built asset a content hash; HTML is revalidated.
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


# Outermost, so a refused login is answered before the host check, the origin check and
# any request body is read.
app.add_middleware(OwnerLogins)


@app.exception_handler(SQLAlchemyError)
async def db_error(_request, _exc):
    state = getattr(getattr(_exc, "orig", None), "sqlstate", None)
    if state == "25006" and READ_ONLY.get():
        log.error("read-only request attempted a write: %s", LABEL.get())
        return JSONResponse({"detail": decode(msg("http.read_only_write"))}, status_code=500)
    if guest() and state in {"23503", "42501"} and await run_in_threadpool(sandbox_gone, _exc):
        log.warning("guest save found its sandbox gone (%s): %s %s", state, _request.method,
                    getattr(_request.scope.get("route"), "path_format", _request.url.path))
        return JSONResponse({"detail": decode(msg("guest.sandbox_expired"))}, status_code=409)
    if guest() and state in {"42501", "25006"}:
        # Refused by the read-only database role: a guest route that still writes.
        log.warning("guest request refused by the database (%s): %s %s", state,
                    _request.method,
                    getattr(_request.scope.get("route"), "path_format", _request.url.path))
        return JSONResponse({"detail": decode(msg("guest.read_only"))}, status_code=403)
    if state == "57014":
        return JSONResponse(
            {"detail": decode(msg("http.database_timeout")), "code": "database_timeout"},
            status_code=503, headers={"Retry-After": "3"},
        )
    if state in {"55P03", "40001", "40P01"}:
        return JSONResponse(
            {"detail": decode(msg("http.database_busy"))},
            status_code=503,
            headers={"Retry-After": "1"},
        )
    if isinstance(_exc, DataError):
        # The database runs; it cannot take a value of the request (a NUL character, a number
        # past the column's range).
        log.warning("value refused by the database (%s): %s", statement_head(_exc), LABEL.get())
        return value_invalid()
    return JSONResponse(
        {"detail": decode(msg("http.database_unavailable"))}, status_code=503
    )


def value_invalid():
    return JSONResponse({"detail": decode(msg("http.value_invalid"))}, status_code=422)


@app.exception_handler(OverflowError)
async def overflow_error(_request, exc):
    """Dates counted from a request's date past the calendar's ends (years 1 and 9999)."""
    log.warning("value out of range: %s", LABEL.get(), exc_info=exc)
    return value_invalid()


@app.exception_handler(UserError)
async def user_error(_request, exc):
    """A refusal its route does not answer itself, with its message."""
    return JSONResponse({"detail": decode(str(exc))}, status_code=422)


@app.exception_handler(NotFoundError)
async def not_found_error(_request, exc):
    return JSONResponse({"detail": decode(str(exc))}, status_code=404)


@app.exception_handler(HTTPException)
async def message_error(request, exc):
    """Errors raised with an encoded message return it as an object in ``detail``."""
    message = decode(exc.detail)
    if message is None:
        return await http_exception_handler(request, exc)
    return JSONResponse({"detail": message}, status_code=exc.status_code, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def message_validation_error(request, exc):
    """A validator's UserError replaces pydantic's English text with its message."""
    errors = []
    for error in exc.errors():
        cause = (error.get("ctx") or {}).get("error")
        if isinstance(cause, UserError):
            error = {**error, "msg": decode(str(cause)), "ctx": {}}
        errors.append(error)
    return await request_validation_exception_handler(request, RequestValidationError(errors))


@app.get("/health/live")
@guest_read
def live():
    return {"status": "alive", "version": __version__}


@app.get("/health/ready")
@guest_read
def ready():
    try:
        with session() as s:
            revisions = set(s.scalars(text("SELECT version_num FROM alembic_version")))
        from iirp.extensions import migration_heads

        if revisions != migration_heads():
            raise ValueError("migration mismatch")
        return {"status": "ready", "migration": ",".join(sorted(revisions))}
    except (SQLAlchemyError, ValueError):
        return JSONResponse(
            {"status": "not_ready", "reason": "database or migration revision not ready"}, status_code=503
        )


@app.get("/api/v1/access", response_model=AccessOutput)
@guest_read
def access():
    if current_guest() is None:
        return {"guest": guest()}
    from iirp.guest.owner import paused

    with session() as s:
        found, stopped = sandbox(s), paused(s)
    return {"guest": True, "identity": True, "paused": stopped,
            "sandbox": {"expires_at": found.expires_at} if found else None,
            "limits": {"at_once": MAX_OPEN_REQUESTS, "daily": DAILY_REQUESTS,
                       "new_tickers": DAILY_LIMITS["new_ticker"], "sec": DAILY_LIMITS["sec"]}}


@app.get("/api/v1/guest/requests/{request_id}", response_model=GuestRequestOutput)
@guest_read
def guest_request_state(request_id: str):
    """A guest's own request for work; anyone else's, and on the owner's entry any, is not found."""
    from iirp.guest.requests import state

    found = None
    if current_guest() is not None:
        with session() as s:
            found = state(s, request_id)
    if found is None:
        raise HTTPException(404, msg("guest.request_not_found"))
    return found


@app.get("/api/v1/diagnostics/policy", response_model=PolicyView)
@owner_only
def get_policy():
    with session() as s:
        return policy_view(s.get(Policy, 1))


@app.patch("/api/v1/diagnostics/policy", response_model=PolicyView)
def patch_policy(body: PolicyRequest):
    if body.sec_enabled and not sec_configured():
        raise HTTPException(409, msg("sec.user_agent_required"))
    if body.sec_enabled and settings().mode != "development":
        raise HTTPException(409, msg("diagnostics.development_only"))
    return policy_view(update_policy(body.sec_enabled))


@app.get("/api/v1/jobs", response_model=JobsResponse)
@owner_only
def get_jobs(limit: int = Query(default=20, ge=1, le=100), cursor: str = Query(default="", max_length=80)):
    try:
        return list_jobs(limit, cursor)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/v1/jobs/{job_id}", response_model=JobDetailView)
@owner_only
def get_job(job_id: str):
    with session() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise HTTPException(404, msg("job.not_found"))
        return {**job_view(job), "target": job.target}


@app.post("/api/v1/diagnostics/collections", status_code=202, response_model=CollectionResponse)
def collection(body: CollectionRequest):
    if body.kind == "sec_probe" and not sec_configured():
        raise HTTPException(409, msg("sec.contact_missing"))
    if settings().mode != "development":
        raise HTTPException(409, msg("diagnostics.sample_development_only"))
    target = {"ticker": body.ticker.upper()} if body.kind == "market_probe" else {}
    try:
        job, reused = create_job(body.kind, target)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"job_id": job.id, "reused": reused, "job": job_view(job)}


@app.post("/api/v1/jobs/{job_id}/actions", response_model=JobView)
def action(job_id: str, body: ActionRequest):
    try:
        return job_view(control(job_id, body.action))
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/api/v1/home", response_model=HomeOutput)
@guest_read
def home():
    from iirp.api.reads import home

    return home()


@app.get("/api/v1/feed", response_model=FeedOutput)
@guest_read
def feed(session_id: str = "", cursor: str = "", type: str = "all", order: str = "transaction",
         index: str = Query(default="all", pattern="^(all|sp500|nasdaq100)$"), watchlist: bool = False):
    """``watchlist`` keeps the watched companies (the codes as the session opens)."""
    from iirp.api.reads import feed

    # A guest's watchlist is their own; an anonymous guest has none.
    if watchlist:
        personal()
    try:
        return feed(session_id, cursor, type, order, index, watchlist)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/api/v1/providers", response_model=GenericOutput)
@owner_only
def providers():
    from iirp.api.reads import providers

    return providers()


@app.get("/api/v1/diagnostics/coverage")
@owner_only
def coverage():
    with session() as s:
        rows = s.scalars(select(Coverage).order_by(Coverage.updated_at.desc()).limit(100)).all()
        return {
            "items": [
                {
                    k: getattr(row, k)
                    for k in (
                        "provider",
                        "target",
                        "status",
                        "message",
                        "updated_at",
                        "source_hash",
                    )
                }
                for row in rows
            ],
            "notice": msg("diagnostics.coverage_notice"),
        }


@app.get("/api/v1/system", response_model=SystemOutput)
@owner_only
def system():
    from iirp.jobs.profiles import profiles
    from iirp.sec import xbrl_fetch
    from iirp.storage.status import system_database_state

    worker, migration, job_retention = system_database_state()
    with session() as s:
        sec_facts = xbrl_fetch.summary(s, now())
    return {
        "version": __version__,
        "mode": settings().mode,
        "worker": worker,
        "migration": migration,
        "automatic_collection_scope": msg("system.collection_scope",
                                          months=profiles()["normal_usage"]["insider_history_months"]),
        "sec_user_agent": sec_user_agent_state(),
        "storage": __import__("iirp.storage.maintenance", fromlist=["storage_state"]).storage_state(),
        "job_retention": job_retention,
        "sec_facts": sec_facts,
    }


@app.post("/api/v1/system/storage/exact", response_model=GenericOutput, status_code=202)
def storage_exact():
    """Start the exact directory walk (about 1.3 million files); requests coalesce."""
    from iirp.storage.inventory import request_exact

    return {"data": request_exact()}


@app.get("/api/v1/search", response_model=SearchOutput)
@guest_read
def search(q: str = ""):
    from iirp.api.reads import search

    return search(q)


@app.get("/api/v1/sources/{digest}")
@guest_read
def source(digest: str):
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise HTTPException(404, msg("source.not_found"))
    with session() as s:
        row = s.get(SourceObject, digest)
        if not row:
            raise HTTPException(404, msg("source.not_found"))
        path = settings().runtime_dir / row.relative_path
        if not path.is_file():
            raise HTTPException(503, msg("source.file_missing"))
        return FileResponse(path, media_type="application/octet-stream", filename=digest)






from iirp.api.research import router as research_router  # noqa: E402

app.include_router(research_router)

from iirp.api.events import router as event_router  # noqa: E402

app.include_router(event_router)

from iirp.api.insider import router as insider_router  # noqa: E402

app.include_router(insider_router)

from iirp.api.overview import router as overview_router  # noqa: E402

app.include_router(overview_router)

from iirp.api.sectors import router as sectors_router  # noqa: E402

app.include_router(sectors_router)

from iirp.api.calendar_events import router as calendar_events_router  # noqa: E402

app.include_router(calendar_events_router)

from iirp.api.classification import router as classification_router  # noqa: E402

app.include_router(classification_router)

from iirp.api.health import router as health_router  # noqa: E402

app.include_router(health_router)

from iirp.api.long_prices import router as long_prices_router  # noqa: E402

app.include_router(long_prices_router)

from iirp.api.idle import router as idle_router  # noqa: E402

app.include_router(idle_router)

from iirp.api.guests import router as guests_router  # noqa: E402

app.include_router(guests_router)

from iirp.api.supplements import router as supplements_router  # noqa: E402

app.include_router(supplements_router)

from iirp.api.refresh import router as refresh_router  # noqa: E402

app.include_router(refresh_router)

from iirp.api.watchlist import router as watchlist_router  # noqa: E402

app.include_router(watchlist_router)

from iirp.extensions import routers as extension_routers  # noqa: E402

# Optional features keep their routes out of docs/openapi.json, so the public
# contract is the same with or without them.
for extension_router in extension_routers(app.routes):
    app.include_router(extension_router, include_in_schema=False)

DIST = ROOT / "frontend/dist"
if (DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
@guest_read
def spa(path: str):
    if path.startswith(("api/", "health/", "assets/")):
        raise HTTPException(404, msg("http.not_found"))
    if not (DIST / "index.html").is_file():
        return JSONResponse({"detail": decode(msg("http.frontend_not_built"))}, status_code=503)
    return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache"})
