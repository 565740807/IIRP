"""Reads of the splits and dividends of daily bars use the partial indexes of those bars.

A split is on about one bar in ten thousand and a dividend on about one in a hundred.
Reading them by key range and ``> $1`` visited every bar of the range once a statement
ran on a generic plan: a quarter of hundreds of stocks is thousands of table pages and
went past the 5 s statement timeout on a full database. Each reader here must plan an
index scan of ``ix_long_price_bar_splits`` or ``ix_long_price_bar_dividends`` and never
the primary key. Uses a disposable iirp_v1_test_* database with synthetic bars.
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from iirp.analysis.calendar import sessions
from iirp.db import session
from iirp.market import dividends
from iirp.market.long_prices import keep_dividends
from iirp.models import LongPriceBar, LongPriceSeries, Security
from iirp.supplement import gaps
from sqlalchemy import select, text

from tests.jobs.test_lifecycle import (  # noqa: F401
    clean_lifecycle,
    lifecycle_client,
    lifecycle_database,
)
from tests.plans import generic_plans

START, END = date(2023, 1, 3), date(2025, 12, 31)
SPLITS, DIVIDENDS = "ix_long_price_bar_splits", "ix_long_price_bar_dividends"


def seed(count=4):
    """Series of every session from 2023 to 2025, quarterly dividends, one split each."""
    days = sessions(START, END)
    with session() as s, s.begin():
        ids = []
        for number in range(count):
            security = Security(symbol=f"SYN{number}", name="Synthetic", instrument="EQUITY")
            s.add(security)
            s.flush()
            series = LongPriceSeries(symbol=security.symbol, security_id=security.id,
                                     retain_from=START, start_date=START, end_date=END,
                                     complete_through=END)
            s.add(series)
            s.flush()
            ids.append(series.id)
            for k, day in enumerate(days):
                s.add(LongPriceBar(cache_id=series.id, session_date=day, open=10, high=10,
                                   low=10, close=10, volume=1, status="VALID",
                                   dividends=Decimal("0.5") if k % 63 == 30 else 0,
                                   splits=Decimal(2) if k == 400 + number else 0))
        s.flush()
        s.execute(text("ANALYZE long_price_bar"))
    return ids


def assert_index(plans, index):
    for plan in plans:
        assert index in plan, plan
        assert "long_price_bar_pkey" not in plan and "Seq Scan" not in plan, plan


def test_split_and_dividend_reads_of_one_series_use_their_indexes():
    series_id = seed()[0]
    with session() as s:
        series = s.get(LongPriceSeries, series_id)
        assert_index(generic_plans(lambda: dividends.splits(s, series_id), "long_price_bar"),
                     SPLITS)
        assert_index(generic_plans(lambda: dividends.yahoo_dividends(s, series_id),
                                   "long_price_bar"), DIVIDENDS)
        assert_index(generic_plans(lambda: dividends.cash_dividends(
            s, series, date(2024, 1, 1), date(2024, 12, 31)), "long_price_bar"), DIVIDENDS)


def test_kept_dividends_read_only_the_dividend_bars_of_the_range():
    series_id = seed()[0]
    records = {day: {} for day in sessions(date(2024, 1, 2), date(2024, 12, 31))}
    with session() as s:
        row = SimpleNamespace(id=series_id, symbol="SYN0")
        assert_index(generic_plans(lambda: keep_dividends(s, row, records), "long_price_bar"),
                     DIVIDENDS)


def test_the_bars_are_vacuumed_after_a_small_share_changes():
    # The indexes skip the table only for pages a vacuum marked all-visible.
    with session() as s:
        options = s.scalar(text("SELECT reloptions FROM pg_class WHERE relname = 'long_price_bar'"))
    assert set(options) == {"autovacuum_vacuum_scale_factor=0.02",
                            "autovacuum_vacuum_insert_scale_factor=0.02"}


@pytest.mark.parametrize("group", [2, 50])
def test_dividend_gaps_read_a_group_of_series_per_statement(monkeypatch, group):
    ids = seed()
    monkeypatch.setattr(gaps, "GROUP", group)
    with session() as s:
        payments = {}
        plans = generic_plans(lambda: payments.update(gaps.saved_payments(s, ids)),
                              "long_price_bar")
        assert len(plans) == -(-len(ids) // group)
        assert_index(plans, DIVIDENDS)
        stored = s.execute(select(LongPriceBar.cache_id, LongPriceBar.session_date)
                           .where(LongPriceBar.dividends > 0)
                           .order_by(LongPriceBar.cache_id, LongPriceBar.session_date)).all()
    assert [(series_id, day) for series_id in sorted(payments)
            for day, _ in payments[series_id]] == [tuple(row) for row in stored]
