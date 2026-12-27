"""Update now (one stock, all long-term series), the daily update as backstop, and the session candle.

A fake Yahoo runner answers every fetch the worker makes and counts them, so each
test states exactly which source requests a step costs.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from freezegun import freeze_time
from iirp.analysis.calendar import ET, sessions
from iirp.analysis.sectors import stock_today
from iirp.db import session
from iirp.jobs.handlers import execute_business
from iirp.jobs.planner import plan_tick
from iirp.jobs.queue import SOURCE_LANES, claim
from iirp.market import long_prices, refresh, today
from iirp.market.cache import current_cache, display_cache, display_caches, price_bars
from iirp.models import (
    Batch,
    CollectionStrategy,
    IndexConstituent,
    Issuer,
    Job,
    LongPriceBar,
    LongPriceSeries,
    MarketQuote,
    PriceCache,
    PriceCacheBar,
    SourceBudget,
    now,
)
from sqlalchemy import func, select

from tests.market.test_market_lifecycle import (  # noqa: F401
    clean_market,
    market_database,
)
from tests.market.test_market_lifecycle import (
    security_id as security_id,
)

MARKET = set(SOURCE_LANES[1])


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from iirp.api.app import app
    # Response models are prepared with real date types before tests freeze the clock.
    app.openapi()
    return TestClient(app, headers={"X-IIRP-Client": "web"})
FIRST = date(2026, 8, 3)


def et(day, hour, minute=0):
    return datetime(2026, 10, day, hour, minute, tzinfo=ET).astimezone(timezone.utc)


INTRADAY = et(14, 14, 32)       # Wednesday 2026-10-14, in the session
SETTLING = et(14, 16, 2)        # after the close, before the session's daily bar is final
# After the close once the bar is final (close_settle_minutes), before the 17:30 daily update.
AFTER_CLOSE = long_prices.settle_time(date(2026, 10, 14)) + timedelta(minutes=5)
AFTER_SLOT = et(14, 17, 45)     # after the daily update time


def close_of(day, revision=Decimal(0)):
    return Decimal(100) + day.toordinal() % 10 + revision


class FakeYahoo:
    """Answers the worker's Yahoo fetches with deterministic bars and quotes, and counts them."""

    def __init__(self):
        self.calls = []
        self.revision = Decimal(0)
        self.day_fields = True

    def bars(self, start, end):
        stamp = now().astimezone(ET)
        days = sessions(start, end)
        # Yahoo also returns the session still in progress; only completed ones may be saved.
        return [{"date": day.isoformat(), "open": str(close_of(day, self.revision) - 1),
                 "high": str(close_of(day, self.revision) + 2), "low": str(close_of(day, self.revision) - 2),
                 "close": str(close_of(day, self.revision)), "adj_close": str(close_of(day, self.revision)),
                 "volume": "1000", "dividends": "0", "splits": "0"}
                for day in days if day <= stamp.date()]

    def run(self, kind, target, checkpoint=lambda: True):
        self.calls.append((kind, target.get("symbol") or ",".join(target.get("symbols", []))))
        stamp = now()
        if kind in ("market_history", "market_long_history"):
            data = {"provider": "yfinance", "symbol": target["symbol"], "metadata": {},
                    "records": self.bars(date.fromisoformat(target["start_date"]), date.fromisoformat(target["end_date"])),
                    "fetched_at": stamp.isoformat()}
        elif kind == "market_stock_quotes":
            data = {"provider": "yahoo", "symbols": target["symbols"], "fetched_at": stamp.isoformat(), "quotes": [
                {"symbol": symbol, "regularMarketPrice": 108.5, "regularMarketTime": stamp.timestamp() - 60,
                 "regularMarketPreviousClose": 107, "currency": "USD",
                 **({"regularMarketOpen": 107.5, "regularMarketDayHigh": 109, "regularMarketDayLow": 106.75}
                    if self.day_fields else {})}
                for symbol in target["symbols"]]}
        else:
            raise AssertionError(f"unexpected source request {kind}")
        return {"ok": True, "data": data}

    def requests(self, kind=None):
        return [call for call in self.calls if kind is None or call[0] == kind]


def work(fake):
    """Plan and run every queued market job, the way the worker's single Yahoo lane does."""
    for _ in range(50):
        plan_tick()
        job = claim(MARKET)
        if job is None:
            break
        execute_business(job, runner=fake)
    plan_tick()


