"""Synthetic 24-hour price cache tests on their own PostgreSQL database."""

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from freezegun import freeze_time
from iirp.analysis.research import CALCULATION_VERSION, compute_research
from iirp.config import ROOT, settings
from iirp.db import session
from iirp.jobs.queue import claim, fenced
from iirp.market.cache import coverage_for, current_cache, persist_prices, price_bars
from iirp.market.yahoo import quote_from_history, source_contract
from iirp.models import (
    BatchJob,
    Job,
    PriceCache,
    PriceCacheBar,
    RequestScope,
    Security,
    SourceObject,
)
from iirp.storage.objects import save_object
from sqlalchemy import delete, func, select

from tests.databases import migrated_database
from tests.truncate import truncate_all
from tests.zh import zh


@pytest.fixture(scope="module", autouse=True)
def market_database():
    with migrated_database("market"):
        yield


@pytest.fixture(autouse=True)
def clean_market(tmp_path):
    truncate_all()
    previous = settings().runtime_dir
    settings().runtime_dir = tmp_path
    yield
    settings().runtime_dir = previous


@pytest.fixture
def security_id():
    with session() as s, s.begin():
        security = Security(
            symbol="SYNTH",
            name="Synthetic fixture security",
            instrument="EQUITY",
            currency="USD",
            exchange="NYQ",
            calendar="XNYS",
            status="VERIFIED",
            metadata_json={"sector": None},
        )
        s.add(security)
        s.flush()
        return security.id


def bar(day, close="100", **overrides):
    return {
        "date": day,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "adj_close": close,
        "volume": "10",
        "splits": "0",
        "dividends": "0",
        **overrides,
    }


def response(records):
    return {
        "provider": "synthetic",
        "library_version": "fixture",
        "fetched_at": "2024-01-01T00:00:00+00:00",
        "records": records,
        "metadata": {},
    }


def pending_job(security_id, start="2023-01-03", end="2023-01-05", *, batch_id=None):
    with session() as s, s.begin():
        job = Job(
            kind="market_history",
            title="Synthetic publication unit",
            priority=-100,
            target={
                "symbol": "SYNTH",
                "security_id": security_id,
                "start_date": start,
                "end_date": end,
            },
            idempotency_key=uuid.uuid4().hex,
        )
        s.add(job)
        s.flush()
        identifier = job.id
        if batch_id is not None:
            scope = s.scalar(select(RequestScope).where(
                RequestScope.batch_id == batch_id, RequestScope.security_id == security_id,
            ))
            assert scope is not None
            s.add(BatchJob(scope_id=scope.id, job_id=job.id, active=True))
    lease = claim({"market_history"})
    assert lease.id == identifier
    return lease


def commit_prices(security_id, payload, *, start="2023-01-03", end="2023-01-05", fail_after=False, batch_id=None):
    lease = pending_job(security_id, start, end, batch_id=batch_id)
    source = save_object(json.dumps(payload, sort_keys=True).encode())
    results = []

    def write(s, current):
        results.append(persist_prices(s, current, payload))
        if fail_after:
            s.flush()
            raise RuntimeError("Synthetic failure after complete price write")

    assert fenced(
        lease,
        source=source,
        business_write=write,
        done=1,
        checkpoint={"unit": 1},
        status="SUCCEEDED",
    )
    return results[0], source


def cached(security_id):
    with session() as s:
        return current_cache(s, security_id)


def initial_prices(security_id, *, start="2022-11-01", end=None):
    """A cache covering research scopes around 2023-01-03..05 (other days are gaps)."""
    end = end or str(date.today())
    commit_prices(
        security_id,
        response([bar("2023-01-03"), bar("2023-01-04"), bar("2023-01-05")]),
        start=start, end=end,
    )
    return cached(security_id).id


def eastern(day, hour, minute=0):
    from iirp.analysis.calendar import ET
    return datetime(2026, 11, day, hour, minute, tzinfo=ET)


