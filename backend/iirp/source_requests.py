"""The one outbound HTTP entry: requests counted per source and US Eastern day.

Every request to an outside source goes through ``client`` (httpx) or the Yahoo
session in ``iirp.market.http`` (curl_cffi), and each one adds itself to its
source's row for the day with a single upsert after the response ends. httpx
counts every redirect hop; curl_cffi follows redirects inside libcurl, so a
Yahoo call counts once. Counting never fails or retries the request: any error
while counting is logged and only skips that count.
"""

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from iirp.db import session
from iirp.models import SourceRequestDay, now

ET = ZoneInfo("America/New_York")
# Days kept: today and the 89 Eastern days before it.
RETENTION_DAYS = 90
COUNTERS = ("requests", "bytes", "status_2xx", "status_4xx", "status_5xx", "timeouts", "failures")
log = logging.getLogger(__name__)


def outcome(status=None, timeout=False, expected=False):
    """The counter one request adds to besides ``requests``, or None.

    None for 1xx and 3xx and for an ``expected`` response, one a source gives by
    design and that is neither a success nor an error.
    """
    if expected:
        return None
    if timeout:
        return "timeouts"
    if status is None:
        return "failures"
    return {2: "status_2xx", 4: "status_4xx", 5: "status_5xx"}.get(status // 100)


def record(source, status=None, size=0, timeout=False, expected=False):
    values = {name: 0 for name in COUNTERS} | {"requests": 1, "bytes": size}
    if counter := outcome(status, timeout, expected):
        values[counter] = 1
    try:
        table = SourceRequestDay.__table__
        statement = insert(table).values(
            source=source, day=datetime.now(ET).date(), updated_at=now(), **values)
        statement = statement.on_conflict_do_update(
            index_elements=["source", "day"],
            set_={name: table.c[name] + statement.excluded[name] for name in COUNTERS}
            | {"updated_at": statement.excluded.updated_at})
        with session() as s, s.begin():
            s.execute(statement)
    except Exception as exc:
        log.warning("request count for %s skipped: %s", source, type(exc).__name__)


def recent(s, days=14):
    """The last ``days`` Eastern days, newest first, and their rows by source."""
    today = datetime.now(ET).date()
    listed = [today - timedelta(days=offset) for offset in range(days)]
    rows = s.scalars(select(SourceRequestDay).where(SourceRequestDay.day >= listed[-1])
                     .order_by(SourceRequestDay.source, SourceRequestDay.day.desc()))
    return {"days": listed, "items": [
        {"source": row.source, "day": row.day} | {name: getattr(row, name) for name in COUNTERS}
        for row in rows]}


def prune(s):
    """Remove days before the retention period; returns the number removed."""
    cutoff = datetime.now(ET).date() - timedelta(days=RETENTION_DAYS - 1)
    return s.execute(delete(SourceRequestDay).where(SourceRequestDay.day < cutoff)).rowcount


class _CountedStream(httpx.SyncByteStream):
    def __init__(self, stream, source, status):
        self.stream, self.source, self.status = stream, source, status
        self.size, self.timeout, self.done = 0, False, False

    def __iter__(self):
        try:
            for chunk in self.stream:
                self.size += len(chunk)
                yield chunk
        except httpx.TimeoutException:
            self.timeout = True
            raise

    def close(self):
        try:
            self.stream.close()
        finally:
            if not self.done:
                self.done = True
                record(self.source, self.status, self.size, self.timeout)


class CountingTransport(httpx.BaseTransport):
    """Counts each request, every redirect hop included.

    ``source`` is the name, or a callable that maps a request to its name.
    """

    def __init__(self, source, inner):
        self.source, self.inner = source, inner

    def handle_request(self, request):
        source = self.source(request) if callable(self.source) else self.source
        try:
            response = self.inner.handle_request(request)
        except httpx.TimeoutException:
            record(source, timeout=True)
            raise
        except httpx.TransportError:
            record(source)
            raise
        if response.is_closed:
            # A response built from finished content (as in tests) has nothing left to stream.
            record(source, response.status_code, len(response.content))
            return response
        response.stream = _CountedStream(response.stream, source, response.status_code)
        return response

    def close(self):
        self.inner.close()


def transport():
    return httpx.HTTPTransport()


def client(source, **options):
    """An ``httpx.Client`` whose requests count toward ``source``."""
    return httpx.Client(transport=CountingTransport(source, transport()), **options)
