"""Named step durations for the coordinator, so a slow round names its cause."""
import logging
import time
from contextlib import contextmanager

from iirp.jobs.memory import process_memory

# A coordinator round normally takes well under three seconds. Five seconds
# already delays claims and is a third of the 15-second worker health cutoff.
SLOW_SECONDS = 5.0


class StepTimes:
    """Durations of one round's named steps; a slow round is logged once."""

    def __init__(self):
        self.started = time.monotonic()
        self.steps: dict[str, float] = {}

    @contextmanager
    def step(self, name):
        started = time.monotonic()
        try:
            yield
        finally:
            self.steps[name] = self.steps.get(name, 0.0) + time.monotonic() - started

    def log_if_slow(self, label, threshold=SLOW_SECONDS):
        """Log the slowest steps, the shared pool state (a pool wait shows as full) and this
        process's memory (a round slowed by swapping shows its swapped-out part)."""
        elapsed = time.monotonic() - self.started
        if elapsed >= threshold:
            from iirp.db import engine

            slowest = sorted(self.steps.items(), key=lambda item: -item[1])[:5]
            logging.warning("%s slow seconds=%.1f steps=%s pool=%r memory=%s", label, elapsed,
                            ",".join(f"{name}:{seconds:.1f}" for name, seconds in slowest),
                            engine().pool.status(), process_memory())
        return elapsed


def log_slow_call(label, started, threshold=SLOW_SECONDS, **fields):
    """One line for a single slow call (a batch plan, a schedule, an extension tick)."""
    seconds = time.monotonic() - started
    if seconds >= threshold:
        details = " ".join(f"{key}={value}" for key, value in fields.items())
        logging.warning("%s slow seconds=%.1f %s", label, seconds, details)
