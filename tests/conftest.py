import copy
import os
import sys
import uuid
from contextlib import suppress
from pathlib import Path

import psycopg
import pytest
from iirp.jobs import isolation
from psycopg import sql
from sqlalchemy import Engine, event
from sqlalchemy.engine import make_url

from tests.databases import TEMPLATE, drop_database, server_admin
from tests.module_state import FRESH, LONG_FILES

TEST_DATABASE = "iirp_v1_test_"
WORKER_DATABASE = pytest.StashKey()
# A statement's time limit in the tests, in milliseconds, in place of the 5 s of ``iirp.db``: on a
# busy machine a sound statement can take longer than that. Lock waits keep their limit, and a
# test of a limit sets its own.
STATEMENT_TIMEOUT = 60_000


@event.listens_for(Engine, "do_connect")
def patient_statements(_dialect, _record, _args, params):
    if options := params.get("options"):
        params["options"] = " ".join(
            f"statement_timeout={STATEMENT_TIMEOUT}" if part == "statement_timeout=5000" else part
            for part in options.split())


def pytest_configure(config):
    """A parallel worker (pytest-xdist) gets its own runtime directory and base database,
    ``<database>_<worker>`` on the same temporary server; module databases are made from that
    URL as in a single process. Only an ``iirp_v1_test_*`` base database is accepted. The process
    that starts the workers names the run's template database for them (``tests/databases.py``)."""
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if not worker:
        os.environ[TEMPLATE] = f"{TEST_DATABASE}template_{uuid.uuid4().hex[:10]}"
        return
    if os.environ.get("IIRP_RUNTIME_DIR"):
        os.environ["IIRP_RUNTIME_DIR"] = str(Path(os.environ["IIRP_RUNTIME_DIR"]) / worker)
    if os.environ.get("IIRP_DATABASE_URL"):
        url = make_url(os.environ["IIRP_DATABASE_URL"])
        if not (url.database or "").startswith(TEST_DATABASE):
            raise pytest.UsageError("Parallel tests need an iirp_v1_test_* database")
        name = f"{url.database}_{worker}"
        with server_admin(url) as admin:
            drop_database(admin, name)
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        os.environ["IIRP_DATABASE_URL"] = url.set(database=name).render_as_string(
            hide_password=False)
        config.stash[WORKER_DATABASE] = url.set(database=name)
    from iirp.config import settings
    from iirp.db import engine

    settings.cache_clear()
    engine.cache_clear()


def pytest_unconfigure(config):
    url = config.stash.get(WORKER_DATABASE, None)
    if url is not None:
        with server_admin(url) as admin:
            drop_database(admin, url.database)
    elif not os.environ.get("PYTEST_XDIST_WORKER") and os.environ.get("IIRP_DATABASE_URL"):
        with suppress(psycopg.OperationalError), server_admin(
                make_url(os.environ["IIRP_DATABASE_URL"])) as admin:
            for name in (os.environ[TEMPLATE], os.environ[TEMPLATE] + "_new"):
                drop_database(admin, name)


# Consecutive tests of one file that a parallel worker takes at a time.
CHUNK_TESTS = 12


def chunks(nodeids):
    """``test → unit of work`` for the parallel workers. A file is taken in chunks of consecutive
    tests, each with a module database of its own (a copy of the template, about 0.1 s), so a long
    file does not keep one worker busy after the others have finished. Tests of an
    ``xdist_group`` (``...@group``) share server-wide state and stay one unit."""
    units, taken = {}, {}
    for nodeid in nodeids:
        if nodeid.rfind("@") > nodeid.rfind("]"):  # as xdist adds it, not a parameter's "@"
            units[nodeid] = nodeid.rsplit("@", 1)[1]
            continue
        file = nodeid.split("::", 1)[0]
        taken[file] = taken.get(file, -1) + 1
        units[nodeid] = f"{file}#{taken[file] // LONG_FILES.get(file, CHUNK_TESTS)}"
    return units


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_make_scheduler(config, log):
    """Workers take ``chunks`` of files; each ``xdist_group`` (``--dist loadgroup``), such as the
    files using the guest database role, runs one after another on one worker."""
    from xdist.scheduler import LoadGroupScheduling

    class ChunkScheduling(LoadGroupScheduling):
        units = None
        ordered = False

        def _split_scope(self, nodeid):
            if self.units is None:
                self.units = chunks(self.collection)
            return self.units[nodeid]

        def _assign_work_unit(self, node):
            if not self.ordered:
                self.ordered = True
                for unit in reversed(list(self.workqueue)):
                    if unit.split("#")[0] in LONG_FILES:
                        self.workqueue.move_to_end(unit, last=False)
            super()._assign_work_unit(node)

    return ChunkScheduling(config, log)


@pytest.fixture(autouse=True)
def fresh_module_state():
    """Throttles and caches start as in a new process (``tests/module_state.py``)."""
    for module, name, value in FRESH:
        if module in sys.modules:
            setattr(sys.modules[module], name, copy.deepcopy(value))


@pytest.fixture(autouse=True)
def fresh_step_backoff():
    """A step that failed in one test must not be skipped by the next one."""
    isolation.reset()
    yield
    isolation.reset()


@pytest.fixture(autouse=True)
def no_configured_series(request, monkeypatch):
    """Series optional features keep come from their configuration (``RETAINED_SERIES``), not
    from a test's data; they stay out of every test not marked ``kept_series``."""
    if request.node.get_closest_marker("kept_series"):
        return
    from iirp import extensions

    installed = extensions.provided
    monkeypatch.setattr(extensions, "provided",
                        lambda name: () if name == "RETAINED_SERIES" else installed(name))
