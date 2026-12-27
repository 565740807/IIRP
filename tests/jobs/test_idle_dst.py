"""Idle-window waits measure real time even if their endpoints have different offsets."""
from datetime import datetime, timezone

import pytest
from iirp.analysis.calendar import ET
from iirp.jobs import idle


@pytest.mark.parametrize("stamp", [
    datetime(2026, 11, 1, 1, 30, tzinfo=ET, fold=0),
    datetime(2026, 11, 1, 1, 30, tzinfo=ET, fold=1),
    datetime(2026, 3, 8, 1, 30, tzinfo=ET),
])
def test_wait_until_evening_uses_elapsed_seconds(monkeypatch, stamp):
    # Weekends normally stay open all day. Force a closed window to test the
    # duration independently from that calendar decision.
    monkeypatch.setattr(idle, "in_window", lambda at: False)
    config = {**idle.long_prices.config(), "idle_evening": "20:00"}
    monkeypatch.setattr(idle.long_prices, "config", lambda: config)
    evening = datetime(stamp.year, stamp.month, stamp.day, 20, tzinfo=ET)
    seconds = (evening.astimezone(timezone.utc) - stamp.astimezone(timezone.utc)).total_seconds()
    assert idle.until_window(stamp) == seconds
