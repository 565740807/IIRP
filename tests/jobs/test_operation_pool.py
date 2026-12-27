"""Warm operation children: one per lane, closed when no job has used them for a while, started
again by the lane's next job, never closed while a job is using them."""
import threading
import time

from iirp.jobs import operation_pool
from iirp.jobs.operation_pool import OperationChild, OperationPool


class FakeChild:
    """An OperationChild without a process: counts its runs and whether it was closed."""
    made = []

    def __init__(self):
        self.runs, self.closed = [], False
        self.release = None
        FakeChild.made.append(self)

    def run(self, kind, target, checkpoint=lambda: True, **kwargs):
        self.runs.append(kind)
        if self.release is not None:
            self.release.wait(5)
        return {"ok": True}

    def close(self):
        self.closed = True


def pool(monkeypatch):
    FakeChild.made = []
    monkeypatch.setattr(operation_pool, "OperationChild", FakeChild)
    clock = [1000.0]
    monkeypatch.setattr(operation_pool.time, "monotonic", lambda: clock[0])
    return OperationPool(), clock


def test_an_unused_child_is_closed_and_the_next_job_starts_another(monkeypatch):
    operations, clock = pool(monkeypatch)
    operations.run("market_long_history", {})
    operations.run("research_compute", {})
    market, compute = FakeChild.made
    clock[0] += OperationPool.IDLE_SECONDS - 1
    operations.run("research_compute", {})
    operations.close_idle()
    assert not market.closed and not compute.closed
    clock[0] += 1
    operations.close_idle()
    # The market child sat unused for the whole time; the computation child ran a second ago.
    assert market.closed and not compute.closed
    assert list(operations.children) == ["compute"]
    operations.run("market_stock_quotes", {})
    assert len(FakeChild.made) == 3 and FakeChild.made[2].runs == ["market_stock_quotes"]
    assert operations.children["market"] is FakeChild.made[2]


def test_a_child_in_use_is_never_closed(monkeypatch):
    operations, clock = pool(monkeypatch)
    operations.run("market_long_history", {})
    [child] = FakeChild.made
    child.release = threading.Event()
    running = threading.Thread(target=operations.run, args=("market_long_history", {}))
    running.start()
    while len(child.runs) < 2:
        time.sleep(0.01)
    clock[0] += 10 * OperationPool.IDLE_SECONDS
    operations.close_idle()
    assert not child.closed
    child.release.set()
    running.join(5)
    # Its last job just ended: idle from now on.
    operations.close_idle()
    assert not child.closed
    clock[0] += OperationPool.IDLE_SECONDS
    operations.close_idle()
    assert child.closed


def test_closing_an_idle_child_ends_its_process(monkeypatch):
    operations = OperationPool()
    child = operations.children["market"] = OperationChild()
    child._start()
    process = child.proc
    try:
        operations.used["market"] = time.monotonic() - OperationPool.IDLE_SECONDS
        operations.close_idle()
        assert process.wait(5) is not None and "market" not in operations.children
    finally:
        child.close()
