"""A source poll that raises backs off, is recorded on its row and logs one short line.

Disposable iirp_v1_test_* database; the polls are stand-ins.
"""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from iirp.db import session
from iirp.jobs import poll_guard
from iirp.messages import decode, msg
from iirp.models import SourcePoll, now
from sqlalchemy.exc import OperationalError

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401


@pytest.fixture(autouse=True)
def clean(clean_lifecycle):  # noqa: F811
    yield


class Clock:
    def __init__(self):
        self.at = 1000.0

    def __call__(self):
        return self.at


class Cancelled(Exception):
    sqlstate = "57014"


def timed_out():
    triples = ", ".join(f"(%(p{n}_1)s, %(p{n}_2)s, %(p{n}_3)s)" for n in range(5442))
    return OperationalError(f"SELECT earnings_source.symbol FROM earnings_source WHERE "
                            f"(symbol, provider, key) IN ({triples})",
                            {f"p{n}_{k}": "0001652044-26-000001" for n in range(5442)
                             for k in (1, 2, 3)}, Cancelled("canceling statement"))


def poll(outcomes):
    def run(_stopping):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return SimpleNamespace(key="history", run=run)


def row():
    with session() as s:
        return s.get(SourcePoll, "history")


def test_a_raising_poll_backs_off_doubling_and_a_returned_run_resets_it():
    clock = Clock()
    guard = poll_guard.Guard(["history"], clock=clock)
    spec = poll([timed_out(), timed_out(), {"pages": 40}, timed_out()])
    started = now()
    assert guard.ready("history") and guard.run(spec, lambda: False) is None
    first = row()
    assert first.failures == 1 and first.next_poll_at >= started + timedelta(seconds=60)
    recorded = decode(first.last_error)
    assert recorded["code"] == "jobs.poll_raised" and recorded["params"]["count"] == 1
    assert recorded["params"]["error"] == "OperationalError"
    assert recorded["params"]["where"].startswith("iirp.jobs.poll_guard.run:")
    clock.at += 59
    assert not guard.ready("history")
    clock.at += 1
    assert guard.ready("history") and guard.run(spec, lambda: False) is None
    assert row().failures == 2 and decode(row().last_error)["params"]["count"] == 2
    clock.at += 119
    assert not guard.ready("history")
    clock.at += 1
    assert guard.run(spec, lambda: False) == {"pages": 40}
    assert (row().failures, row().last_error) == (0, None) and guard.ready("history")
    guard.run(spec, lambda: False)
    assert decode(row().last_error)["params"]["count"] == 1
    clock.at += 60
    assert guard.ready("history")


def test_the_wait_doubles_up_to_an_hour():
    assert [poll_guard.delay(count) for count in (1, 2, 3, 6, 7, 8, 40)] == [
        60, 120, 240, 1920, 3600, 3600, 3600]


def test_a_count_left_before_a_restart_continues_and_its_own_failures_stay():
    with session() as s, s.begin():
        s.add(SourcePoll(source="history", failures=5, next_poll_at=now(),
                         last_error='{"code":"jobs.poll_raised","params":{"count":5}}'))
    guard = poll_guard.Guard(["history"], clock=Clock())
    guard.run(poll([timed_out()]), lambda: False)
    assert guard.retry_at["history"] - Clock()() == 1920
    with session() as s, s.begin():
        own = msg("source.operation_failed", error="HTTPStatusError")
        s.get(SourcePoll, "history").last_error = own
    guard.run(poll([{}]), lambda: False)
    assert row().failures == 6  # A failure the poll recorded itself is not cleared.


def test_a_poll_that_returns_keeps_its_cadence_without_writes():
    guard = poll_guard.Guard(["history"], clock=Clock())
    spec = poll([{"pages": 1}] * 3)
    assert [guard.run(spec, lambda: False) for _ in range(3)] == [{"pages": 1}] * 3
    assert guard.ready("history") and row() is None and not guard.unchecked


def test_the_failure_line_is_short_without_the_statement_or_its_parameters(caplog):
    guard = poll_guard.Guard(["history"], clock=Clock())
    error = timed_out()
    assert len(str(error)) > 200_000
    with caplog.at_level("WARNING"):
        guard.run(poll([error]), lambda: False)
    [line] = [record.getMessage() for record in caplog.records]
    assert len(line) < 400 and "0001652044" not in line
    assert "sqlstate=57014" in line and "parameters=16326" in line
    assert "statement='SELECT earnings_source.symbol FROM earnings_source WHERE" in line
