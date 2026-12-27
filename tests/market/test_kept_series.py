"""Series installed features keep long-term (``RETAINED_SERIES``): their own start, any
instrument, NYSE sessions only, and their own exchange's holidays."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from iirp.analysis import calendar
from iirp.db import session
from iirp.extensions import KeptSeries
from iirp.jobs.batches import _create, defaults
from iirp.market import long_prices
from iirp.models import (
    Job,
    LongPriceBar,
    LongPriceSeries,
    Preferences,
    RequestScope,
    Security,
    WatchlistItem,
)
from sqlalchemy import func, select

from tests.market.test_long_prices import LAST, clock, no_etfs  # noqa: F401
from tests.market.test_market_lifecycle import (  # noqa: F401
    bar,
    clean_market,
    market_database,
)


@pytest.fixture
def kept(monkeypatch):
    """The series installed features keep, replaced by each test's own list."""
    import iirp.extensions as extensions

    installed, found = extensions.provided, []
    monkeypatch.setattr(extensions, "provided", lambda name: (lambda s: found,)
                        if name == "RETAINED_SERIES" else installed(name))
    no_etfs(monkeypatch)
    return found


def market(s, symbol, status="NEEDS_REVIEW"):
    """A code the source named but never verifies as a US stock (an index, a coin, a currency)."""
    security = Security(symbol=symbol, name=symbol, instrument="INDEX", currency="USD",
                        status=status, metadata_json={})
    s.add(security)
    s.flush()
    return security


def opened(s, symbol, start):
    row = LongPriceSeries(symbol=symbol, security_id=market(s, symbol).id, retain_from=start)
    s.add(row)
    s.flush()
    return row


def fetch(row, start, end=LAST):
    return SimpleNamespace(target={"series_id": row.id, "security_id": row.security_id,
        "generation": row.generation, "start_date": str(start), "end_date": str(end), "full": True})


def answer(days):
    return {"provider": "synthetic", "records": [bar(str(day)) for day in days]}


def saved(s, row):
    return set(s.scalars(select(LongPriceBar.session_date).where(LongPriceBar.cache_id == row.id)))


def series(s):
    return {row.symbol: row for row in s.scalars(select(LongPriceSeries))}


def test_without_a_feature_the_start_and_the_kept_codes_are_unchanged(kept):
    with session() as s, s.begin():
        defaults(s)
        market(s, "^SYN")
        s.add(WatchlistItem(ticker="^SYN"))
        s.flush()
        long_prices.reconcile(s)
        assert long_prices.kept_series(s) == {}
        assert long_prices.retained_start(None) == long_prices.history_start()
        # An index the source does not verify as a stock gets no series, as before.
        assert "^SYN" not in series(s)


def test_a_kept_series_starts_at_its_own_year_whatever_the_instrument(kept):
    kept += [KeptSeries("^SYN", 1990), KeptSeries("DX-Y.NYB", 1971)]
    with session() as s, s.begin():
        defaults(s)
        market(s, "^SYN")
        long_prices.reconcile(s)
        rows = series(s)
        assert rows["^SYN"].active and rows["^SYN"].retain_from == date(1990, 1, 1)
        assert rows["^SYN"].details == {long_prices.WATCHED: True}
        # The source's code is kept as written ("." is not read as "-").
        assert rows["DX-Y.NYB"].retain_from == date(1971, 1, 1)
        # A deletion frontier the user chose still applies to every series.
        saved = s.get(Preferences, 1) or Preferences(id=1)
        saved.values = {"long_prices": {"retain_from": "2020-01-01"}}
        s.add(saved)
        s.flush()
        long_prices.reconcile(s)
        assert rows["^SYN"].retain_from == date(2020, 1, 1)
        s.get(Preferences, 1).values = {}
        long_prices.reconcile(s)
        assert rows["^SYN"].retain_from == date(1990, 1, 1) and rows["^SYN"].needs_full
        # Kept by nothing (the feature removed): stopped at once, trimmed to the configured start.
        kept.clear()
        long_prices.reconcile(s)
        assert not rows["^SYN"].active
        assert rows["^SYN"].retain_from == long_prices.history_start()


def test_a_code_named_twice_keeps_its_earliest_year_in_one_series(kept):
    kept += [KeptSeries("^SYN", 1990), KeptSeries("^SYN", 1980, "XTKS"), KeptSeries(" ^SYN", 2000)]
    with session() as s, s.begin():
        defaults(s)
        market(s, "^SYN")
        s.add(WatchlistItem(ticker="^SYN"))
        s.flush()
        assert long_prices.kept_series(s) == {"^SYN": (date(1980, 1, 1), "XTKS")}
        long_prices.reconcile(s)
        assert series(s)["^SYN"].retain_from == date(1980, 1, 1)


def test_a_kept_series_is_fetched_whatever_its_instrument(kept):
    kept.append(KeptSeries("^SYN", 1990))
    with session() as s, s.begin():
        defaults(s)
        row = opened(s, "^SYN", date(1990, 1, 1))
        other = opened(s, "^OTHER", date(1990, 1, 1))
        batch, _ = _create(s, {"kind": "market_history", "request_id": "kept", "tickers": ["^SYN", "^OTHER"],
            "long_prices": True, "start_date": "1990-01-01", "end_date": str(LAST)},
            trigger="automatic", policy_key="market")
        scopes = {scope.security_id: scope for scope in s.scalars(
            select(RequestScope).where(RequestScope.batch_id == batch.id))}
        long_prices.plan_scope(s, scopes[row.security_id], batch, [2])
        job = s.get(Job, scopes[row.security_id].checkpoint["job_id"])
        assert job.kind == "market_long_history" and job.target["start_date"] == "1990-01-01"
        # A code no feature keeps still waits for a verified identity.
        long_prices.plan_scope(s, scopes[other.security_id], batch, [2])
        assert scopes[other.security_id].status == "PARTIAL"


