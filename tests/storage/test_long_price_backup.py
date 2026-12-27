"""Backups keep long-term daily bars with their series; older backups restore without them."""
import json
from datetime import date

import pytest
from iirp.config import settings
from iirp.db import session
from iirp.market import long_prices
from iirp.models import LongPriceBar, LongPriceSeries, Security, WatchlistItem
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from tests.storage.test_maintenance_lifecycle import isolated as isolated

BARS = "SELECT session_date, open, high, low, close, volume, status FROM long_price_bar"


def saved_bars(backup):
    with session() as s, s.begin():
        security = Security(symbol="SYNTH", status="VERIFIED", instrument="EQUITY",
                            calendar="XNYS", currency="USD")
        s.add(security)
        s.flush()
        row = LongPriceSeries(symbol="SYNTH", security_id=security.id, retain_from=date(2026, 7, 1),
            start_date=date(2026, 7, 1), end_date=date(2026, 10, 9),
            complete_through=date(2026, 10, 9), details={"records": 2})
        s.add(row)
        s.flush()
        for day, close in ((date(2026, 10, 8), 99), (date(2026, 10, 9), 100)):
            s.add(LongPriceBar(cache_id=row.id, session_date=day, open=close, high=close,
                               low=close, close=close, volume=1000, status="VALID"))
    with backup.connection() as conn:
        return conn.execute(BARS + " ORDER BY session_date").fetchall()


def recorded(directory):
    return json.loads((directory / "manifest.json").read_text())["table_fingerprints"]


def test_backup_keeps_bars_and_restore_verifies_them(isolated):
    bars = saved_bars(isolated.backup)
    directory = isolated.backup.backup()
    assert recorded(directory)["long_price_bar"]["count"] == 2
    report = isolated.backup.restore_verify(directory, discard=False)
    with isolated.backup.connection(report["database"]) as conn:
        assert conn.execute(BARS + " ORDER BY session_date").fetchall() == bars
        assert (isolated.backup.table_fingerprints(conn)["long_price_bar"]
                == recorded(directory)["long_price_bar"])
        assert conn.execute("SELECT retain_from FROM long_price_series").fetchone() == (date(2026, 7, 1),)


def test_declared_tables_stay_structure_only_beside_the_bars(isolated, monkeypatch):
    saved_bars(isolated.backup)
    with session() as s, s.begin():
        s.add(WatchlistItem(ticker="SYNTH"))
    monkeypatch.setattr("iirp.extensions.provided",
                        lambda name: ("watchlist_item",) if name == "BACKUP_DATA_EXCLUDED" else ())
    directory = isolated.backup.backup()
    assert "watchlist_item" not in recorded(directory)
    report = isolated.backup.restore_verify(directory, discard=False)
    with isolated.backup.connection(report["database"]) as conn:
        assert conn.execute("SELECT count(*) FROM watchlist_item").fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM long_price_bar").fetchone() == (2,)


def older_backup(isolated, monkeypatch):
    """A backup from before the bars were kept: ``long_price_bar`` dumped as structure only."""
    with monkeypatch.context() as patch:
        patch.setattr(isolated.backup, "excluded_table_data", lambda: ("long_price_bar",))
        return isolated.backup.backup()


def test_older_backup_restores_without_bars_and_the_update_downloads_them(isolated, monkeypatch):
    saved_bars(isolated.backup)
    directory = older_backup(isolated, monkeypatch)
    assert "long_price_bar" not in recorded(directory)
    report = isolated.backup.restore_verify(directory, discard=False)
    with isolated.backup.connection(report["database"]) as conn:
        assert conn.execute("SELECT count(*) FROM long_price_bar").fetchone() == (0,)
        assert conn.execute("SELECT retain_from FROM long_price_series").fetchone() == (date(2026, 7, 1),)
    with session() as s:
        assert long_prices.has_bars(s, s.scalar(select(LongPriceSeries)))
    # The next daily update fetches the series, whole because it holds no bars.
    restored = create_engine(make_url(settings().database_url).set(database=report["database"]))
    try:
        with Session(restored) as s:
            row = s.scalar(select(LongPriceSeries))
            last = date(2026, 10, 12)
            assert "SYNTH" in long_prices.due(s, long_prices.daily_slot(last), last)
            assert not long_prices.has_bars(s, row)
    finally:
        restored.dispose()


@pytest.mark.parametrize("older", [False, True], ids=["bars kept", "older backup"])
def test_restore_check_rejects_changed_bars(isolated, monkeypatch, older):
    saved_bars(isolated.backup)
    directory = older_backup(isolated, monkeypatch) if older else isolated.backup.backup()
    original = isolated.backup.pg_command

    def changed(tool, database, *args, **options):
        original(tool, database, *args, **options)
        if tool == "pg_restore":
            with isolated.backup.connection(database) as conn:
                conn.execute(
                    "INSERT INTO long_price_bar (cache_id, session_date, open, high, low, close,"
                    " status) SELECT id, '2026-10-09', 100, 100, 100, 100, 'VALID'"
                    " FROM long_price_series"
                    if older else "UPDATE long_price_bar SET close = close + 1"
                    " WHERE session_date = '2026-10-08'")

    monkeypatch.setattr(isolated.backup, "pg_command", changed)
    with pytest.raises(ValueError, match="事实内容哈希"):
        isolated.backup.restore_verify(directory)
    assert recorded(directory) and json.loads(
        (directory / "manifest.json").read_text())["restore_verified_at"] is None