def populate(security_id, through, fetched_at):
    """A long-term series of SYNTH holding sessions through ``through``, fetched at ``fetched_at``."""
    fake = FakeYahoo()
    with freeze_time(fetched_at):
        with session() as s, s.begin():
            row = LongPriceSeries(symbol="SYNTH", security_id=security_id, retain_from=FIRST)
            s.add(row)
            s.flush()
            target = SimpleNamespace(target={"series_id": row.id, "security_id": security_id,
                "generation": row.generation, "start_date": str(FIRST), "end_date": str(through), "full": True})
            long_prices.persist(s, target, {"provider": "yfinance", "records": fake.bars(FIRST, through)})
            assert row.complete_through == through
            return row.id


def bars_of(series_id):
    with session() as s:
        return {bar.session_date: (bar.open, bar.high, bar.low, bar.close) for bar in
                s.scalars(select(LongPriceBar).where(LongPriceBar.cache_id == series_id))}


def series_row(series_id):
    with session() as s:
        return s.get(LongPriceSeries, series_id)


def request(symbol="SYNTH", start=None):
    with session() as s, s.begin():
        return refresh.request_stock(s, symbol, start)


def state(symbol="SYNTH"):
    with session() as s:
        return refresh.stock_state(s, symbol)


@pytest.fixture(autouse=True)
def market_on(monkeypatch):
    # Only SYNTH is kept long-term here, not the index members and sector ETFs.
    monkeypatch.setattr(long_prices, "reconcile", lambda s: None)
    with session() as s, s.begin():
        from iirp.jobs.batches import defaults
        defaults(s)
        s.get(CollectionStrategy, "market").enabled = True


def test_long_term_stock_after_the_close_fetches_recent_sessions_and_quote_once(security_id):
    series_id = populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    fake = FakeYahoo()
    with freeze_time(AFTER_CLOSE):
        first = request()
        assert first["accepted"] and first["status"] == "queued" and first["cooldown_until"]
        work(fake)
        done = state()
    # History and quote requests are independent and may be claimed in either order.
    assert sorted(kind for kind, _ in fake.calls) == ["market_long_history", "market_stock_quotes"]
    history = next(call for call in fake.calls if call[0] == "market_long_history")
    assert history[1] == "SYNTH"
    row = series_row(series_id)
    assert row.complete_through == date(2026, 10, 14) and row.fetched_at == AFTER_CLOSE
    assert done["status"] == "done" and done["bars"] == "long" and done["complete_through"] == "2026-10-14"
    with session() as s:
        job = s.scalar(select(Job).where(Job.kind == "market_long_history"))
        # Only the configured recent sessions, never the whole retained range.
        assert job.target["full"] is False
        assert len(sessions(date.fromisoformat(job.target["start_date"]), date(2026, 10, 14))) == 10
        quote = s.get(MarketQuote, "SYNTH")
        assert quote.data["day_open"] == "107.5" and quote.data["day_high"] == "109"


def test_long_term_stock_before_its_closing_bar_is_final_needs_only_its_quote(security_id):
    series_id = populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    before = bars_of(series_id)
    fake = FakeYahoo()
    with freeze_time(SETTLING):
        request()
        work(fake)
        result = state()
    # The source may still revise the session's bar: it is saved from the settle time on.
    assert fake.calls == [("market_stock_quotes", "SYNTH")]
    assert result["status"] == "done" and result["bars"] == "current"
    assert result["complete_through"] == "2026-10-13" and bars_of(series_id) == before


def test_long_term_stock_in_the_session_needs_only_its_quote(security_id):
    series_id = populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    before = bars_of(series_id)
    fake = FakeYahoo()
    with freeze_time(INTRADAY):
        request()
        work(fake)
        result = state()
    # The previous session was saved after the daily time: nothing newer can be saved yet.
    assert fake.calls == [("market_stock_quotes", "SYNTH")]
    assert result["status"] == "done" and result["bars"] == "current"
    assert bars_of(series_id) == before