# Tuesday 2026-11-03 closes at 16:00; its daily bar is final 45 minutes later
# (close_settle_minutes). Until then the chart stops at the session before and the
# saved quote's closing candle stands in for it.
@pytest.mark.parametrize(("clock", "final", "candle"), [
    (eastern(3, 14, 30), "2026-11-02", None),
    (eastern(3, 16, 30), "2026-11-02", "2026-11-03"),
    (eastern(3, 16, 50), "2026-11-03", None),
    (eastern(7, 12), "2026-11-06", None),
], ids=["intraday", "settling", "settled", "weekend"])
def test_market_detail_shows_six_months_and_prefers_the_history_fetch(
        security_id, monkeypatch, clock, final, candle):
    from datetime import timedelta

    from iirp.analysis.calendar import last_completed_session, sessions
    from iirp.market import instruments, yahoo
    from iirp.market.quote_publication import history_snapshot, merge_quote
    from iirp.market.reads import market_detail
    from iirp.models import MarketQuote

    monkeypatch.setitem(yahoo.MARKETS, "SYNTH", "Synthetic")
    # Kept on the stock calendar like the indexes, so an unsaved session shows as a candle.
    monkeypatch.setitem(instruments.BY_SYMBOL, "SYNTH", replace(instruments.BY_SYMBOL["^GSPC"], symbol="SYNTH"))
    with freeze_time(clock, tick=True):
        last = last_completed_session()
        days = sessions(last - timedelta(days=250), last)
        commit_prices(
            security_id,
            response([bar(str(day), str(100 + i)) for i, day in enumerate(days)]),
            start=str(days[0]),
            end=str(days[-1]),
        )
        quote = {"as_of": str(last), "source": "synthetic_quote", "value": "100", "status": "DAILY",
                 "records": [{"date": str(last), "open": "1", "high": "1", "low": "1", "close": "1"}]}
        with session() as s, s.begin():
            s.add(MarketQuote(symbol="SYNTH", data=quote))
        result = market_detail("SYNTH")
        # The cached range is cut to the last six months (186 days before today in New York),
        # which on weekends and holidays is not the last session's date.
        first = str(clock.date() - timedelta(days=186))
        assert result["chart"]["source"] == "cache" and result["history"]["status"] == "fresh"
        assert result["bars"][0]["date"] >= first and result["bars"][-1]["date"] == final
        assert len(result["bars"]) == len([day for day in days if first <= str(day) <= final])
        assert (result["today"] or {}).get("date") == candle
        assert result["quote"]["name"] == "Synthetic" and "records" not in result["quote"]
        # A six-month fetch kept with the quote wins and survives an ordinary 40-day refresh.
        history = history_snapshot({"records": [{"date": str(day), "open": "2", "high": "3", "low": "1",
                                                 "close": "2", "volume": "9"} for day in days[-120:]]})
        merged, _ = merge_quote(quote, {**quote, "history": history})
        refreshed, _ = merge_quote(merged, {**quote, "as_of": str(last)})
        assert refreshed["history"] == history and set(history["records"][0]) == {"date", "open", "high", "low", "close"}
        with session() as s, s.begin():
            s.get(MarketQuote, "SYNTH").data = refreshed
        result = market_detail("SYNTH")
        assert result["chart"]["source"] == "history" and len(result["bars"]) == 120
        # A symbol kept in the long-term daily prices reads them first: no expiry, nothing to fetch.
        from iirp.models import LongPriceBar, LongPriceSeries
        with session() as s, s.begin():
            series = LongPriceSeries(symbol="SYNTH", security_id=security_id, retain_from=days[0], start_date=days[0],
                                     end_date=days[-1], complete_through=days[-1], fetched_at=datetime.now(timezone.utc),
                                     needs_full=False, details={})
            s.add(series)
            s.flush()
            for i, day in enumerate(days):
                s.add(LongPriceBar(cache_id=series.id, session_date=day, open=Decimal(5), high=Decimal(6), low=Decimal(4),
                                   close=Decimal(5 + i), volume=1, dividends=0, splits=0, status="VALID"))
        result = market_detail("SYNTH")
        assert result["chart"]["source"] == "long" and result["chart"]["expires_at"] is None
        assert result["history"]["status"] == "fresh" and Decimal(result["bars"][-1]["close"]) == 5 + len(days) - 1
        assert result["bars"][0]["date"] >= first
        with session() as s, s.begin():
            s.get(LongPriceSeries, series.id).active = False
        assert market_detail("SYNTH")["chart"]["source"] == "history"
        with pytest.raises(LookupError):
            market_detail("NOPE")


