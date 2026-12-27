"""Coordinator steps that fail alone: one savepoint per step and an in-process backoff."""
import logging
import time
from dataclasses import dataclass

from iirp.jobs.timing import log_slow_call
from iirp.messages import UserError


@dataclass
class StepFailure:
    """In-process backoff of one failing step; a restart retries at once."""
    failures: int
    code: str
    retry_at: float


# Failing steps wait 30 s, 60 s, ... up to 30 minutes between attempts.
BACKOFF_SECONDS, BACKOFF_LIMIT = 30, 1800
# Keyed by step name. Each coordinator process has its own table; reset() empties it.
FAILURES: dict[str, StepFailure] = {}


def reset():
    """Forget every backoff, so each step runs on its next turn."""
    FAILURES.clear()


def isolated(s, name, callback, *args):
    """Run one step in its own savepoint. A failure rolls back only this step, is
    logged once per attempt and returns the seconds until the next attempt."""
    failure = FAILURES.get(name)
    if failure and time.monotonic() < failure.retry_at:
        return failure.retry_at - time.monotonic()
    # Earlier steps' pending writes flush here, outside this step: a failure while
    # writing them belongs to the enclosing transaction and propagates.
    s.flush()
    started = time.monotonic()
    try:
        with s.begin_nested():
            callback(s, *args)
    except Exception as exc:
        failures = failure.failures + 1 if failure else 1
        delay = min(BACKOFF_SECONDS * 2 ** (failures - 1), BACKOFF_LIMIT)
        code = exc.code if isinstance(exc, UserError) else "schedule.failed"
        FAILURES[name] = StepFailure(failures, code, time.monotonic() + delay)
        logging.exception(
            "schedule step failed step=%s code=%s type=%s failures=%s retry_seconds=%s",
            name, code, type(exc).__name__, failures, delay)
        return delay
    finally:
        log_slow_call("schedule step", started, step=name)
    FAILURES.pop(name, None)
    return None