def test_cached_stock_fetches_its_whole_range_again_regardless_of_the_24_hour_cache(
        security_id, client):
    fake = FakeYahoo()
    with freeze_time(et(13, 15, 0)):
        with session() as s, s.begin():
            from iirp.market.cache import persist_prices
            job = SimpleNamespace(target={"security_id": security_id, "start_date": "2026-03-02", "end_date": "2026-10-13"})
            persist_prices(s, job, {"provider": "yfinance", "records": fake.bars(date(2026, 3, 2), date(2026, 10, 13))})
            old = current_cache(s, security_id)
            assert old.complete_through == date(2026, 10, 12) and old.expires_at > INTRADAY
        assert chart_source(client) == (False, True)
    with freeze_time(INTRADAY):
        request()
        work(fake)
        with session() as s:
            cache = current_cache(s, security_id)
            assert isinstance(cache, PriceCache)
            # The same first day, now complete through the previous session, fetched now.
            assert cache.start_date <= date(2026, 3, 2) and cache.complete_through == date(2026, 10, 13)
            assert cache.fetched_at == INTRADAY
            # Today's partial bar from the source is pending, not a completed daily bar.
            bars, _ = price_bars(s, security_id, cache.id)
            assert {bar["date"]: bar["status"] for bar in bars}.get("2026-10-14") != "VALID"
        assert state()["bars"] == "cache"
    # The history and quote tasks are independent and may be claimed in either order.
    assert sorted(kind for kind, _ in fake.calls) == ["market_history", "market_stock_quotes"]


def test_cooldown_blocks_a_second_request_for_the_same_stock(security_id):
    populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    with freeze_time(INTRADAY) as clock:
        assert request()["accepted"]
        clock.tick(timedelta(seconds=60))
        again = request()
        assert again["accepted"] is False and again["cooldown_until"] == (INTRADAY + timedelta(seconds=120)).isoformat()
        with session() as s:
            assert s.scalar(select(func.count()).select_from(Batch)) == 1
        # Another stock has its own cooldown.
        assert request("OTHER")["accepted"]
        clock.tick(timedelta(seconds=61))
        assert request()["accepted"]
        with session() as s:
            assert s.scalar(select(func.count()).select_from(Batch)) == 3
    with pytest.raises(Exception):
        request("bad symbol!")


def test_a_request_is_claimed_before_background_backfill_and_daily_updates(security_id):
    populate(security_id, date(2026, 10, 12), et(12, 17, 40))
    with freeze_time(AFTER_SLOT):
        with session() as s, s.begin():
            long_prices.schedule(s)
            daily = s.scalar(select(Batch).where(Batch.params["long_prices"].astext == "true"))
            assert daily is not None
        plan_tick()
        with session() as s:
            assert s.scalar(select(Job.priority).where(Job.kind == "market_long_history")) == 60
        request("ZZZ")
        plan_tick()
        first = claim(MARKET)
    # The manual request (its identity check first) wins the single Yahoo lane.
    assert first.kind == "market_identity" and first.target["symbol"] == "ZZZ"


def test_requests_keep_the_yahoo_lane_and_its_cooldown(security_id):
    populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    with freeze_time(AFTER_CLOSE):
        request()
        plan_tick()
        with session() as s, s.begin():
            kinds = set(s.scalars(select(Job.kind)))
            assert kinds and kinds <= MARKET
            s.merge(SourceBudget(provider="yfinance", next_allowed_at=now() + timedelta(seconds=90), failures=1))
        # A source cooldown holds manual requests too; nothing runs beside the single lane.
        assert claim(MARKET) is None


def test_update_all_queues_once_and_saves_only_completed_sessions_in_the_session(security_id):
    series_id = populate(security_id, date(2026, 10, 12), et(12, 17, 40))
    fake = FakeYahoo()
    with freeze_time(INTRADAY):
        with session() as s, s.begin():
            first = refresh.request_all(s)
        assert first["accepted"] and first["status"] == "running" and first["session_open"]
        assert first["last_session"] == "2026-10-13" and first["total"] == 1
        with session() as s, s.begin():
            again = refresh.request_all(s)
            assert again["accepted"] is False and again["batch_id"] == first["batch_id"]
            assert s.scalar(select(func.count()).select_from(Batch)) == 1
            batch = s.get(Batch, first["batch_id"])
            assert batch.params["end_date"] == "2026-10-13" and batch.params["refresh"] == "all"
        work(fake)
        with session() as s:
            after = refresh.all_state(s)
    assert fake.calls == [("market_long_history", "SYNTH")]
    assert series_row(series_id).complete_through == date(2026, 10, 13)
    assert date(2026, 10, 14) not in bars_of(series_id)
    assert after["status"] == "done" and after["due"] == 0 and after["origin"] == "manual"