def test_market_detail_reads_long_term_bars_only_for_the_stock_calendar():
    from datetime import timedelta

    from iirp.analysis.calendar import sessions
    from iirp.market.reads import market_detail
    from iirp.models import LongPriceBar, LongPriceSeries, MarketQuote

    clock = eastern(9, 18)  # Monday after the daily time
    days = [date(2026, 5, 1) + timedelta(days=n) for n in range((clock.date() - date(2026, 5, 1)).days)]
    stock_days = sessions(days[0], days[-1])
    with freeze_time(clock, tick=True):
        for symbol in ("BTC-USD", "^GSPC"):
            with session() as s, s.begin():
                security = Security(symbol=symbol, name=symbol, instrument="INDEX", status="VERIFIED")
                s.add(security)
                s.flush()
                # The long-term series holds NYSE sessions only, from long before the chart.
                series = LongPriceSeries(symbol=symbol, security_id=security.id, retain_from=date(1990, 1, 1),
                                         start_date=date(1990, 1, 1), end_date=days[-1],
                                         complete_through=stock_days[-1], fetched_at=datetime.now(timezone.utc),
                                         needs_full=False, details={})
                s.add(series)
                s.flush()
                s.add_all(LongPriceBar(cache_id=series.id, session_date=day, open=Decimal(5), high=Decimal(6),
                                       low=Decimal(4), close=Decimal(5), volume=1, dividends=0, splits=0,
                                       status="VALID") for day in [date(2000, 1, 3), *stock_days])
                # The quote's own six-month history trades every day.
                records = [{"date": str(day), "open": "2", "high": "3", "low": "1", "close": "2"} for day in days]
                s.add(MarketQuote(symbol=symbol, fetched_at=clock, data={
                    "symbol": symbol, "value": 2.0, "as_of": str(days[-1]), "records": records[-40:],
                    "history": {"records": records, "fetched_at": clock.isoformat(),
                                "expires_at": (clock + timedelta(hours=24)).isoformat()}}))
        coin = market_detail("BTC-USD")
        # A coin keeps its own history: weekend bars and the newest day, not the NYSE sessions.
        assert coin["chart"]["source"] == "history"
        assert "2026-11-07" in {bar["date"] for bar in coin["bars"]}  # a Saturday
        index = market_detail("^GSPC")
        assert index["chart"]["source"] == "long"
        # Only the chart's window is read, not the bar from 2000.
        assert index["bars"][0]["date"] >= str(clock.date() - timedelta(days=186))
        assert {bar["date"] for bar in index["bars"]} <= set(map(str, stock_days))
        # Without its history fetch, a coin falls back to the quote, never the long-term series.
        with session() as s, s.begin():
            saved = s.get(MarketQuote, "BTC-USD")
            saved.data = {key: value for key, value in saved.data.items() if key != "history"}
        assert market_detail("BTC-USD")["chart"]["source"] == "quote"


def persist_day_cache(symbol, days, fetched):
    """A 24-hour cache of ``symbol`` holding a bar for each of ``days``."""
    from datetime import timedelta

    with session() as s, s.begin():
        cache = PriceCache(
            security_id=s.scalar(select(Security.id).where(Security.symbol == symbol)),
            start_date=days[0], end_date=days[-1], complete_through=days[-1],
            fetched_at=fetched, expires_at=fetched + timedelta(hours=24))
        s.add(cache)
        s.flush()
        s.add_all(PriceCacheBar(
            cache_id=cache.id, session_date=day, open=Decimal(99), high=Decimal(101),
            low=Decimal(98), close=Decimal(100), volume=1, dividends=0, splits=0,
            status="VALID") for day in days)


