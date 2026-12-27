"""Browser smoke orchestration in locked Docker tools or the CI uv environment."""

import argparse
import json
import math
import os
import secrets
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
CLOCKS = {
    "intraday": "2026-10-09T15:00:00+00:00",
    "after-close": "2026-10-09T21:00:00+00:00",
    "weekend": "2026-10-10T16:00:00+00:00",
}


def output_directory():
    path = Path(os.environ.get("IIRP_E2E_OUTPUT_DIR") or tempfile.mkdtemp(prefix="iirp-e2e-"))
    path = path.resolve()
    if path.is_relative_to(ROOT):
        raise SystemExit("E2E artifacts must be stored outside the repository")
    path.mkdir(parents=True, exist_ok=True)
    print(f"Browser logs, traces, screenshots and measurements: {path}", flush=True)
    return path


def say(text):
    """One line in one write: clocks beside each other print from their own threads."""
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def run(command, label="", **kwargs):
    """Run a command; with a label, each line it prints starts with that label."""
    kwargs = {"cwd": ROOT, **kwargs}
    if not label:
        return subprocess.run(command, check=True, **kwargs)
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          encoding="utf-8", errors="replace", **kwargs) as process:
        for line in process.stdout:
            say(f"[{label}] {line.rstrip()}")
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, command)


def interrupted(_signum, _frame):
    raise KeyboardInterrupt


def parse(argv):
    parser = argparse.ArgumentParser(
        prog="iirp e2e", description=__doc__,
        epilog="Arguments after -- go to Playwright, for example: -- --grep watchlist")
    parser.add_argument("--clock", action="append", choices=list(CLOCKS),
                        help="run only this clock (repeatable; default: all of them)")
    argv = list(argv)
    split = argv.index("--") if "--" in argv else len(argv)
    options = parser.parse_args(argv[:split])
    options.clocks = [name for name in CLOCKS if name in (options.clock or CLOCKS)]
    options.playwright = argv[split + 1:]
    return options


# Tests per Playwright run in a full suite: about 4 minutes with four workers, well within the
# configuration's globalTimeout, so that a run never stops early because the suite has grown.
BATCH_TESTS = 300
# Browsers Playwright runs at once (frontend/playwright.config.ts); IIRP_E2E_WORKERS sets another.
# The one web process serves them all: with six, multi-width layout tests ran out of time.
WORKERS = 4


def browser_workers():
    value = os.environ.get("IIRP_E2E_WORKERS", "")
    if not value:
        return WORKERS
    if not value.isdigit() or int(value) < 1:
        raise SystemExit("IIRP_E2E_WORKERS must be a whole number, at least 1")
    return int(value)


# Memory for one clock's stack (web and guest processes, PostgreSQL, browsers), and what stays free
# for the running instance; CPU threads a clock keeps busy. With less, fewer clocks run at once.
CLOCK_MEMORY = 4 << 30
MEMORY_RESERVE = 8 << 30
CLOCK_CPUS = 6
# Docker's default is 1024 shares: under contention the running instance gets most of the CPU.
CPU_SHARES = 256


