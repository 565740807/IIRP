"""The restore of long-term bars a truncated whole-range answer deleted, on isolated PG."""
from datetime import date, timedelta
from decimal import Decimal

import psycopg
from iirp.config import ROOT, settings
from iirp.db import session
from iirp.market import long_prices
from iirp.market.yahoo import digest
from iirp.models import LongPriceBar, LongPriceSeries
from sqlalchemy import delete, select
from sqlalchemy.engine import make_url

from tests.market.test_long_prices import FIRST, LAST, clock, response, series, target  # noqa: F401
from tests.market.test_market_lifecycle import (  # noqa: F401
    bar,
    clean_market,
    market_database,
)
from tests.market.test_market_lifecycle import (
    security_id as security_id,
)

SCRIPT = ROOT / "scripts/restore_long_bars.sql"


def run(text):
    """Every result set of a script, run as psql would run it."""
    url = make_url(settings().database_url)
    with psycopg.connect(host=url.host, port=url.port, user=url.username, password=url.password,
                         dbname=url.database, autocommit=True) as connection:
        cursor = connection.execute(text)
        results = []
        while True:
            results.append(cursor.fetchall() if cursor.description else None)
            if not cursor.nextset():
                return results


def export(*symbols):
    query = SCRIPT.read_text().replace(":'symbols'", "'" + ",".join(symbols) + "'")
    return run(query)[0][0][0]


def state(row_id):
    with session() as s:
        row = s.get(LongPriceSeries, row_id)
        bars = {bar.session_date: bar.close for bar in s.scalars(
            select(LongPriceBar).where(LongPriceBar.cache_id == row_id))}
        return bars, row.start_date, row.details, row.generation


def test_the_script_takes_the_long_term_price_lock():
    # The key long_prices.lock() takes: no fetch of a series runs while it is restored.
    assert "pg_advisory_xact_lock(%d)" % int(digest(["long_prices"])[:15], 16) in SCRIPT.read_text()


def test_restoring_adds_only_deleted_bars_and_a_second_run_changes_nothing(security_id):
    missing, accepted = date(2026, 8, 20), date(2026, 8, 21)
    with session() as s, s.begin():
        row = series(s, security_id)
        data = response()
        data["records"] = [item for item in data["records"] if item["date"] != str(accepted)]
        long_prices.persist(s, target(row), data)
        long_prices.persist(s, target(row), data)
        assert row.details["accepted_missing_dates"] == [str(accepted)]
        s.execute(delete(LongPriceBar).where(LongPriceBar.cache_id == row.id,
                                             LongPriceBar.session_date == missing))
        row.details = {**row.details, "missing_dates": [str(missing), str(accepted)]}
        row_id = row.id
    saved, _, before, _ = state(row_id)
    script = export("SYNTH")
    # What a whole-range answer holding the last bar only used to leave, and a later close.
    with session() as s, s.begin():
        row = s.get(LongPriceSeries, row_id)
        s.execute(delete(LongPriceBar).where(LongPriceBar.cache_id == row_id,
                                             LongPriceBar.session_date < LAST))
        s.get(LongPriceBar, (row_id, LAST)).close = Decimal("90")
        row.start_date, row.details = FIRST + timedelta(days=60), {
            **row.details, "records": 1, "first_bar": str(LAST), "missing_dates": [], "accepted_missing_dates": [],
            "invalid_dates": {str(LAST): "kept"}}
    generation = state(row_id)[3]
    results = run(script)
    bars, start, details, restored = state(row_id)
    assert bars == {**saved, LAST: Decimal("90")}
    assert start == FIRST and restored == generation + 1
    assert details["records"] == len(saved)
    assert (details["first_bar"], details["last_bar"]) == (str(min(saved)), str(LAST))
    # The session that had no bar stays a gap, accepted as before; later notes are kept.
    assert details["missing_dates"] == [str(missing), str(accepted)]
    assert details["accepted_missing_dates"] == [str(accepted)]
    assert details["invalid_dates"] == {str(LAST): "kept"}
    assert before["missing_dates"] == details["missing_dates"]
    rows = [item for result in results if result for item in result]
    assert ("SYNTH", len(saved), FIRST, LAST, FIRST, len(saved), restored) in rows
    assert run(script) and state(row_id) == (bars, start, details, restored)
