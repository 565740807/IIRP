import logging
import re
from types import SimpleNamespace

from iirp.jobs import worker


def test_lines_carry_a_utc_timestamp_and_the_running_job(tmp_path):
    handler = worker.worker_log_handler(tmp_path)
    logger = logging.getLogger("iirp.test.worker_logging")
    logger.propagate = False
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    try:
        with worker.logged_job(SimpleNamespace(id="job-1", kind="fixture_check")):
            logger.info("inside")
        logger.info("outside")
        # The same job id does not leak into the next task of a pooled thread.
        assert worker.CURRENT_JOB.get() == "-"
    finally:
        logger.removeHandler(handler)
        handler.close()
    inside, outside = (tmp_path / "worker-events.log").read_text().splitlines()
    pattern = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ INFO iirp\.test\.worker_logging job=%s %s"
    assert re.fullmatch(pattern % ("job-1", "inside"), inside)
    assert re.fullmatch(pattern % ("-", "outside"), outside)


def test_timestamps_are_utc_whatever_the_local_zone(tmp_path):
    handler = worker.worker_log_handler(tmp_path)
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "message", None, None)
    record.created, record.job = 86400 * 365, "-"
    try:
        assert handler.format(record).startswith("1971-01-01T00:00:00Z INFO x job=- message")
    finally:
        handler.close()


def test_http_client_requests_are_not_logged_at_info(tmp_path):
    names = ("httpx", "httpcore")
    saved = {name: logging.getLogger(name).level for name in names}
    try:
        worker.quiet_http_clients()
        for name in names:
            assert not logging.getLogger(name).isEnabledFor(logging.INFO)
            assert logging.getLogger(name).isEnabledFor(logging.WARNING)
    finally:
        for name, level in saved.items():
            logging.getLogger(name).setLevel(level)


def test_the_log_keeps_more_history_than_before(tmp_path):
    handler = worker.worker_log_handler(tmp_path)
    try:
        assert handler.maxBytes * (handler.backupCount + 1) >= 60 * 1024**2
    finally:
        handler.close()