def test_market_detail_shows_a_watched_or_long_term_kept_code_without_a_company():
    from datetime import timedelta

    from iirp.analysis.calendar import sessions
    from iirp.api.reads import search
    from iirp.market.reads import market_detail, request_history
    from iirp.market.stock_quotes import stock_quote
    from iirp.models import Batch, LongPriceBar, LongPriceSeries, MarketQuote, WatchlistItem

    clock = eastern(3, 11)  # Tuesday, in the session
    stock_days = sessions(date(2026, 4, 1), date(2026, 11, 2))
    with freeze_time(clock, tick=True):
        with session() as s, s.begin():
            for symbol in ("QQQ", "FUND", "OTHER", "GONE"):
                s.add(Security(symbol=symbol, name=f"SYNTHETIC {symbol}", instrument="ETF",
                               status="VERIFIED"))
            s.flush()
            # QQQ is kept long-term (a benchmark) but not watched; GONE's series is inactive.
            for symbol, active in (("QQQ", True), ("GONE", False)):
                security = s.scalar(select(Security).where(Security.symbol == symbol))
                series = LongPriceSeries(
                    symbol=symbol, security_id=security.id, retain_from=stock_days[0],
                    start_date=stock_days[0], end_date=stock_days[-1],
                    complete_through=stock_days[-1], fetched_at=clock - timedelta(hours=16),
                    needs_full=False, active=active, details={})
                s.add(series)
                s.flush()
                s.add_all(LongPriceBar(
                    cache_id=series.id, session_date=day, open=Decimal(99), high=Decimal(101),
                    low=Decimal(98), close=Decimal(100), volume=1, dividends=0, splits=0,
                    status="VALID") for day in stock_days)
            quoted = clock - timedelta(minutes=1)
            s.add(MarketQuote(symbol="QQQ", fetched_at=clock, data=stock_quote("QQQ", {
                "regularMarketPrice": 102, "regularMarketTime": quoted.timestamp(),
                "regularMarketPreviousClose": 100, "regularMarketOpen": 100.5,
                "regularMarketDayHigh": 102.5, "regularMarketDayLow": 100.2, "currency": "USD"},
                clock)))
            # FUND is watched, with no daily prices yet.
            s.add(WatchlistItem(ticker="FUND", added_at=clock))
        kept = market_detail("QQQ")
        assert kept["chart"]["source"] == "long" and kept["history"]["status"] == "fresh"
        assert kept["bars"][-1]["date"] == "2026-11-02" and kept["today"]["date"] == "2026-11-03"
        quote = kept["quote"]
        assert quote["kind"] == "stock" and quote["name"] == "SYNTHETIC QQQ"
        assert quote["value"] == 102 and quote["change_percent"] == 2 and quote["change"] == 2
        assert Decimal(quote["previous_close"]) == 100 and quote["baseline_date"] == "2026-11-02"
        assert quote["freshness"] == "live" and quote["market_open"] is True
        assert market_detail("qqq")["symbol"] == "QQQ"

        # A newer 24-hour cache is what the chart draws; the series is still there for the months.
        assert kept["chart"]["long_series"] is True
        for symbol in ("QQQ", "FUND"):
            persist_day_cache(symbol, stock_days[-30:], clock)
        cached = market_detail("QQQ")["chart"]
        assert (cached["source"], cached["long_series"]) == ("cache", True)
        only_cached = market_detail("FUND")["chart"]
        assert (only_cached["source"], only_cached["long_series"]) == ("cache", False)
        with session() as s, s.begin():
            s.execute(delete(PriceCache))

        watched = market_detail("FUND")
        assert watched["bars"] == [] and watched["history"]["status"] == "missing"
        assert watched["quote"]["freshness"] == "missing" and watched["quote"]["value"] is None
        # Asking fetches through the stock's own update, once per cooldown; never the strip's
        # quote fetch, which would replace the stock quote.
        asked = request_history("FUND")
        assert asked["history"]["status"] == "fetching"
        request_history("FUND", force=True)
        with session() as s:
            batches = list(s.scalars(select(Batch)))
        assert [(batch.kind, batch.params.get("refresh")) for batch in batches] \
            == [("market_history", "stock")]

        for code in ("OTHER", "GONE", "^NOPE"):
            with pytest.raises(LookupError):
                market_detail(code)
            with pytest.raises(LookupError):
                request_history(code)

        links = {item["ticker"]: item["href"] for item in search("SYNTHETIC")["items"]}
        assert links["QQQ"] == "/market/QQQ" and links["FUND"] == "/market/FUND"
        assert links["OTHER"] == "/analysis/monthly?tickers=OTHER"


def test_one_response_becomes_the_24_hour_cache_in_one_fenced_transaction(security_id):
    from iirp.models import now

    result, source = commit_prices(
        security_id,
        response([bar("2023-01-03"), bar("2023-01-04", "110"), bar("2023-01-05", "90")]),
    )
    assert result["cached"]
    with session() as s:
        bars, cache = price_bars(s, security_id)
        assert all(row["status"] == "VALID" for row in bars)
        assert abs((cache.expires_at - cache.fetched_at).total_seconds() - 24 * 3600) < 1
        assert cache.fetched_at <= now() < cache.expires_at
        coverage = coverage_for(s, s.get(Security, security_id), date(2023, 1, 3), date(2023, 1, 5))
        assert coverage["status"] == "COMPLETE" and coverage["valid_sessions"] == 3
        assert coverage["cache_id"] == cache.id and coverage["expires_at"]