def test_update_all_while_the_daily_update_runs_returns_its_progress(security_id):
    populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    with freeze_time(et(15, 17, 31)):
        with session() as s, s.begin():
            long_prices.schedule(s)
        with session() as s, s.begin():
            result = refresh.request_all(s)
            assert result["accepted"] is False and result["origin"] == "daily" and result["status"] == "running"
            assert s.scalar(select(func.count()).select_from(Batch)) == 1


def test_update_all_before_the_daily_update_estimates_its_time(security_id):
    populate(security_id, date(2026, 10, 12), et(12, 17, 40))
    with freeze_time(INTRADAY), session() as s:
        result = refresh.all_state(s)
    assert result["status"] == "idle" and result["due"] == 1
    assert result["estimate_seconds"] == round(result["seconds_per_symbol"]) and result["session_open"]


def test_manual_and_daily_updates_on_one_day_agree_and_do_not_repeat_requests(security_id):
    series_id = populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    fake = FakeYahoo()
    with freeze_time(AFTER_CLOSE):
        request()
        work(fake)
    manual = bars_of(series_id)
    assert date(2026, 10, 14) in manual
    # 17:31: bars fetched right after the close are checked once more by the daily update.
    with freeze_time(et(14, 17, 31)):
        with session() as s, s.begin():
            long_prices.schedule(s)
        work(fake)
    kinds = [kind for kind, _ in fake.calls]
    # The first round's history and quote tasks may be claimed in either order.
    assert sorted(kinds[:2]) == ["market_long_history", "market_stock_quotes"]
    assert kinds[2:] == ["market_long_history"]
    assert bars_of(series_id) == manual
    # After the daily time: "update now" needs only the quote, and the daily update nothing more.
    with freeze_time(AFTER_SLOT):
        request()
        work(fake)
        with session() as s, s.begin():
            long_prices.schedule(s)
            assert s.scalar(select(func.count()).select_from(Batch).where(Batch.status.in_(("QUEUED", "RUNNING")))) == 0
    assert [kind for kind, _ in fake.calls][3:] == ["market_stock_quotes"]
    assert bars_of(series_id) == manual


def test_the_daily_update_still_corrects_a_later_source_revision(security_id):
    series_id = populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    fake = FakeYahoo()
    with freeze_time(AFTER_CLOSE):
        request()
        work(fake)
    fake.revision = Decimal("0.5")
    with freeze_time(et(14, 17, 31)):
        with session() as s, s.begin():
            long_prices.schedule(s)
        work(fake)
    revised = bars_of(series_id)
    assert revised[date(2026, 10, 14)][3] == close_of(date(2026, 10, 14), Decimal("0.5"))
    assert revised[FIRST][3] == close_of(FIRST, Decimal("0.5"))
    assert series_row(series_id).complete_through == date(2026, 10, 14)


def test_a_request_joins_the_running_fetch_of_the_same_series(security_id):
    populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    fake = FakeYahoo()
    with freeze_time(et(14, 17, 31)):
        with session() as s, s.begin():
            long_prices.schedule(s)
        plan_tick()
        request()
        work(fake)
        with session() as s:
            assert s.scalar(select(func.count()).select_from(Job).where(Job.kind == "market_long_history")) == 1
            # Shared with the manual request, the daily fetch was claimed at its priority.
            assert s.scalar(select(Job.priority).where(Job.kind == "market_long_history")) == 10
    # History and quote requests are independent and may be claimed in either order.
    assert sorted(kind for kind, _ in fake.calls) == ["market_long_history", "market_stock_quotes"]


def test_update_all_skips_series_a_request_already_brought_up_to_date(security_id):
    populate(security_id, date(2026, 10, 12), et(12, 17, 40))
    fake = FakeYahoo()
    with freeze_time(INTRADAY):
        with session() as s, s.begin():
            refresh.request_all(s)
        # The single stock is updated first; the batch then finds it current.
        request()
        work(fake)
    assert [kind for kind, _ in fake.calls].count("market_long_history") == 1


def chart_source(client):
    params = {"ticker": "SYNTH", "start_date": "2026-10-01"}
    body = client.get("/api/v1/insider/bars", params=params).json()
    return body["local"], body["expires_at"] is not None


