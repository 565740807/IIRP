"""Module-level state in ``backend/iirp`` and how tests treat it.

Every test starts with the throttles and caches in ``FRESH`` as a new process has them
(``tests/conftest.py``), so its result does not depend on which tests the same process ran
before it: the whole suite in one process, a part of it in each parallel worker, or one file
alone. ``KEPT`` names the rest, with why a test never depends on what an earlier one left.
``tests/test_module_state.py`` keeps both lists complete.

A package that a checkout may leave out (an optional feature, or a package installed with one)
lists its own state in ``tests/<package>/module_state.py``, with ``FRESH`` and ``KEPT`` of the
same form; the lists here add those of every package present. This file names only the
packages every checkout has.

``LONG_FILES``, listed the same way, has the test files whose tests take many seconds each.
"""

import importlib
from pathlib import Path

# (module, attribute, value at import): throttles of the scheduling rounds and process caches.
CORE_FRESH = (
    ("iirp.analysis.calendar_events", "_memory", {}),
    ("iirp.analysis.seasonal_defaults", "_looked", 0.0),
    ("iirp.events.verify", "_records", {}),
    ("iirp.guest.cleanup", "_last_run", None),
    ("iirp.jobs.idle", "_fallback", None),
    ("iirp.market.stock_quotes", "_crumb", None),
    ("iirp.market.tiingo_latest", "_nothing", {}),
    ("iirp.overview_snapshots", "_last_check", 0.0),
    ("iirp.page_snapshots", "_last_check", 0.0),
    ("iirp.sec.contact", "_cached", (0.0, None)),
    ("iirp.storage.maintenance", "_LAST_LOG_ROTATION", 0.0),
)

CORE_KEPT = {
    # The process's own name in pg_stat_activity, set once by the worker or web start.
    ("iirp.db", "_process_label"),
    # Jobs running in this process; each returns its count when it ends.
    ("iirp.jobs.job_memory", "_running"),
    # Set only in the separate operations child process.
    ("iirp.jobs.operations", "_SERVING"),
    ("iirp.jobs.operations", "_SEC_CLIENT"),
    # Set by the signal handler that only a worker process installs.
    ("iirp.jobs.worker", "STOP"),
    # The built frontend's entry script, read again whenever the manifest changes.
    ("iirp.api.app", "_build"),
}


# Test file → how many of its tests a parallel worker takes at a time, instead of the usual chunk
# (``tests/conftest.py``). These start first: taken last, one of them would keep a single worker
# busy after the others have finished.
CORE_LONG_FILES = {"tests/storage/test_maintenance_lifecycle.py": 3}


def package_lists():
    """``package name → its module_state module`` for each ``tests/<package>/module_state.py``."""
    return {
        path.parent.name: importlib.import_module(f"tests.{path.parent.name}.module_state")
        for path in sorted(Path(__file__).parent.glob("*/module_state.py"))
    }


FRESH = CORE_FRESH + tuple(
    entry for lists in package_lists().values() for entry in getattr(lists, "FRESH", ()))
KEPT = CORE_KEPT.union(*(getattr(lists, "KEPT", set()) for lists in package_lists().values()))
LONG_FILES = CORE_LONG_FILES | {
    file: tests for lists in package_lists().values()
    for file, tests in getattr(lists, "LONG_FILES", {}).items()}
