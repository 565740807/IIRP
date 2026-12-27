import threading
import time

import pytest
from iirp.db import engine
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401
from tests.truncate import truncate_all


def hold_lock(release, held):
    with engine().begin() as connection:
        connection.execute(text("LOCK TABLE job IN ACCESS SHARE MODE"))
        held.set()
        release.wait(20)


def test_truncate_waits_for_a_session_that_still_holds_a_lock():
    release, held = threading.Event(), threading.Event()
    thread = threading.Thread(target=hold_lock, args=(release, held))
    thread.start()
    try:
        assert held.wait(10)
        # The engine's own 0.5 s lock timeout is not changed: no waiting, no success.
        with pytest.raises(OperationalError):
            truncate_all(seconds=0)
        threading.Timer(1.5, release.set).start()
        started = time.monotonic()
        truncate_all()
        assert time.monotonic() - started >= 1.0
    finally:
        release.set()
        thread.join(10)