def test_a_start_before_the_source_s_first_bar_saves_all_it_has(kept):
    kept.append(KeptSeries("^SYN", 1920))
    first = date(1990, 1, 2)
    days = calendar.sessions(first, LAST)
    # More bars than one statement can carry (ten parameters each, at most 65,535).
    assert len(days) * 10 > 65535
    with session() as s, s.begin():
        row = opened(s, "^SYN", date(1920, 1, 1))
        result = long_prices.persist(s, fetch(row, date(1920, 1, 1)), answer(days))
        assert result["cached"] and result["records"] == len(days)
        assert saved(s, row) == set(days)
        # The years before the first bar are not gaps.
        assert row.details["missing_dates"] == [] and row.complete_through == LAST
        assert row.details["first_bar"] == str(first)
        # The same whole history fetched again replaces it, not taken as truncated.
        assert long_prices.persist(s, fetch(row, date(1920, 1, 1)), answer(days))["cached"]
        assert len(saved(s, row)) == len(days)


def test_only_nyse_sessions_are_kept_and_the_own_exchange_holidays_are_no_gaps(kept):
    kept += [KeptSeries("^COIN", 2014), KeptSeries("^TOKYO", 1965, "XTKS"), KeptSeries("^PLAIN", 1965)]
    start = date(2026, 9, 1)
    every_day = [start + timedelta(days=n) for n in range((LAST - start).days + 1)]
    tokyo = sorted(set(calendar.sessions(start, LAST)) - calendar.closed_sessions(start, LAST, "XTKS"))
    with session() as s, s.begin():
        # A coin trades every day: weekend and NYSE-holiday (Labor Day) bars are not kept.
        coin = opened(s, "^COIN", start)
        assert long_prices.persist(s, fetch(coin, start), answer(every_day))["cached"]
        assert saved(s, coin) == set(calendar.sessions(start, LAST))
        assert date(2026, 9, 7) not in saved(s, coin) and date(2026, 9, 5) not in saved(s, coin)
        # Tokyo's holidays on NYSE sessions (Respect for the Aged Day) hold no bar to expect.
        closed = calendar.closed_sessions(start, LAST, "XTKS")
        assert date(2026, 9, 21) in closed
        own = opened(s, "^TOKYO", start)
        result = long_prices.persist(s, fetch(own, start), answer(tokyo))
        assert result["cached"] and own.details["missing_dates"] == [] and own.complete_through == LAST
        # Without its own calendar the same answer lacks those sessions.
        plain = opened(s, "^PLAIN", start)
        assert not long_prices.persist(s, fetch(plain, start), answer(tokyo))["cached"]
        assert plain.details["missing_dates"] == sorted(map(str, closed))


def test_a_kept_series_first_download_waits_for_the_idle_window(kept):
    kept += [KeptSeries("^SYN", 1990), KeptSeries("^WATCHED", 1990)]
    evening = datetime(2026, 10, 8, 18, tzinfo=calendar.ET)
    night = datetime(2026, 10, 8, 22, tzinfo=calendar.ET)
    last = date(2026, 10, 8)
    with session() as s, s.begin():
        defaults(s)
        market(s, "^SYN")
        market(s, "^WATCHED")
        s.add(WatchlistItem(ticker="^WATCHED"))
        s.flush()
        long_prices.reconcile(s)

        def due(stamp, **options):
            return [code for code in long_prices.due(s, stamp, last, **options)
                    if code in {"^SYN", "^WATCHED"}]

        # A watched code is downloaded at once; the rest waits for the idle window.
        assert due(evening) == ["^WATCHED"] and due(evening, daily=False) == ["^WATCHED"]
        first = set()
        assert due(night, first=first) == ["^SYN", "^WATCHED"]
        assert first == {"^SYN"}


def test_closed_sessions_stay_within_the_other_calendar_s_bounds():
    # The Tokyo calendar starts in 1997: earlier NYSE sessions are not known closed there.
    assert calendar.closed_sessions(date(1990, 1, 1), date(1996, 12, 31), "XTKS") == set()
    assert date(1997, 1, 15) in calendar.closed_sessions(date(1990, 1, 1), date(1997, 1, 31), "XTKS")
    # The Shanghai calendar ends with 2026: later sessions are not known closed either.
    assert calendar.closed_sessions(date(2027, 1, 1), date(2027, 3, 31), "XSHG") == set()


def test_an_analysis_copy_holds_the_configured_years_unless_earlier_ones_are_needed(kept):
    from iirp.models import PriceCacheBar

    kept.append(KeptSeries("^SYN", 1990))
    days = calendar.sessions(date(1990, 1, 2), LAST)
    with session() as s, s.begin():
        row = opened(s, "^SYN", date(1990, 1, 1))
        long_prices.persist(s, fetch(row, date(1990, 1, 1)), answer(days))

        def copied(cache):
            return s.scalar(select(func.count()).select_from(PriceCacheBar)
                            .where(PriceCacheBar.cache_id == cache.id))

        # A request within the configured years copies those years only, as before.
        recent = long_prices.materialize(s, row, date(2020, 3, 2))
        assert recent.start_date == long_prices.history_start()
        assert copied(recent) == len([day for day in days if day >= long_prices.history_start()])
        assert long_prices.materialize(s, row, date(2024, 6, 3)).id == recent.id
        # An earlier need copies from a month before it, and later needs reuse that copy.
        older = long_prices.materialize(s, row, date(2000, 3, 1))
        assert older.id != recent.id and older.start_date == date(2000, 1, 30)
        assert long_prices.materialize(s, row, date(2020, 3, 2)).id == older.id