def display_choice(security_id):
    """The cache a chart reads, one security at a time and in the batched form (equal)."""
    with session() as s:
        one, many = display_cache(s, security_id), display_caches(s, [security_id, "absent"])
        assert list(many) == ([security_id] if one else [])
        assert not one or many[security_id] is one
        return one.id if one else None


def test_charts_read_the_series_once_it_is_newer_than_a_24_hour_copy(security_id, client):
    assert display_choice(security_id) is None
    series_id = populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    with freeze_time(et(14, 9, 0)):
        assert chart_source(client) == (True, False)
        assert display_choice(security_id) == series_id
        with session() as s, s.begin():
            copy = long_prices.materialize(s, s.get(LongPriceSeries, series_id))
            assert current_cache(s, security_id).id == copy.id == display_cache(s, security_id).id
        assert display_choice(security_id) == copy.id
        # A copy of the long-term series expires but still names the long-term source.
        assert chart_source(client) == (True, True)
    fake = FakeYahoo()
    with freeze_time(AFTER_CLOSE):
        request()
        work(fake)
        with session() as s:
            # Analyses keep their input; charts and windows read the newer session.
            assert current_cache(s, security_id).id == copy.id
            assert display_cache(s, security_id).id == series_id
        assert display_choice(security_id) == series_id


def quote(symbol, stamp, *, fields=True, regular=None):
    from iirp.market.stock_quotes import stock_quote
    raw = {"regularMarketPrice": 108.5, "regularMarketTime": (regular or stamp - timedelta(minutes=1)).timestamp(),
           "regularMarketPreviousClose": 107, "currency": "USD"}
    if fields:
        raw.update(regularMarketOpen=107.5, regularMarketDayHigh=109, regularMarketDayLow=106.75)
    return MarketQuote(symbol=symbol, fetched_at=stamp, data=stock_quote(symbol, raw, stamp))


def test_today_candle_is_display_only_and_never_saved(security_id, client):
    series_id = populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    with freeze_time(INTRADAY):
        with session() as s, s.begin():
            s.add(quote("SYNTH", INTRADAY))
        with session() as s, s.begin():
            bars, caches = (s.scalar(select(func.count()).select_from(model)) for model in (LongPriceBar, PriceCacheBar))
            candle = today.ensure(s, "SYNTH", date(2026, 10, 13))
            assert candle == {**candle, "date": "2026-10-14", "open": "107.5", "high": "109", "low": "106.75",
                              "close": "108.5", "complete": True, "state": "intraday", "previous_close": "102"}
            # Counted from the saved close (102), not Yahoo's previous close (107).
            assert round(candle["change_percent"], 4) == round((108.5 / 102 - 1) * 100, 4)
            # A chart that already ends with this session gets nothing.
            assert today.ensure(s, "SYNTH", date(2026, 10, 14)) is None
        with session() as s:
            assert s.scalar(select(func.count()).select_from(LongPriceBar)) == bars
            assert s.scalar(select(func.count()).select_from(PriceCacheBar)) == caches
            assert date(2026, 10, 14) not in bars_of(series_id)
            assert s.scalar(select(func.count()).select_from(Job)) == 0
    # The windows and charts read saved sessions only.
    with freeze_time(INTRADAY):
        body = client.get("/api/v1/insider/bars", params={"ticker": "SYNTH", "start_date": "2026-10-01"}).json()
        assert body["bars"][-1]["date"] == "2026-10-13"
        windows = client.get("/api/v1/insider/windows", params={"items": "SYNTH|2026-10-13", "n": 1}).json()
        assert "108.5" not in str(windows)


def test_the_charts_candle_counts_its_change_from_the_saved_close_as_the_header_does(
        security_id, client):
    populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    saved = close_of(date(2026, 10, 13))
    row = quote("SYNTH", INTRADAY)
    # An ex-dividend day: Yahoo's previous close is less the dividend, the saved close is not.
    row.data = {**row.data, "previous_close": str(saved - 2)}
    with freeze_time(INTRADAY), session() as s, s.begin():
        s.add(row)
        s.flush()
        candle = today.ensure(s, "SYNTH", date(2026, 10, 13))
        header = stock_today(s, "SYNTH", INTRADAY)["today"]["value"]
    assert candle["previous_close"] == str(saved)
    assert format(candle["change_percent"] / 100, ".6f") == header