def test_a_new_response_replaces_the_cache_but_a_narrower_one_does_not(security_id):
    commit_prices(security_id, response([bar("2023-01-03"), bar("2023-01-04"), bar("2023-01-05")]))
    first = cached(security_id).id
    result, _ = commit_prices(security_id, response([bar("2023-01-04", "101")]),
                              start="2023-01-04", end="2023-01-04")
    assert not result["cached"] and result["superseded_by"] == first
    assert cached(security_id).id == first
    wider, _ = commit_prices(security_id, response([bar("2023-01-03", "102")]),
                             start="2023-01-02", end="2023-01-06")
    assert wider["cached"]
    with session() as s:
        assert s.scalar(select(func.count()).select_from(PriceCache)) == 1
        bars, cache = price_bars(s, security_id)
        assert cache.id == wider["cache_id"] != first
        assert [row["close"] for row in bars] == ["102.000000000000"]


def test_empty_or_conflicting_responses_do_not_create_a_cache(security_id):
    result, _ = commit_prices(security_id, response([]))
    assert not result["cached"] and "空数据" in zh(result["reason"])
    payload = response([bar("2023-01-03")])
    payload["metadata"] = {"currency": "EUR"}
    result, _ = commit_prices(security_id, payload)
    assert not result["cached"] and "currency" in result["reason"]
    assert cached(security_id) is None


def test_expired_caches_and_their_results_are_deleted_and_research_marked(security_id):
    from datetime import timedelta

    from iirp.analysis.freshness import freshness
    from iirp.market.cache import expire_price_cache
    from iirp.models import AnalysisResult, now

    dataset_id = initial_prices(security_id)
    request, lease = research_lease()
    from iirp.jobs.handlers import prepare_target
    target = prepare_target(lease)
    assert publish_research(lease, compute_research(target["params"], target["bars"], today=date(2024, 2, 1)))
    with session() as s, s.begin():
        result = s.scalar(select(AnalysisResult).where(AnalysisResult.analysis_id == request["id"]))
        assert result.expires_at == s.get(PriceCache, dataset_id).expires_at
        s.get(PriceCache, dataset_id).expires_at = now() - timedelta(seconds=1)
        result.expires_at = now() - timedelta(seconds=1)
    assert expire_price_cache() == {"price_caches": 1, "analysis_results": 1}
    with session() as s:
        assert s.scalar(select(func.count()).select_from(PriceCacheBar)) == 0
        from iirp.models import AnalysisRequest
        assert freshness(s, s.get(AnalysisRequest, request["id"]))["expired"] is True


def test_missing_fields_and_missing_sessions_remain_explicit_and_out_of_statistics(security_id):
    result, _ = commit_prices(
        security_id, response([bar("2023-01-03"), bar("2023-01-04", close=None)])
    )
    assert "2023-01-05" in result["missing_dates"]
    with session() as s:
        bars, _ = price_bars(s, security_id)
        by_day = {row["date"]: row for row in bars}
        assert by_day["2023-01-04"]["status"] == "MISSING_FIELDS"
        coverage = coverage_for(s, s.get(Security, security_id), date(2023, 1, 3), date(2023, 1, 5))
        assert coverage["status"] == "PARTIAL"
        assert coverage["valid_sessions"] == 1
        assert coverage["missing_dates"] == ["2023-01-04", "2023-01-05"]
    research = compute_research(
        {
            "kind": "interval",
            "historical_years": 1,
            "current_year": 2024,
            "start_mmdd": "01-03",
            "end_mmdd": "01-05",
        },
        bars,
        today=date(2024, 2, 1),
    )
    interval = research["periods"][0]
    # 01-05 has no bar: no last close, so no change and no statistics.
    assert interval["stats"]["n"] == 0
    assert interval["years"][0]["status"] == "incomplete" and interval["years"][0]["change"] is None


def test_duplicate_dates_roll_back_the_whole_response(security_id):
    payload = response([bar("2023-01-03"), bar("2023-01-03", "200")])
    with pytest.raises(ValueError, match="market.duplicate_session"):
        commit_prices(security_id, payload)
    with session() as s:
        assert s.scalar(select(func.count()).select_from(PriceCacheBar)) == 0
        assert s.scalar(select(func.count()).select_from(SourceObject)) == 0
        assert s.scalar(select(func.count()).select_from(PriceCache)) == 0