def clocks_at_once(clocks, available):
    """How many clocks run beside each other: IIRP_E2E_CLOCKS, or as many as there is room for."""
    value = os.environ.get("IIRP_E2E_CLOCKS", "")
    if value:
        if not value.isdigit() or int(value) < 1:
            raise SystemExit("IIRP_E2E_CLOCKS must be a whole number, at least 1")
        return min(int(value), clocks)
    return max(1, min(clocks, (available - MEMORY_RESERVE) // CLOCK_MEMORY,
                      os.cpu_count() // CLOCK_CPUS))


COUNTS = ("passed", "failed", "skipped", "did not run")


@dataclass(frozen=True)
class Step:
    """One Playwright run on a clock's stack, with its own report and output directory."""
    name: str
    command: str
    report: str
    counted: bool = True


def batch_count(total):
    return max(1, math.ceil(total / BATCH_TESTS))


def browser_steps(scenario, playwright=(), total=0):
    """The Playwright runs of one clock, in order, on the stack the clock has already started.

    The full suite measures performance first, with one worker on a cold browser, so both bundle
    versions get the same protocol; its report is kept but not counted, as the suite skips that
    test. The suite then runs in Playwright shards: consecutive slices of the listed tests that
    together cover each test exactly once, so a new spec is run without any batch configuration.
    Arguments for Playwright narrow the run: one run with them, no measurement and no shards.
    """
    run = "IIRP_E2E_SKIP_PERFORMANCE=1 exec npx --no-install playwright test"
    if playwright:
        return [Step("narrowed", run + "".join(" " + shlex.quote(part) for part in playwright),
                     "results.json")]
    steps = []
    if scenario == "intraday":
        steps.append(Step("performance", "IIRP_E2E_BATCH=performance exec npx --no-install "
                          "playwright test e2e/performance.spec.ts --project=en --workers=1",
                          "results-performance.json", counted=False))
    shards = batch_count(total)
    steps.extend(Step(f"batch {index}/{shards}", f"IIRP_E2E_BATCH={index} {run} "
                      f"--shard={index}/{shards}", f"results-{index}.json")
                 for index in range(1, shards + 1))
    return steps


def outcome(results):
    """Counts from Playwright's JSON report; a test without a result did not run."""
    try:
        report = json.loads(results.read_text())
    except (OSError, ValueError):
        return None
    counts = dict.fromkeys(COUNTS, 0)
    suites = list(report.get("suites", []))
    while suites:
        suite = suites.pop()
        suites.extend(suite.get("suites", []))
        for test in (test for spec in suite.get("specs", []) for test in spec.get("tests", [])):
            if not test.get("results"):
                counts["did not run"] += 1
            elif test.get("status") == "skipped":
                counts["skipped"] += 1
            elif test.get("status") in ("expected", "flaky"):
                counts["passed"] += 1
            else:
                counts["failed"] += 1
    return counts


def listed(results):
    """Number of tests in a `playwright test --list` JSON report, or None without one."""
    counts = outcome(results)
    return None if counts is None else sum(counts.values())


def minutes(seconds):
    whole, rest = divmod(round(seconds), 60)
    return f"{whole}m {rest:02d}s"


def tally(counts):
    return ", ".join(f"{value} {key}" for key, value in (counts or {}).items()) or "no report"


@contextmanager
def recorded(runs, scenario):
    """Records one clock's result; a failed clock lets the remaining clocks run."""
    result = runs[scenario] = {"counts": None, "seconds": 0.0, "error": None}
    try:
        yield result
    except subprocess.CalledProcessError as failure:
        result["error"] = f"exit status {failure.returncode}"
    except RuntimeError as failure:
        result["error"] = str(failure)
    counts = result["counts"]
    if not result["error"] and (counts is None or counts["failed"] or counts["did not run"]):
        result["error"] = "incomplete report"


def run_steps(result, scenario, steps, artifacts, launch, total=None, measured=lambda: None):
    """Runs each step in turn, also after a failed one, and adds the counted reports up;
    ``measured`` is called once the performance measurement, if any, is over.

    `total` is the listed size of the full suite; the batches must report exactly that many tests.
    """
    errors = []
    for step in steps:
        if step.counted:
            measured()
        report = artifacts / step.report
        report.unlink(missing_ok=True)
        started = time.monotonic()
        try:
            launch(step.command)
        except subprocess.CalledProcessError as failure:
            errors.append(f"{step.name}: exit status {failure.returncode}")
        seconds = time.monotonic() - started
        result["seconds"] += seconds
        counts = outcome(report)
        say(f"E2E {scenario} {step.name}: {tally(counts)} in {minutes(seconds)}")
        if counts is None:
            errors.append(f"{step.name}: no report")
        elif not step.counted:
            continue
        else:
            result["counts"] = {key: (result["counts"] or {}).get(key, 0) + counts[key]
                                for key in COUNTS}
    reported = sum((result["counts"] or {}).values())
    if total is not None and not errors and reported != total:
        errors.append(f"batches reported {reported} of {total} listed tests")
    if errors:
        result["error"] = "; ".join(errors)


def summarize(runs):
    """Prints one line per clock; exits non-zero when any clock failed."""
    print("E2E summary:", flush=True)
    for scenario, result in runs.items():
        error = f" — {result['error']}" if result["error"] else ""
        print(f"  {scenario:<12} {tally(result['counts'])} in {minutes(result['seconds'])}{error}",
              flush=True)
    if any(result["error"] for result in runs.values()):
        raise SystemExit(1)


def run_clock(result, scenario, artifacts, playwright, launch, measured=lambda: None):
    """Runs one clock's suite on its started stack, every batch with the same web and database.

    The full suite is listed first: specs read the clock's fixtures when they load, and the
    batches must together report every listed test.
    """
    total = None
    if not playwright:
        report = artifacts / "suite.json"
        report.unlink(missing_ok=True)
        launch('PLAYWRIGHT_JSON_OUTPUT_FILE="$IIRP_E2E_OUTPUT_DIR/suite.json" '
               "exec npx --no-install playwright test --list --reporter=json")
        total = listed(report)
        if not total:
            raise RuntimeError(f"Could not list the browser tests; see {report}")
        say(f"E2E {scenario}: {total} tests in {batch_count(total)} batches")
    steps = browser_steps(scenario, playwright, total)
    run_steps(result, scenario, steps, artifacts, launch, total, measured)


def available_memory():
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    return 0  # macOS: Docker runs in a virtual machine of its own size; one clock at a time.


def run_clocks(clocks, together, one_clock, stop, measuring=True):
    """Runs ``one_clock(result, clock, measured)`` for every clock, ``together`` at a time, and
    returns their results. A run ``measuring`` performance does so first, on the intraday clock
    and a quiet machine: the others start when it has called ``measured`` (or has ended). When the
    run is interrupted, ``stop`` must make the clocks' commands end."""
    runs = {name: None for name in clocks}  # The summary keeps the clocks' order.
    quiet = threading.Event()
    if not measuring or "intraday" not in clocks:
        quiet.set()

    def clock(name):
        if name != "intraday":
            quiet.wait()
        try:
            with recorded(runs, name) as result:
                one_clock(result, name, quiet.set)
        finally:
            if name == "intraday":
                quiet.set()

    with ThreadPoolExecutor(together) as threads:
        try:
            for finished in [threads.submit(clock, name) for name in clocks]:
                finished.result()
        except BaseException:
            stop()
            raise
    return runs


def docker(app_image, postgres_image, frontend, argv=()):
    options = parse(argv)
    workers = browser_workers()
    output = output_directory()
    # With the suite's own test features (frontend/e2e/features); inert unless a test uses one.
    frontend(["env", "VITE_E2E_FEATURES=1", "npm", "run", "build"])
    name = "iirp-e2e-" + secrets.token_hex(6)
    database = "iirp_v1_test_e2e"
    image = (ROOT / "deploy/playwright-image.txt").read_text().strip()
    user = f"{os.getuid()}:{os.getgid()}"
    # Synchronize dependencies before entering the network with no external route.
    run(["docker", "run", "--rm", "--user", user,
         "--entrypoint", "sh", "-v", f"{ROOT}:/workspace", "-w", "/workspace",
         "-e", "PYTHONPATH=/workspace/backend",
         "-e", "UV_PROJECT_ENVIRONMENT=/workspace/.tools/linux-python",
         "-e", "UV_CACHE_DIR=/workspace/.tools/linux-uv-cache", app_image,
         "-c", "uv sync --frozen --no-editable && /workspace/.tools/linux-python/bin/python scripts/sync_extras.py"])
    together = clocks_at_once(len(options.clocks), available_memory())
    say(f"E2E clocks at once: {together}, with {workers} browsers each")
    stopping = threading.Event()

    def start(command, label=""):
        # The threads of a stopped run must not start containers the cleanup has passed.
        if stopping.is_set():
            raise RuntimeError("stopped")
        run(command, **({"label": label} if label else {}))

    # One clock: its own PostgreSQL and web container, then the browser runs. Nothing is shared
    # with another clock but the network, so they can run beside each other.
    def one_clock(result, scenario, measured):
        stack = f"{name}-{scenario}"
        artifacts = output / scenario
        artifacts.mkdir(exist_ok=True)
        (artifacts / "fixtures.json").unlink(missing_ok=True)
        password, guest_password = secrets.token_hex(16), secrets.token_hex(16)
        limits = ["--cpu-shares", str(CPU_SHARES)]
        # Browser profiles and the web process's runtime directory stay in memory.
        files = ["--tmpfs", "/tmp:rw,exec,mode=1777,size=16g", "--memory", "8g"]

        def browser(command):
            # Chromium keeps its shared memory in /dev/shm: 1 GiB per two browsers.
            start(["docker", "run", "--rm", "--shm-size", f"{max(1, (workers + 1) // 2)}g",
                   *limits, *files,
                   "--user", user, "-e", "HOME=/tmp", "-v", f"{ROOT}:/workspace",
                   "-w", "/workspace/frontend",
                   "-e", "IIRP_E2E_OUTPUT_DIR=/e2e-output", "-e", f"IIRP_E2E_WORKERS={workers}",
                   "-e", f"IIRP_E2E_CLOCKS={together}", "--name", stack + "-browser", "--network", f"container:{stack}-web",
                   "-v", f"{artifacts}:/e2e-output",
                   "-e", "IIRP_E2E_BASE_URL=http://127.0.0.1:18081",
                   "-e", "IIRP_E2E_GUEST_URL=http://127.0.0.1:18082",
                   image, "sh", "-c", command], scenario if together > 1 else "")

        try:
            start(["docker", "run", "-d", "--rm", "--name", stack + "-pg", "--network", name,
                   "--tmpfs", "/var/lib/postgresql:rw,size=2g", "--shm-size", "256m", *limits,
                   "-e", "POSTGRES_USER=iirp", "-e", "POSTGRES_PASSWORD=" + password,
                   "-e", "POSTGRES_DB=" + database, postgres_image,
                   "postgres", "-c", "fsync=off", "-c", "synchronous_commit=off"])
            for _ in range(120):
                if subprocess.run(["docker", "exec", stack + "-pg", "pg_isready", "-U", "iirp",
                                   "-d", database, "-h", "127.0.0.1"],
                                  capture_output=True).returncode == 0:
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError("Temporary PostgreSQL did not become ready")
            start(["docker", "run", "-d", "--name", stack + "-web", "--network", name, *limits, *files,
                   "--user", user, "--entrypoint", "sh",
                   "-v", f"{ROOT}:/workspace", "-v", f"{artifacts}:/e2e-output", "-w", "/workspace",
                   "-e", "PYTHONPATH=/workspace:/workspace/backend", "-e", "IIRP_MODE=development",
                   # As scripts/cli.py's BYTECODE_CACHE: the image keeps no compiled bytecode.
                   "-e", "PYTHONDONTWRITEBYTECODE=",
                   "-e", "PYTHONPYCACHEPREFIX=/workspace/.tools/linux-pycache",
                   "-e", "IIRP_RUNTIME_DIR=/tmp/iirp-e2e-runtime", "-e", "IIRP_SEC_USER_AGENT=",
                   "-e", f"IIRP_DATABASE_URL=postgresql+psycopg://iirp:{password}@{stack}-pg:5432/{database}",
                   "-e", f"IIRP_GUEST_DB_PASSWORD={guest_password}",
                   app_image, "-c", "exec .tools/linux-python/bin/python -m scripts.e2e_server "
                   f"--clock {CLOCKS[scenario]} --output /e2e-output"])
            for _ in range(180):
                if (artifacts / "fixtures.json").exists():
                    probe = subprocess.run(["docker", "exec", stack + "-web",
                        ".tools/linux-python/bin/python", "-c",
                        "from urllib.request import urlopen; urlopen('http://127.0.0.1:18081/health/ready', timeout=1)"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    if probe.returncode == 0:
                        break
                if subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", stack + "-web"],
                                  capture_output=True, text=True).stdout.strip() != "true":
                    raise RuntimeError("Browser web container exited; see web.log")
                time.sleep(0.5)
            else:
                raise RuntimeError("Browser fixtures did not become ready")
            run_clock(result, scenario, artifacts, options.playwright, browser, measured)
        finally:
            with (artifacts / "web.log").open("w") as log:
                subprocess.run(["docker", "logs", stack + "-web"], stdout=log, stderr=log)
            remove(scenario)

    def remove(scenario):
        for part in ["browser", "web", "pg"]:
            subprocess.run(["docker", "rm", "-f", f"{name}-{scenario}-{part}"], capture_output=True)

    def stop():
        stopping.set()
        for scenario in options.clocks:
            remove(scenario)

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGHUP, interrupted)
    try:
        run(["docker", "network", "create", "--internal", name])
        runs = run_clocks(options.clocks, together, one_clock, stop,
                          measuring=not options.playwright)
    finally:
        stop()
        subprocess.run(["docker", "network", "rm", name], capture_output=True)
        print(f"E2E artifacts: {output}", flush=True)
    summarize(runs)


def end_group(child, patience=10):
    """Ends a process started in a session of its own and everything it started. Killing the web
    process alone would leave its guest process on the port, answering the next clock's tests with
    the old clock."""
    child.terminate()
    try:
        child.wait(timeout=patience)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    child.wait()


def native(argv=()):
    """CI owns its isolated PostgreSQL service; this owns every web child process."""
    options = parse(argv)
    output = output_directory()
    signal.signal(signal.SIGTERM, interrupted)
    port = int(os.environ.get("IIRP_E2E_PORT", "18082"))
    # The guest process listens on the next port, as the guest role with this run's password.
    guest_password = secrets.token_hex(16)
    runs = {}

    def browser(directory, command):
        run(["sh", "-c", command], cwd=ROOT / "frontend",
            env={**os.environ, "IIRP_E2E_OUTPUT_DIR": str(directory),
                 "IIRP_E2E_BASE_URL": f"http://127.0.0.1:{port}",
                 "IIRP_E2E_GUEST_URL": f"http://127.0.0.1:{port + 1}"})
    for scenario in options.clocks:
        clock = CLOCKS[scenario]
        artifacts = output / scenario
        artifacts.mkdir(exist_ok=True)
        with recorded(runs, scenario) as result, (artifacts / "web.log").open("w") as log:
            child = subprocess.Popen([sys.executable, "-m", "scripts.e2e_server", "--clock", clock,
                                      "--port", str(port), "--output", str(artifacts)], cwd=ROOT,
                                     stdout=log, stderr=log,
                                     env={**os.environ, "IIRP_GUEST_DB_PASSWORD": guest_password},
                                     start_new_session=True)
            try:
                for _ in range(180):
                    if child.poll() is not None:
                        raise RuntimeError(f"Browser web process exited; see {artifacts / 'web.log'}")
                    try:
                        with urlopen(f"http://127.0.0.1:{port}/health/ready", timeout=1) as response:
                            if response.status == 200:
                                break
                    except OSError:
                        pass
                    time.sleep(0.5)
                else:
                    raise RuntimeError("Browser web process did not become ready")
                run_clock(result, scenario, artifacts, options.playwright,
                          lambda command: browser(artifacts, command))
            finally:
                end_group(child)
    summarize(runs)


if __name__ == "__main__":
    native(sys.argv[1:])