def test_a_splits_first_day_draws_no_candle_until_the_bars_are_adjusted(security_id, client):
    populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    saved = close_of(date(2026, 10, 13))
    row = quote("SYNTH", INTRADAY)
    row.data = {**row.data, "regular_value": str(saved / 8), "previous_close": str(saved / 8)}
    with freeze_time(INTRADAY):
        with session() as s, s.begin():
            s.add(row)
            s.flush()
            assert today.stock_candle(row, date(2026, 10, 13)) is not None
            assert today.ensure(s, "SYNTH", date(2026, 10, 13)) is None
        detail = client.get("/api/v1/market/SYNTH").json()
    assert detail["today"] is None
    # The page's price, previous close and change are all in the new shares.
    assert detail["quote"]["change"] == detail["quote"]["change_percent"] == 0
    assert Decimal(detail["quote"]["previous_close"]) == saved / 8


def test_today_candle_without_open_high_low_is_only_the_latest_price():
    with freeze_time(INTRADAY), session() as s, s.begin():
        s.add(quote("SYNTH", INTRADAY, fields=False))
        s.flush()
        candle = today.stock_candle(s.get(MarketQuote, "SYNTH"), date(2026, 10, 13))
    assert candle["complete"] is False and candle["close"] == "108.5" and candle["open"] is None


def test_after_the_close_the_candle_waits_for_the_daily_update():
    closing = et(14, 16, 0)
    with freeze_time(AFTER_CLOSE), session() as s, s.begin():
        s.add(quote("SYNTH", AFTER_CLOSE, regular=closing - timedelta(seconds=2)))
        s.flush()
        row = s.get(MarketQuote, "SYNTH")
        assert today.stock_candle(row, date(2026, 10, 13))["state"] == "closing"
        # The closing snapshot is saved: a visible chart asks for nothing more.
        assert not today.wanted(row, AFTER_CLOSE)
        assert today.stock_candle(row, date(2026, 10, 14)) is None


def test_snapshots_are_asked_for_visible_charts_at_most_every_few_minutes():
    with freeze_time(et(14, 8, 0)), session() as s, s.begin():
        # Before the open no candle can be shown: no request.
        assert today.ensure(s, "SYNTH", date(2026, 10, 13)) is None
        assert s.scalar(select(func.count()).select_from(Job)) == 0
    with freeze_time(INTRADAY) as clock:
        with session() as s, s.begin():
            today.ensure(s, "SYNTH", date(2026, 10, 13))
            today.ensure(s, "SYNTH", date(2026, 10, 13))
            assert s.scalar(select(func.count()).select_from(Job)) == 1
        fake = FakeYahoo()
        work(fake)
        assert fake.calls == [("market_stock_quotes", "SYNTH")]
        clock.tick(timedelta(seconds=60))
        with session() as s, s.begin():
            assert today.ensure(s, "SYNTH", date(2026, 10, 13))["close"] == "108.5"
            assert s.scalar(select(func.count()).select_from(Job).where(Job.status == "QUEUED")) == 0
        clock.tick(timedelta(seconds=121))
        with session() as s, s.begin():
            today.ensure(s, "SYNTH", date(2026, 10, 13))
            assert s.scalar(select(func.count()).select_from(Job).where(Job.status == "QUEUED")) == 1


def test_strip_instrument_detail_shows_the_unfinished_session_as_the_candle():
    from iirp.market.reads import market_detail
    records = [{"date": day.isoformat(), "open": "99", "high": "103", "low": "98", "close": str(close_of(day))}
               for day in sessions(date(2026, 9, 1), date(2026, 10, 14))]
    with freeze_time(INTRADAY):
        with session() as s, s.begin():
            s.add(MarketQuote(symbol="^DJI", fetched_at=INTRADAY, data={
                "symbol": "^DJI", "value": 105.0, "as_of": "2026-10-14", "source_time": INTRADAY.isoformat(),
                "status": "DELAYED", "records": records, "history": {
                    "records": records, "fetched_at": INTRADAY.isoformat(),
                    "expires_at": (INTRADAY + timedelta(hours=24)).isoformat()}}))
        detail = market_detail("^DJI")
    assert detail["bars"][-1]["date"] == "2026-10-13"
    assert detail["today"]["date"] == "2026-10-14" and detail["today"]["state"] == "intraday"
    assert detail["today"]["previous_close"] == str(close_of(date(2026, 10, 13)))


