"""Disposable provider/compute process. Only coordination budgets may write here."""

import json
import os
import sys
import threading
import time
import traceback
from contextlib import nullcontext
from datetime import date, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import NamedTuple

import httpx
from sqlalchemy.dialects.postgresql import insert

from iirp.db import session
from iirp.market.plain import plain
from iirp.messages import UserError, msg
from iirp.models import SourceBudget, now

PACKAGE = Path(__file__).resolve().parents[1]


class ProviderFailure(Exception):
    def __init__(self, message, retry_seconds=900, status_code=None, source_wait=False):
        super().__init__(message)
        self.retry_seconds = retry_seconds
        self.status_code = status_code
        self.source_wait = source_wait


# Callers claim a slot up to LEAD seconds ahead and never closer than FLOOR, so
# commit latency does not delay the request; one that still misses its slot by
# more than GRACE takes a fresh one.
SEC_SLOT_LEAD = 0.25
SEC_SLOT_FLOOR = 0.1
SEC_SLOT_GRACE = 0.025
SEC_STALE_SLOTS = 20
# Connection reuse is confined to one bounded serving child. Every request still
# checks contact configuration and reserves its own shared SEC budget slot.
_SERVING = False
_SEC_CLIENT = None


def sec_request_interval():
    """Seconds between SEC request slots across every worker, lane and process.

    A request starts within SEC_SLOT_GRACE of its slot, so slots are spaced by
    (1 + 2 * grace) / rate: no one-second window can then hold more than
    ``sec_requests_per_second`` request starts, even when one start is late.
    """
    from iirp.jobs.profiles import profiles

    rate = float(profiles()["normal_usage"]["sec_requests_per_second"])
    if not 0 < rate <= 10:
        raise ValueError("sec_requests_per_second must be in (0, 10]; SEC allows at most 10 per second")
    return (1 + 2 * SEC_SLOT_GRACE) / rate


def reserve_sec():
    """Claim the next shared SEC slot (a near-future instant) and return it."""
    interval = timedelta(seconds=sec_request_interval())
    floor = timedelta(seconds=SEC_SLOT_FLOOR)
    while True:
        with session() as s, s.begin():
            s.execute(
                insert(SourceBudget)
                .values(provider="sec", next_allowed_at=now(), failures=0)
                .on_conflict_do_nothing()
            )
            budget = s.get(SourceBudget, "sec", with_for_update=True)
            current = now()
            wait = (budget.next_allowed_at - current).total_seconds()
            if wait <= SEC_SLOT_LEAD:
                slot = max(budget.next_allowed_at, current + floor)
                budget.next_allowed_at = slot + interval
                return slot
            if wait > 2:
                raise ProviderFailure(msg("source.sec.cooldown"), wait, source_wait=True)
        time.sleep(max(0.01, wait - SEC_SLOT_LEAD))


def sec_client():
    from iirp.source_requests import client

    return client("sec", timeout=httpx.Timeout(15, connect=5), follow_redirects=False)


def wait_for_sec_slot():
    """Return once a request may start now: at its own slot, never late."""
    for _ in range(SEC_STALE_SLOTS):
        slot = reserve_sec()
        delay = (slot - now()).total_seconds()
        if delay > 0:
            time.sleep(delay)
        # A late start could bunch with the next caller's slot; take a fresh one.
        if (now() - slot).total_seconds() <= SEC_SLOT_GRACE:
            return
    raise ProviderFailure(msg("source.sec.slots_stale"), 60, source_wait=True)


class Received(NamedTuple):
    status_code: int
    headers: httpx.Headers
    content: bytes


def fetch_sec(url):
    return _send_sec(url).content


def fetch_sec_changed(url, etag=None, last_modified=None):
    """(body, ETag, Last-Modified) of a document asked for only if it changed since a read that
    gave these validators; the body is None when it did not (304)."""
    headers = {"If-None-Match": etag, "If-Modified-Since": last_modified}
    found = _send_sec(url, {name: value for name, value in headers.items() if value})
    if found.status_code == 304:
        return None, etag, last_modified
    return found.content, found.headers.get("ETag"), found.headers.get("Last-Modified")


