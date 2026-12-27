"""Worker startup steps that may finish late instead of stopping the worker.

From a cold disk (after a host restart, a deploy or memory pressure) one startup statement can
exceed its 5-second timeout, and an exit only restarts the process into the same cold reads.
A step that raises is logged with its name, duration and error, and the coordinator starts
anyway. A step that ``retries`` runs again from the coordinator loop after ``FIRST`` seconds,
doubling up to ``LIMIT``, until it succeeds once; any other step is only attempted once
because what it repairs also repairs itself (an abandoned poll lease expires).
"""

import logging
import time

from sqlalchemy.exc import DBAPIError

from iirp.jobs.poll_guard import summary

FIRST = 60
LIMIT = 600


def delay(failures):
    """Seconds before the next attempt after ``failures`` failures in a row."""
    return min(LIMIT, FIRST * 2 ** min(failures - 1, 6))


class StartupSteps:
    """Named startup steps; failed ones that retry wait in ``pending`` until they succeed."""

    def __init__(self, times, clock=time.monotonic):
        self.times, self.clock = times, clock
        self.pending: dict[str, tuple] = {}

    def run(self, name, call, *, retries=True):
        """Run a step now; returns whether it succeeded."""
        with self.times.step(name):
            return self._attempt(name, call, 0, retries)

    def retry(self):
        """Run again the failed steps whose wait has passed."""
        for name, (call, failures, due) in list(self.pending.items()):
            if self.clock() >= due:
                self._attempt(name, call, failures, True)

    def _attempt(self, name, call, failures, retries):
        started = self.clock()
        try:
            call()
        except Exception as exc:
            failures += 1
            wait = delay(failures) if retries else None
            if retries:
                self.pending[name] = (call, failures, self.clock() + wait)
            # Database errors are one line; anything else keeps its traceback.
            logging.warning("startup step failed step=%s seconds=%.1f attempt=%d retry_seconds=%s %s",
                            name, self.clock() - started, failures, wait, summary(exc),
                            exc_info=not isinstance(exc, DBAPIError))
            return False
        self.pending.pop(name, None)
        if failures:
            logging.info("startup step done step=%s seconds=%.1f attempt=%d",
                         name, self.clock() - started, failures + 1)
        return True