def test_routes(security_id, client):
    populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    with freeze_time(INTRADAY):
        assert client.get("/api/v1/prices/refresh", params={"symbol": "synth"}).json()["status"] == "idle"
        posted = client.post("/api/v1/prices/refresh", json={"symbol": "synth"})
        assert posted.status_code == 202 and posted.json()["symbol"] == "SYNTH" and posted.json()["accepted"]
        assert client.post("/api/v1/prices/refresh", json={"symbol": "SYNTH"}).json()["accepted"] is False
        assert client.post("/api/v1/prices/refresh", json={"symbol": "a b"}).status_code == 422
        assert client.get("/api/v1/long-prices/refresh").json()["due"] == 0
        assert client.post("/api/v1/prices/today", json={"symbol": "SYNTH", "after": "2026-10-13"}).json()["today"] is None


def test_a_chart_that_stops_earlier_gets_no_candle_after_a_gap():
    with freeze_time(INTRADAY), session() as s, s.begin():
        s.add(quote("SYNTH", INTRADAY))
        s.flush()
        row = s.get(MarketQuote, "SYNTH")
        # An old trade's window ends weeks ago: a candle there would sit after missing sessions.
        assert today.stock_candle(row, date(2026, 9, 30)) is None
        assert today.stock_candle(row, date(2026, 10, 13))["date"] == "2026-10-14"


def test_a_revised_recent_window_is_fetched_again_whole_within_the_same_request(security_id):
    series_id = populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    fake = FakeYahoo()
    fake.revision = Decimal("0.25")
    with freeze_time(AFTER_CLOSE):
        request()
        work(fake)
        result = state()
    with session() as s:
        fetches = [job.target["full"] for job in s.scalars(select(Job).where(Job.kind == "market_long_history")
                                                          .order_by(Job.created_at))]
    assert fetches == [False, True]
    assert [kind for kind, _ in fake.calls].count("market_long_history") == 2
    row = series_row(series_id)
    assert row.complete_through == date(2026, 10, 14) and not row.needs_full
    assert bars_of(series_id)[FIRST][3] == close_of(FIRST, Decimal("0.25"))
    assert result["status"] == "done" and result["total"] == 3


def test_a_series_waiting_for_a_whole_fetch_gets_it_from_update_now(security_id):
    series_id = populate(security_id, date(2026, 10, 13), et(13, 17, 40))
    with session() as s, s.begin():
        row = s.get(LongPriceSeries, series_id)
        row.needs_full, row.generation = True, row.generation + 1
    fake = FakeYahoo()
    with freeze_time(AFTER_CLOSE):
        request()
        work(fake)
    with session() as s:
        assert [job.target["full"] for job in s.scalars(select(Job).where(Job.kind == "market_long_history"))] == [True]
        assert s.scalar(select(func.count()).select_from(PriceCache)) == 0
    assert series_row(series_id).complete_through == date(2026, 10, 14)
    # History and quote requests are independent and may be claimed in either order.
    assert sorted(kind for kind, _ in fake.calls) == ["market_long_history", "market_stock_quotes"]


def test_no_candle_once_the_sessions_daily_bar_is_saved(security_id):
    populate(security_id, date(2026, 10, 14), et(14, 17, 40))
    with freeze_time(AFTER_SLOT), session() as s, s.begin():
        s.add(quote("SYNTH", AFTER_SLOT, regular=et(14, 16, 0) - timedelta(seconds=2)))
        s.flush()
        # A chart drawn only through the day before (as of an earlier day) still gets none.
        assert today.stock_candle(s.get(MarketQuote, "SYNTH"), date(2026, 10, 13)) is not None
        assert today.ensure(s, "SYNTH", date(2026, 10, 13)) is None


def test_the_code_of_a_companys_stock_names_the_company(security_id, client):
    populate(security_id, date(2026, 10, 13), et(13, 17, 40))

    def company():
        return client.get("/api/v1/market/SYNTH").json()["issuer_id"]

    assert company() is None
    with session() as s, s.begin():
        # Named by an index list before anything of the company is saved: no page to open yet.
        s.add(IndexConstituent(index_name="sp500", ticker="SYNTH", cik="0000000777", name="Synthetic",
                               updated_at=INTRADAY))
    assert company() is None
    with session() as s, s.begin():
        s.add(Issuer(id="0000000777", name="SYNTHETIC CORP", ticker="SYNTH"))
    assert company() == "0000000777"