def test_exception_rolls_back_cache_and_source_together(security_id):
    with pytest.raises(RuntimeError, match="Synthetic failure"):
        commit_prices(
            security_id,
            response([bar("2023-01-03", splits="2"), bar("2023-01-04"), bar("2023-01-05")]),
            fail_after=True,
        )
    with session() as s:
        for model in (PriceCache, PriceCacheBar, BatchJob, RequestScope, SourceObject):
            assert s.scalar(select(func.count()).select_from(model)) == 0
        job = s.scalar(select(Job))
        assert job.checkpoint == {} and job.progress_done == 0


def test_unexplained_50_percent_jump_is_kept_but_not_valid(security_id):
    result, _ = commit_prices(
        security_id, response([bar("2023-01-03"), bar("2023-01-04"), bar("2023-01-05", "150")]))
    assert result["invalid_dates"] == ["2023-01-05"]
    with session() as s:
        bars, _ = price_bars(s, security_id)
        assert bars[-1]["status"] == "NEEDS_REVIEW" and Decimal(bars[-1]["close"]) == 150


def test_quote_identity_refresh_preserves_separate_sec_evidence(security_id):
    from iirp.market.yahoo import resolve_metadata

    with session() as s, s.begin():
        security = s.get(Security, security_id)
        security.metadata_json = {
            "verified_fiscal_year_end": "09-26",
            "sec_identity_confirmed": True,
        }
        resolve_metadata(
            s,
            security,
            {
                "metadata": {
                    "symbol": "SYNTH",
                    "quoteType": "EQUITY",
                    "exchange": "NYQ",
                    "currency": "USD",
                }
            },
        )
        assert security.metadata_json["verified_fiscal_year_end"] == "09-26"
        assert security.metadata_json["sec_identity_confirmed"] is True


def test_daily_fallback_does_not_pair_price_with_unrelated_metadata_time():
    timestamp = datetime(2024, 1, 5, 21, tzinfo=timezone.utc)
    payload = response([bar("2024-01-04", "100"), bar("2024-01-05", "110")])
    payload["metadata"] = {
        "regularMarketTime": int(timestamp.timestamp()),
        "exchangeTimezoneName": "America/New_York",
    }
    quote = quote_from_history("^GSPC", payload)
    assert quote["as_of"] == "2024-01-05"
    assert quote["source_time"] is None
    assert quote["previous_close"] == "100"
    assert quote["value"] == 110 and quote["change_percent"] == 10
    assert quote["status"] == "DAILY"


@pytest.mark.parametrize(
    "symbol,action,action_value",
    [("AAPL", "splits", "4"), ("C", "splits", "0.1"), ("KO", "dividends", "0.485")],
)
def test_dated_provider_contract_fixtures_preserve_close_without_double_adjustment(
    security_id, symbol, action, action_value
):
    contract = source_contract()
    sample = next(item for item in contract["validation_samples"] if item["symbol"] == symbol)
    path = ROOT / sample["fixture"]
    payload = json.loads(path.read_text())
    assert hashlib.sha256(path.read_bytes()).hexdigest() == sample["fixture_sha256"]
    assert payload["raw_sha256"] == sample["raw_sha256"]
    assert payload["library_version"] == contract["library_version"]
    assert payload["official_action_source"] == sample["official_source"]
    assert payload["parameters"]["auto_adjust"] is False
    assert payload["parameters"]["back_adjust"] is False
    assert payload["parameters"]["repair"] is False
    assert payload["parameters"]["keepna"] is True
    assert Decimal(payload["records"][-1][action]) == Decimal(action_value)
    with session() as s, s.begin():
        s.get(Security, security_id).symbol = symbol
    start, end = payload["records"][0]["date"], payload["records"][-1]["date"]
    commit_prices(security_id, payload, start=start, end=end)
    with session() as s:
        bars, cache = price_bars(s, security_id)
        assert cache is not None
    for received, original in zip(bars, payload["records"], strict=True):
        assert abs(Decimal(received["close"]) - Decimal(original["close"])) < Decimal(
            "0.000000000001"
        )
        assert received["status"] == "VALID"
    if symbol == "KO":
        # The real ex-dividend sample's Close falls while Adj Close rises;
        # default price research must retain the price-only direction.
        assert Decimal(bars[-1]["close"]) < Decimal(bars[0]["close"])
        assert Decimal(bars[-1]["adj_close"]) > Decimal(bars[0]["adj_close"])


