"""Bounded warm child per coordinator thread, with the same lease/deadline fence."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from iirp.config import ROOT
from iirp.messages import UserError


class OperationInterrupted(Exception):
    pass


class OperationChild:
    def __init__(self, *, max_jobs=32, poll_seconds=0.1):
        self.max_jobs = max_jobs
        self.poll_seconds = poll_seconds
        self.proc = None
        self.directory = None
        self.errors = None
        self.completed = 0

    def close(self):
        if self.proc:
            if self.proc.poll() is None:
                os.killpg(self.proc.pid, signal.SIGTERM)
                try:
                    self.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                    self.proc.wait(timeout=2)
            self.proc.stdin.close()
            self.proc = None
        if self.errors:
            self.errors.close()
            self.errors = None
        if self.directory:
            self.directory.cleanup()
            self.directory = None

    def _start(self):
        self.close()
        self.directory = tempfile.TemporaryDirectory(prefix="iirp-operation-")
        self.errors = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "iirp.jobs.operations", "--serve"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=self.errors,
            start_new_session=True,
            env={**os.environ, "PYTHONPATH": str(ROOT / "backend")},
        )
        self.started = time.monotonic()
        self.completed = 0

    def run(self, kind, target, checkpoint=lambda: True, *, deadline=110):
        if (
            not self.proc
            or self.proc.poll() is not None
            or self.completed >= self.max_jobs
            or time.monotonic() - self.started >= 600
        ):
            self._start()
        directory = Path(self.directory.name)
        source, result = directory / "request.json", directory / "response.json"
        result.unlink(missing_ok=True)
        payload = json.dumps(
            {"kind": kind, "target": target}, ensure_ascii=False, default=str
        ).encode()
        if len(payload) > 16 * 1024**2:
            raise UserError("source.input_too_large")
        source.write_bytes(payload)
        self.proc.stdin.write(
            (json.dumps({"input": str(source), "output": str(result)}) + "\n").encode()
        )
        self.proc.stdin.flush()
        started = time.monotonic()
        next_checkpoint = started
        try:
            while not result.exists():
                current = time.monotonic()
                if current >= next_checkpoint:
                    if not checkpoint():
                        raise OperationInterrupted
                    next_checkpoint = current + 0.1
                if self.proc.poll() is not None:
                    raise RuntimeError(f"operation subprocess exited {self.proc.returncode}")
                if time.monotonic() - started > deadline:
                    raise TimeoutError("operation unit exceeded its time limit")
                time.sleep(self.poll_seconds)
            if result.stat().st_size > 80 * 1024**2:
                raise UserError("source.output_too_large")
            response = json.loads(result.read_bytes())
            self.completed += 1
            return response
        except BaseException:
            # No failed/paused/cancelled operation can remain alive in the pool.
            self.close()
            raise


class OperationPool:
    """At most two warm children: one Yahoo lane and one computation lane.

    SEC keeps its disposable isolation, so idle processes cannot multiply the
    worker's steady resident memory by the executor's thread count. A child left
    unused for ``IDLE_SECONDS`` is closed (``close_idle``): idle, it still holds
    the libraries and results of its last jobs (about 110-170 MiB) in the worker's
    cgroup, often while the evening's SEC and page work peaks there. It is started
    again by its lane's next job, which a child older than 600 s or past its job
    limit would need anyway.
    """
    IDLE_SECONDS = 120

    def __init__(self):
        self.children = {}
        self.busy = set()
        self.used = {}
        self.lock = threading.Lock()

    def run(self, kind, *args, **kwargs):
        lane = "compute" if kind == "research_compute" else "market"
        with self.lock:
            child = self.children.get(lane)
            if child is None:
                child = self.children[lane] = OperationChild()
            self.busy.add(lane)
        try:
            return child.run(kind, *args, **kwargs)
        finally:
            with self.lock:
                self.busy.discard(lane)
                self.used[lane] = time.monotonic()

    def close_idle(self):
        """Close the children no job has used for ``IDLE_SECONDS``; a lane's next job starts
        a new one."""
        current = time.monotonic()
        with self.lock:
            idle = [lane for lane in self.children if lane not in self.busy
                    and current - self.used.get(lane, current) >= self.IDLE_SECONDS]
            closing = [self.children.pop(lane) for lane in idle]
        for child in closing:
            child.close()

    def close(self):
        for child in self.children.values():
            child.close()
