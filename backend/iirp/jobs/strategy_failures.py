"""Consecutive failed runs of a collection strategy, kept in its options for health checks.

The worker's in-process backoff is invisible to the web process, so each failed run is
also written to the strategy row under ``schedule_failures``; one successful run clears it.
"""
from dataclasses import dataclass
from datetime import datetime

OPTION = "schedule_failures"
# Single failures (a lock or statement timeout) recover on the next attempt. Three in a
# row span at least 90 seconds of backoff (30 s, then 60 s) and are worth a warning.
WARN_AFTER = 3


@dataclass(frozen=True)
class StrategyFailures:
    count: int
    """Failed runs in a row."""
    code: str
    """Message code of the latest failure; ``schedule.failed`` for an unexpected error."""
    since: datetime
    """First failure of this streak."""
    last: datetime
    """Latest failure."""

    @classmethod
    def read(cls, options) -> "StrategyFailures | None":
        """The saved streak, or None when there is none or it cannot be read."""
        value = (options or {}).get(OPTION)
        if not isinstance(value, dict):
            return None
        try:
            return cls(int(value["count"]), str(value["code"]),
                       datetime.fromisoformat(value["since"]),
                       datetime.fromisoformat(value["last"]))
        except (KeyError, TypeError, ValueError):
            return None

    def stored(self) -> dict:
        return {"count": self.count, "code": self.code,
                "since": self.since.isoformat(), "last": self.last.isoformat()}


def record_failure(options, code, at) -> dict:
    """Options with one more failed run added to the streak."""
    previous = StrategyFailures.read(options)
    streak = StrategyFailures(previous.count + 1 if previous else 1, code,
                              previous.since if previous else at, at)
    return {**options, OPTION: streak.stored()}


def clear_failures(options) -> dict:
    """Options without a streak; the same object when there is none."""
    if OPTION not in options:
        return options
    return {key: value for key, value in options.items() if key != OPTION}