def test_adapter_preserves_explicit_bounds_and_does_not_enumerate_lazy_metadata(monkeypatch):
    import pandas as pd
    import yfinance as yf
    from iirp.market.yahoo import fetch_market

    class LazyMetadata(Mapping):
        def __iter__(self):
            raise AssertionError("Enumerating metadata may trigger tradingPeriods intraday fetch")

        def __len__(self):
            return 1

        def __getitem__(self, key):
            if key == "tradingPeriods":
                raise AssertionError("Unexpected intraday metadata")
            if key == "currency":
                return "USD"
            raise KeyError(key)

    recorded = []

    class Ticker:
        history_metadata = LazyMetadata()

        def history(self, **parameters):
            recorded.append(parameters)
            return pd.DataFrame(
                {"Open": [100], "High": [101], "Low": [99], "Close": [100], "Volume": [1]},
                index=pd.DatetimeIndex(["2024-01-03"], tz="America/New_York"),
            )

    monkeypatch.setattr(yf, "Ticker", lambda symbol, **kwargs: Ticker())
    monkeypatch.setattr(yf, "set_tz_cache_location", lambda path: None)
    result = fetch_market(
        "market_history", {"symbol": "AAPL", "start_date": "2024-01-01", "end_date": "2024-01-31"}
    )
    assert len(recorded) == 1
    assert recorded[0]["start"] == "2024-01-01" and recorded[0]["end"] == "2024-02-01"
    for key, expected in {
        "interval": "1d",
        "actions": True,
        "auto_adjust": False,
        "back_adjust": False,
        "repair": False,
        "keepna": True,
        "rounding": False,
        "prepost": False,
    }.items():
        assert recorded[0][key] == expected
    assert result["metadata"]["currency"] == "USD"
    assert "tradingPeriods" not in result["metadata"]


def research_lease(kind="interval"):
    from iirp.analysis.requests import create_analysis
    from iirp.api.schemas import AnalysisInput
    from iirp.jobs.planner import plan_tick

    params = AnalysisInput(
        request_id=str(uuid.uuid4()),
        tickers=["SYNTH"],
        kind=kind,
        historical_years=1,
        current_year=2024,
        start_mmdd="01-03",
        end_mmdd="01-05",
        benchmark=None,
    ).model_dump(mode="json")
    request = create_analysis(params)
    plan_tick()
    lease = claim({"research_compute"})
    assert lease is not None
    return request, lease


def publish_research(lease, payload):
    from iirp.jobs.handlers import _persist

    source = save_object(json.dumps(payload, sort_keys=True).encode())
    return fenced(
        lease,
        source=source,
        business_write=lambda s, current: _persist(s, current, payload, {}, source),
    )


def test_research_publish_records_cache_and_calculation_metadata(security_id):
    from iirp.jobs.handlers import prepare_target
    from iirp.models import AnalysisResult

    dataset_id = initial_prices(security_id)
    request, lease = research_lease()
    target = prepare_target(lease)
    result = compute_research(
        target["params"], target["bars"], today=date(2024, 2, 1)
    )
    assert publish_research(lease, result)
    with session() as s:
        published_result = s.scalar(
            select(AnalysisResult).where(AnalysisResult.analysis_id == request["id"])
        )
        assert published_result.input_key == lease.target["input_key"]
        assert published_result.inputs["dataset_id"] == dataset_id
        metadata = published_result.data["metadata"]
        assert metadata["dataset_id"] == dataset_id and metadata["price_fetched_at"]
        assert metadata["source"] == "synthetic"
        assert metadata["price_basis"] == "SPLIT_ONLY"
        assert metadata["calculation_version"] == CALCULATION_VERSION


def test_result_from_a_replaced_cache_is_not_published(security_id):
    from iirp.jobs.handlers import prepare_target
    from iirp.models import AnalysisResult

    initial_prices(security_id)
    request, lease = research_lease()
    target = prepare_target(lease)
    result = compute_research(target["params"], target["bars"], today=date(2024, 2, 1))
    commit_prices(
        security_id, response([bar("2023-01-04", "110")]), start="2022-10-01",
        end=str(date.today()), batch_id=request["batch_id"],
    )
    assert publish_research(lease, result)
    with session() as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(AnalysisResult)
                .where(AnalysisResult.analysis_id == request["id"])
            )
            == 0
        )
        assert "未发布" in zh(s.get(Job, lease.id).result["message"])
