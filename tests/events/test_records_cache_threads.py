"""The kept local records stay consistent when several threads read them at once.

Web requests and worker threads call ``local_records`` concurrently; the bounded cache drops its
oldest ticker while others add theirs. Uses no database: the stored rows' keys come from a
stand-in session and the records from a stand-in read.
"""
import sys
import threading
from datetime import datetime, timezone

from iirp.events import verify

FETCHED = datetime(2024, 8, 1, tzinfo=timezone.utc)


class Stored:
    """A session whose only query is the ticker's stored rows' keys: one sec_page row."""

    def execute(self, _statement):
        return [("sec_page", "recent", "hash", FETCHED)]


def test_threads_reading_many_tickers_at_once_all_get_their_records(monkeypatch):
    monkeypatch.setattr(verify, "_read_records",
                        lambda s, symbol: {"start": "2024-01-02", "end": "2024-08-01",
                                           "records": [{"ticker": symbol}]})
    # Every call drops the oldest ticker, the step that two threads could do at once.
    monkeypatch.setattr(verify, "RECORDS_KEPT", 1)
    failures, wrong = [], []

    def reader(offset):
        for i in range(3000):
            symbol = f"T{(offset + i) % 40}"
            try:
                found = verify.local_records(Stored(), symbol)
            except Exception as exc:  # noqa: BLE001 - every failure is what the test counts
                failures.append(type(exc).__name__)
                continue
            if found["records"] != [{"ticker": symbol}]:
                wrong.append(symbol)

    interval = sys.getswitchinterval()
    # Switch threads as often as possible, so the threads meet inside the cache's steps.
    sys.setswitchinterval(1e-6)
    try:
        threads = [threading.Thread(target=reader, args=(offset,)) for offset in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    finally:
        sys.setswitchinterval(interval)
    assert failures == [] and wrong == []
    assert len(verify._records) <= 1