def _send_sec(url, conditions=None):
    global _SEC_CLIENT
    from iirp.sec.parse import validate_sec_url

    url = validate_sec_url(url)
    from iirp.sec import contact

    if not contact.configured():
        raise ProviderFailure(msg("source.sec.not_configured"), 900)
    if _SERVING and _SEC_CLIENT is None:
        _SEC_CLIENT = sec_client()
    transport = nullcontext(_SEC_CLIENT) if _SERVING else sec_client()
    with transport as client:
        # Build everything first so the request starts right at its reserved slot.
        request = client.build_request(
            "GET",
            url,
            headers={"User-Agent": contact.user_agent(), "Accept-Encoding": "gzip, deflate",
                     **(conditions or {})},
        )
        wait_for_sec_slot()
        response = client.send(request, stream=True)
        try:
            if response.status_code in (403, 429):
                value = response.headers.get("Retry-After", "")
                try:
                    retry = (
                        float(value)
                        if value.isdigit()
                        else max(0, (parsedate_to_datetime(value) - now()).total_seconds())
                    )
                except (TypeError, ValueError):
                    retry = 900
                retry = max(60, retry)
                with session() as s, s.begin():
                    budget = s.get(SourceBudget, "sec", with_for_update=True)
                    budget.next_allowed_at = max(
                        budget.next_allowed_at, now() + timedelta(seconds=retry)
                    )
                    budget.failures += 1
                raise ProviderFailure(
                    msg("source.sec.http_cooldown", status=response.status_code), retry, response.status_code,
                    source_wait=True
                )
            if conditions and response.status_code == 304:
                return Received(304, response.headers, b"")
            response.raise_for_status()
            chunks = []
            size = 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > 64 * 1024**2:
                    raise ProviderFailure(msg("source.sec.file_too_large"), 900)
                chunks.append(chunk)
        finally:
            response.close()
    return Received(response.status_code, response.headers, b"".join(chunks))


def provider_target(target):
    """The target as the source is asked: a series downloaded from the code its company
    trades under now (``source_symbol``, ``iirp.market.long_prices.renamed``) asks for that
    code; the job keeps its own ``symbol``."""
    source = target.get("source_symbol")
    return {**target, "symbol": source} if source else target


# SEC's kinds read neither a provider library nor an optional feature: answered before the
# feature modules (and pandas with them) are imported, their disposable child stays small.
SEC_KINDS = ("sec_discover", "sec_document", "sec_identity")


def operation(kind, target):
    if kind in SEC_KINDS:
        from iirp.sec.fetch import run_sec_operation

        return run_sec_operation(kind, target, fetch=fetch_sec)
    from iirp.extensions import job_specs
    from iirp.market.yahoo import fetch_market

    spec = job_specs().get(kind)
    if spec and spec.operation:
        return spec.operation(kind, target)
    if kind in {"sec_earnings", "sec_earnings_document"}:
        from iirp.events.collection import operation as earnings_operation
        return earnings_operation(kind, target, fetch_sec)
    if kind == "market_long_manage":
        return {}
    if kind == "market_long_history":
        if target.get("provider") == "tiingo":
            from iirp.market.tiingo import adapter
            return adapter(target).fetch(target)
        return fetch_market("market_history", provider_target(target))
    if kind == "market_stock_quotes":
        from iirp.market.stock_quotes import fetch_stock_quotes
        return fetch_stock_quotes(target)
    if kind == "company_size":
        from iirp.market.company_size import fetch
        return fetch(target, fetch_sec)
    if kind == "index_constituents" and target.get("history"):
        from iirp.market.membership_history import fetch
        return fetch(target["index_name"])
    if kind == "index_constituents":
        from iirp.market.constituents import fetch_index
        index = target["index_name"]
        try:
            return {"index_name": index, "rows": fetch_index(index)}
        except UserError as exc:
            return {"index_name": index, "error": str(exc)}
    if kind in ("market_identity", "market_history", "market_quote", "market_earnings"):
        return fetch_market(kind, provider_target(target))
    if kind == "research_compute":
        from iirp.analysis.research import compute_research

        cutoff = target["params"].get("cutoff_date")
        result = compute_research(
            target["params"],
            target["bars"],
            today=date.fromisoformat(cutoff) if cutoff else None,
            benchmark=target.get("benchmark"),
            sector=target.get("sector"),
        )
        result["metadata"]["dependencies"] = target.get("dependency_manifest")
        return result
    raise ValueError(f"unknown operation kind {kind!r}")


