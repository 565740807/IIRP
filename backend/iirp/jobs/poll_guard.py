"""Source polls that raise: back off, record the failure, log one short line.

A ``PollSpec.run`` that raises rolls back its own transaction, so its row keeps the old
``next_poll_at`` and ``due()`` stays true; the worker would run it again at once, with
nothing recorded (a timing-out round once ran every 6.5 s, 425 times in 50 minutes). Polls
handle their expected failures themselves; this covers what escapes them.

After an escape the poll waits ``FIRST`` seconds, doubling up to ``LIMIT``, until a run
returns. Each escape is written in its own short transaction to the poll's ``source_poll``
row (``source`` = the poll key): ``failures`` + 1, ``next_poll_at`` no earlier than the
retry, and ``last_error`` = ``jobs.poll_raised`` with the error class, where it was raised
and the consecutive count; health warns from ``WARN_AFTER`` in a row. A returned run clears
that record (not a failure the poll recorded itself). The log line names the error class,
place, SQL state, statement head (``HEAD`` characters) and parameter count, never the whole
statement or its parameters, which can be thousands of values.
"""

import logging
import time
from datetime import timedelta

from sqlalchemy.dialects.postgresql import insert

from iirp.db import session
from iirp.jobs.operations import raised_at
from iirp.messages import decode, msg
from iirp.models import SourcePoll, now

FIRST = 60
LIMIT = 3600
WARN_AFTER = 3
HEAD = 160
CODE = "jobs.poll_raised"


def delay(count):
    """Seconds to wait after ``count`` escapes in a row."""
    return min(LIMIT, FIRST * 2 ** min(count - 1, 6))


def consecutive(last_error):
    """Escapes in a row recorded in a ``last_error``; 0 for any other error."""
    data = decode(last_error)
    return int(data["params"].get("count") or 0) if data and data["code"] == CODE else 0


def summary(exc):
    """One short line on an error: class, place, SQL state, statement head, parameter count."""
    parts = [f"type={type(exc).__name__}", f"where={raised_at(exc)}"]
    if state := getattr(getattr(exc, "orig", None), "sqlstate", None):
        parts.append(f"sqlstate={state}")
    if statement := getattr(exc, "statement", None):
        params = getattr(exc, "params", None)
        parts += [f"statement={' '.join(statement.split())[:HEAD]!r}",
                  f"parameters={len(params) if hasattr(params, '__len__') else 0}"]
    return " ".join(parts)


def record(key, exc):
    """Write one escape to the poll's row; returns the consecutive count."""
    stamp = now()
    with session() as s, s.begin():
        s.execute(insert(SourcePoll).values(source=key, next_poll_at=stamp, updated_at=stamp)
                  .on_conflict_do_nothing())
        row = s.get(SourcePoll, key, with_for_update=True, populate_existing=True)
        count = consecutive(row.last_error) + 1
        row.failures += 1
        row.last_error = msg(CODE, poll=key, error=type(exc).__name__, where=raised_at(exc),
                             count=count)
        row.next_poll_at = max(row.next_poll_at, stamp + timedelta(seconds=delay(count)))
        row.updated_at = stamp
    return count


def clear(key):
    """After a returned run: clear an escape record left on the poll's row."""
    with session() as s, s.begin():
        row = s.get(SourcePoll, key, with_for_update=True)
        if row is not None and consecutive(row.last_error):
            row.failures, row.last_error, row.updated_at = 0, None, now()


class Guard:
    """Backoff of the extension polls of one worker: ``ready`` before submitting a poll,
    ``run`` in its slot. Each poll runs one at a time, so a key has one writer."""

    def __init__(self, keys=(), clock=time.monotonic):
        self.clock = clock
        self.retry_at = {}
        self.failed = {}
        # A record from before this worker started is cleared by the first returned run.
        self.unchecked = set(keys)

    def ready(self, key):
        return self.clock() >= self.retry_at.get(key, 0.0)

    def run(self, spec, stopping):
        try:
            result = spec.run(stopping)
        except Exception as exc:
            self._raised(spec.key, exc)
            return None
        if spec.key in self.failed or spec.key in self.unchecked:
            try:
                clear(spec.key)
                self.unchecked.discard(spec.key)
            except Exception as exc:
                logging.warning("source poll record not cleared poll=%s %s", spec.key,
                                summary(exc))
            self.failed.pop(spec.key, None)
        return result

    def _raised(self, key, exc):
        count = self.failed.get(key, 0) + 1
        try:
            count = max(count, record(key, exc))
        except Exception as error:
            logging.warning("source poll failure not recorded poll=%s %s", key, summary(error))
        self.failed[key] = count
        wait = delay(count)
        self.retry_at[key] = self.clock() + wait
        logging.warning("source poll failed poll=%s count=%s retry_seconds=%s %s", key, count,
                        wait, summary(exc))