def raised_at(exc):
    """``module.function:line`` of the innermost named project frame that raised ``exc``."""
    for frame in reversed(traceback.extract_tb(exc.__traceback__)):
        path = Path(frame.filename).resolve()
        if path.is_relative_to(PACKAGE) and not frame.name.startswith("<"):
            module = ".".join(path.relative_to(PACKAGE.parent).with_suffix("").parts)
            return f"{module}.{frame.name}:{frame.lineno}"
    return None


def database_busy(exc):
    """Whether this process's own database session failed for now (a lock or statement timeout, a
    conflict, a lost connection), as when it claims its request slot: nothing the source said."""
    from sqlalchemy.exc import DBAPIError

    if not isinstance(exc, DBAPIError):
        return False
    from iirp.jobs.transient import passing

    return passing(exc)


def run_request(request):
    started = time.perf_counter()
    try:
        result = operation(request["kind"], request["target"])
        output = {"ok": True, "data": plain(result)}
    except Exception as exc:
        expected = isinstance(exc, (ProviderFailure, ValueError))
        where = None if expected else raised_at(exc)
        status = (exc.response.status_code if isinstance(exc, httpx.HTTPStatusError)
                  else getattr(exc, "status_code", None))
        output = {
            "ok": False,
            "error": str(exc) if expected
            else msg("source.operation_failed", error=type(exc).__name__, where=where),
            "retry_seconds": getattr(exc, "retry_seconds", 60),
            "error_type": type(exc).__name__,
            "status_code": status,
            "source_wait": getattr(exc, "source_wait", False),
            # A 5xx answer, a timeout or a lost connection: the same request can work later.
            "server_error": (isinstance(exc, httpx.TransportError)
                             or isinstance(status, int) and status >= 500),
        }
        if database_busy(exc):
            output.update(where=where, database_busy=True)
        elif not expected:
            # The child's stderr is discarded; the worker logs this instead. Network
            # errors are common and get one line (type and where), not a traceback.
            output["where"] = where
            if not isinstance(exc, httpx.TransportError):
                output["traceback"] = "".join(traceback.format_exception(exc))[-8000:]
    output["operation_seconds"] = time.perf_counter() - started
    return output


def main():
    global _SERVING
    # The child never publishes facts. If its supervising worker disappears,
    # terminate even when a provider library has blocked a Python thread.
    parent = os.getppid()
    def parent_watch():
        while True:
            time.sleep(1)
            if os.getppid() != parent:
                os._exit(125)
    threading.Thread(target=parent_watch, daemon=True).start()
    if "--serve" in sys.argv:
        _SERVING = True
        for line in sys.stdin.buffer:
            command = json.loads(line)
            watchdog = threading.Timer(120, lambda: os._exit(124))
            watchdog.daemon = True
            watchdog.start()
            try:
                source, dest = Path(command["input"]), Path(command["output"])
                if source.stat().st_size > 16 * 1024**2:
                    raise UserError("source.input_too_large")
                output = run_request(json.loads(source.read_bytes()))
                data = json.dumps(output, ensure_ascii=False, allow_nan=False).encode()
                if len(data) > 80 * 1024**2:
                    data = json.dumps({"ok": False, "error": msg("source.output_too_large"),
                                       "error_type": "RequestTooLarge"}).encode()
                temporary = dest.with_suffix(".tmp")
                temporary.write_bytes(data)
                temporary.replace(dest)
                # The warm child must not retain the result tree and encoded
                # response while its parent restores evidence and publishes it.
                # Dense event results otherwise pressure the shared memory
                # budget during JSONB insertion, even after bounded overlaps.
                del output, data
            finally:
                watchdog.cancel()
        return
    watchdog = threading.Timer(120, lambda: os._exit(124))
    watchdog.daemon = True
    watchdog.start()
    request = json.loads(sys.stdin.buffer.read(16 * 1024**2))
    sys.stdout.write(json.dumps(run_request(request), ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    # Nested adapters import this canonical module for ProviderFailure. Share the
    # running module so typed errors keep their message code in disposable children.
    sys.modules["iirp.jobs.operations"] = sys.modules[__name__]
    main()
