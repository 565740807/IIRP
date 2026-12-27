"""Pasted AI-JSON events, reaction-day windows, templates and the one-fetch analysis flow."""

import json
import uuid
from datetime import date, timedelta
from decimal import Decimal, localcontext

import pytest
from fastapi.testclient import TestClient
from iirp.analysis.event_windows import analyze_events, reaction_day
from iirp.api.app import app
from iirp.events import prompts as event_prompts
from iirp.events import service as event_service
from iirp.events.input import (
    FIELDS,
    EventInputError,
    check_events,
    conflict_note,
    parse_events,
    read_conflict,
)
from iirp.jobs import planner
from iirp.jobs.handlers import execute_business
from iirp.jobs.queue import claim
from iirp.models import Job
from sqlalchemy import func, select

from tests.analysis.test_performance_pipeline import CountingYahoo
from tests.jobs.test_lifecycle import (  # noqa: F401
    clean_lifecycle,
    lifecycle_database,
    seed_security,
)
from tests.zh import zh

HEADERS = {"x-iirp-client": "web"}


def earnings(**overrides):
    return {"ticker": "AAPL", "date": "2024-05-02", "session": "after_close",
            "name": "FY2024 Q2 earnings", "fiscal_year": 2024, "fiscal_quarter": 2, **overrides}


def text(*events):
    return json.dumps({"events": list(events)})


def errors(raw, kind="earnings"):
    with pytest.raises(EventInputError) as caught:
        parse_events(raw, kind)
    return [(e["index"], e["field"]) for e in caught.value.errors]


def test_short_json_is_normalized_and_sorted():
    raw = "```json\n" + text(earnings(ticker="msft", date="2024-04-25"), earnings(note=" 新闻稿 ")) + "\n```"
    events = parse_events(raw, "earnings")
    assert [e["ticker"] for e in events] == ["MSFT", "AAPL"]
    assert events[1]["note"] == "新闻稿"
    custom = parse_events(text({"ticker": "AAPL", "date": "2024-06-10", "session": "during",
                                "name": "WWDC 2024 keynote"}), "custom")
    assert custom == [{"ticker": "AAPL", "date": "2024-06-10", "session": "during",
                       "name": "WWDC 2024 keynote"}]


def test_markdown_escapes_in_ai_replies_are_dropped_and_reported():
    # Chat replies escape $ and % for Markdown, which JSON does not allow.
    head = r'{"events": [{"ticker": "AAPL", "date": "2024-05-02", "session": "after_close", ' \
           r'"name": "FY2024 Q2 earnings", "fiscal_year": 2024, "fiscal_quarter": 2, "note": '
    raw = head + r'"EPS \$1.40, margin 31.5\% \u0024 kept"}]}'
    events, warnings = check_events(raw, "earnings")
    assert events[0]["note"] == "EPS $1.40, margin 31.5% $ kept"
    assert len(warnings) == 1 and warnings[0]["index"] is None and "2" in warnings[0]["message"]
    # An escaped backslash before $ is valid JSON and stays as it is.
    kept, warnings = check_events(head + r'"C:\\$path"}]}', "earnings")
    assert kept[0]["note"] == "C:\\$path" and warnings == []
    # Text that is still not JSON reports the original problem.
    assert errors(head + r'"bad \$ note"}]') == [(None, None)]


def test_errors_name_the_item_field_and_reason():
    assert errors(text(earnings(), earnings(date="2024-13-01", session="morning"))) == [
        (2, "date"), (2, "session")]
    assert errors(text(earnings(fiscal_quarter=5))) == [(1, "fiscal_quarter")]
    assert errors(text({k: v for k, v in earnings().items() if k != "fiscal_year"})) == [(1, "fiscal_year")]
    assert errors(text(earnings(extra=1))) == [(1, "extra")]
    for source in ([], {}):
        assert errors(text(earnings(uncertain=True, date_source=source))) == [(1, "date_source")]
    assert errors(text(earnings(), earnings(date="2024-05-03"))) == [(2, "fiscal_quarter")]
    assert errors("{\"events\": [") == [(None, None)]
    assert errors(json.dumps({"schema_version": "iirp.custom-events.v1", "events": []})) == [
        (None, "schema_version")]
    # Custom events do not need fiscal fields; a misspelled ticker is still caught.
    assert errors(text({"ticker": "A A", "date": "2024-06-10", "session": "during", "name": "x"}),
                  "custom") == [(1, "ticker")]


def bar(day, close, open_=None):
    value = str(close)
    return {"date": day, "open": str(open_ or close), "high": value, "low": value, "close": value,
            "status": "VALID"}


BARS = [bar("2024-06-05", 100), bar("2024-06-06", 102), bar("2024-06-07", 104),
        bar("2024-06-10", 110, 106), bar("2024-06-11", 111), bar("2024-06-12", 99)]


def change(first, last):
    with localcontext() as context:
        context.prec = 34
        return Decimal(last) / Decimal(first) - 1


def test_reaction_day_and_windows_follow_d23():
    assert reaction_day("2024-06-10", "during") == date(2024, 6, 10)
    assert reaction_day("2024-06-07", "after_close") == date(2024, 6, 10)
    assert reaction_day("2024-06-08", "before_open") == date(2024, 6, 10)
    events = [
        {"ticker": "AAPL", "date": "2024-06-10", "session": "during", "name": "same day"},
        {"ticker": "AAPL", "date": "2024-06-07", "session": "after_close", "name": "after close"},
        {"ticker": "AAPL", "date": "2024-06-08", "session": "unknown", "name": "weekend"},
    ]
    result = analyze_events(events, BARS, n=2, cutoff=date(2024, 6, 12))
    for row in result["rows"]:
        assert row["reaction_date"] == "2024-06-10" and row["baseline_date"] == "2024-06-07"
        windows = {k: Decimal(v["value"]) for k, v in row["windows"].items()}
        assert windows["before"] == change(100, 104)
        assert windows["reaction"] == change(104, 110)
        assert windows["gap"] == change(104, 106)
        assert windows["after"] == change(110, 99)
        assert [c["date"] for c in row["candles"]] == [
            "2024-06-06", "2024-06-07", "2024-06-10", "2024-06-11", "2024-06-12"]
    weekend = next(row for row in result["rows"] if row["name"] == "weekend")
    assert weekend["notes"] == ["session_unknown", "market_closed_on_date"]
    summary = result["summary"]
    assert summary["after"]["n"] == 3 and summary["after"]["up"] == 0
    assert summary["reaction"]["up"] == 3 and Decimal(summary["reaction"]["up_high"]) == 1
    # Without a benchmark nothing is paired.
    assert summary["reaction"]["paired_n"] == 0 and result["benchmark"] is None


def test_unformed_and_missing_prices_stay_empty_and_quarters_group_earnings():
    events = [earnings(date="2024-06-07", fiscal_quarter=2),
              earnings(date="2024-06-10", session="before_open", fiscal_quarter=3, name="Q3")]
    result = analyze_events(events, BARS[:-1], n=2, cutoff=date(2024, 6, 11), kind="earnings")
    after = result["rows"][0]["windows"]["after"]
    assert after == {"value": None, "start_date": "2024-06-10", "end_date": "2024-06-12",
                     "status": "pending", "benchmark": None, "excess": None, "sector": None, "sector_excess": None}
    assert result["rows"][0]["path"][-1]["value"] is None
    assert result["rows"][0]["candles"][-1]["close"] is None
    missing = analyze_events(events, BARS[1:], n=2, cutoff=date(2024, 6, 12), kind="earnings")
    assert missing["rows"][0]["windows"]["before"]["status"] == "missing_price"
    assert [(q["fiscal_quarter"], q["event_count"]) for q in result["quarters"]] == [(2, 1), (3, 1)]
    assert result["summary"]["after"]["n"] == 0 and result["summary"]["after"]["up_low"] is None


def test_prompt_templates_are_saved_and_restored():
    default = event_prompts.get_prompt("earnings", "en")
    assert default["is_default"] and "{{tickers}}" in default["text"] and "{{years}}" in default["text"]
    saved = event_prompts.save_prompt("earnings", "en", "My prompt for {{tickers}}")
    assert not saved["is_default"] and event_prompts.get_prompt("earnings", "en")["text"] == saved["text"]
    assert event_prompts.get_prompt("earnings", "zh")["is_default"]
    assert event_prompts.reset_prompt("earnings", "en")["text"] == default["text"]
    with pytest.raises(LookupError):
        event_prompts.get_prompt("monthly", "zh")


def run_market(yahoo):
    while job := claim({"market_history"}):
        execute_business(job, runner=yahoo)
    planner.plan_tick()


def test_each_ticker_is_fetched_once_and_results_publish_per_ticker():
    for symbol in ("AAPL", "MSFT"):
        seed_security(symbol)
    from iirp.market.cache import _today

    today = _today()
    events = [earnings(date="2024-05-02"), earnings(date="2024-08-01", fiscal_quarter=3, name="Q3"),
              earnings(ticker="MSFT", date="2024-04-25", session="after_close")]
    created = event_service.create_set({"kind": "earnings", "text": text(*events), "title": None,
                                        "request_id": "s3-test", "analyze": True, "n": 3,
                                        "benchmark": None})
    assert created["set"]["tickers"] == ["AAPL", "MSFT"]
    planner.plan_tick()
    yahoo = CountingYahoo()
    run_market(yahoo)
    assert sorted(call[1] for call in yahoo.calls) == ["AAPL", "MSFT"]
    aapl = next(call for call in yahoo.calls if call[1] == "AAPL")
    # The frozen publication window includes ten sessions and its prior close.
    assert aapl[2] == str(date(2024, 4, 17) - timedelta(days=31)) and aapl[3] == str(today)
    view = event_service.get_analysis(created["analysis"]["analysis_id"])
    assert view["status"] == "SUCCEEDED" and view["n"] == 3
    assert view["date_sources"] == {"ai": 3}
    results = {t["symbol"]: t["result"] for t in view["tickers"]}
    assert results["AAPL"]["event_count"] == 2 and results["MSFT"]["event_count"] == 1
    assert all(row["date_source"] == "ai" and row["date_check"]["status"] == "unchecked"
               for result in results.values() for row in result["rows"])
    import csv
    import io

    exported = list(csv.DictReader(io.StringIO(event_service.export_analysis(view["id"]).lstrip("\ufeff"))))
    assert len(exported) == 3 and all(row["date_source"] == "ai" and row["date_check"] == "unchecked"
                                     for row in exported)
    assert results["AAPL"]["rows"][0]["reaction_date"] == "2024-05-03"
    assert [q["fiscal_quarter"] for q in results["AAPL"]["quarters"]] == [2, 3]
    filtered = TestClient(app).get(f"/api/v1/events/analyses/{view['id']}?quarter=3")
    assert filtered.status_code == 200
    selected = next(item["result"] for item in filtered.json()["tickers"] if item["symbol"] == "AAPL")
    assert selected["event_count"] == 1 and selected["rows"][0]["fiscal_quarter"] == 3
    assert Decimal(selected["summary"]["reaction"]["median"]) == Decimal(selected["rows"][0]["windows"]["reaction"]["value"])
    assert len(yahoo.calls) == 2
    assert TestClient(app).get(f"/api/v1/events/analyses/{view['id']}?quarter=5").status_code == 422
    # Within 24 hours another analysis of the same set downloads nothing.
    again = event_service.create_analysis(created["set"]["id"], {"request_id": str(uuid.uuid4()),
                                                                 "benchmark": None})
    planner.plan_tick()
    run_market(yahoo)
    assert len(yahoo.calls) == 2
    assert event_service.get_analysis(again["analysis_id"])["status"] == "SUCCEEDED"
    from iirp.db import session
    with session() as s:
        assert s.scalar(select(func.count()).select_from(Job).where(Job.kind == "market_history")) == 2
    # Saved sets survive edits; the analysis keeps its frozen events.
    event_service.update_set(created["set"]["id"], {"title": "Renamed", "text": text(events[0])})
    assert event_service.get_set(created["set"]["id"])["event_count"] == 1
    assert event_service.get_analysis(again["analysis_id"])["event_count"] == 3
    event_service.delete_set(created["set"]["id"])
    assert event_service.get_analysis(again["analysis_id"])["tickers"]


def test_benchmark_is_fetched_once_and_quick_switches_reuse_analyses():
    from iirp.db import session
    from iirp.models import Security

    for symbol in ("AAPL", "MSFT"):
        seed_security(symbol)
    index = seed_security("^GSPC")
    with session() as s, s.begin():
        s.get(Security, index).instrument = "INDEX"
    events = [earnings(date="2024-05-02"), earnings(ticker="MSFT", date="2024-04-25")]
    created = event_service.create_set({"kind": "earnings", "text": text(*events), "title": None,
                                        "request_id": "s6b-test", "analyze": True, "n": 3})
    analysis_id = created["analysis"]["analysis_id"]
    planner.plan_tick()
    yahoo = CountingYahoo()
    run_market(yahoo)
    # One request per ticker and one for the benchmark, which covers both tickers' dates.
    assert sorted(call[1] for call in yahoo.calls) == ["AAPL", "MSFT", "^GSPC"]
    view = event_service.get_analysis(analysis_id)
    assert view["status"] == "SUCCEEDED" and view["benchmark"] == "^GSPC"
    assert [item["step"] for item in view["progress"]] == ["done", "done"]
    for item in view["tickers"]:
        assert item["result"]["benchmark"] == {"symbol": "^GSPC", "status": "available"}
        assert item["result"]["summary"]["reaction"]["paired_n"] == 1
    # Reuse the already fetched caches with different acquisition times. Results
    # must expire with the oldest input and report each input separately.
    from iirp.models import AnalysisResult, PriceCache, now
    with session() as s, s.begin():
        benchmark_cache = s.scalar(select(PriceCache).where(PriceCache.security_id == index))
        benchmark_cache.fetched_at = now() - timedelta(hours=18)
        benchmark_cache.expires_at = benchmark_cache.fetched_at + timedelta(hours=24)
        early = benchmark_cache.expires_at.isoformat()
        fetched = benchmark_cache.fetched_at.isoformat()
    older_input = event_service.analysis_variant(analysis_id, {"request_id": "older-input", "n": 4})
    planner.plan_tick()
    run_market(yahoo)
    old_view = event_service.get_analysis(older_input["analysis_id"])
    assert len(yahoo.calls) == 3
    assert old_view["freshness"]["price_expires_at"].isoformat() == early
    assert old_view["freshness"]["sources"][0] == {"symbol": "^GSPC", "fetched_at": fetched, "expires_at": early, "local": False}
    assert {source["symbol"] for source in old_view["freshness"]["sources"]} == {"AAPL", "MSFT", "^GSPC"}
    with session() as s:
        assert all(row.expires_at.isoformat() == early for row in s.scalars(
            select(AnalysisResult).where(AnalysisResult.analysis_id == older_input["analysis_id"])))
    # A later wider fetch replaces the benchmark cache. The existing result
    # must still list the acquisition/deletion times of its original inputs.
    from tests.jobs.test_lifecycle import refetch_prices
    with session() as s, s.begin():
        for row in s.scalars(select(AnalysisResult).where(AnalysisResult.analysis_id == analysis_id)):
            row.inputs = {key: value for key, value in row.inputs.items() if key != "price_sources"}
    refetch_prices(index, date(2023, 1, 3), date(2026, 10, 8))
    with TestClient(app, headers=HEADERS) as client:
        response = client.get(f"/api/v1/events/analyses/{older_input['analysis_id']}")
        assert response.status_code == 200
        assert response.json()["freshness"]["sources"] == old_view["freshness"]["sources"]
        legacy = client.get(f"/api/v1/events/analyses/{analysis_id}")
        assert legacy.status_code == 200
        assert legacy.json()["freshness"]["sources"] == view["freshness"]["sources"]
    # Another n, then back: the second switch reopens the first analysis.
    wider = event_service.analysis_variant(analysis_id, {"request_id": "v1", "n": 5})
    assert not wider["reused"]
    back = event_service.analysis_variant(wider["analysis_id"], {"request_id": "v2", "n": 3})
    assert back["reused"] and back["analysis_id"] == analysis_id
    plain = event_service.analysis_variant(analysis_id, {"request_id": "v3", "benchmark": None})
    planner.plan_tick()
    run_market(yahoo)
    assert len(yahoo.calls) == 3
    assert event_service.get_analysis(plain["analysis_id"])["benchmark"] is None
    assert event_service.get_analysis(wider["analysis_id"])["n"] == 5
    stats = event_service.export_analysis(analysis_id, "stats").lstrip("\ufeff").splitlines()
    # Each ticker: all events, its one quarter and its surprise and guidance groups (no data), four windows each.
    assert stats[0].startswith("ticker,group,window,n_sessions,benchmark,sector_etf,sector_source,sector_mode,sector_fallback,sector_reason,n,median") and len(stats) == 1 + 2 * 4 * 4
    detail = event_service.export_analysis(analysis_id, "detail").lstrip("\ufeff").splitlines()
    assert len(detail) == 3 and ",^GSPC," in detail[1]


def test_api_validates_saves_and_reports_field_errors():
    with TestClient(app) as client:
        bad = client.post("/api/v1/events/validate", headers=HEADERS,
                          json={"kind": "earnings", "text": text(earnings(session="night"))}).json()
        assert not bad["valid"] and bad["errors"][0] == {
            "index": 1, "field": "session", "message": bad["errors"][0]["message"]}
        good = client.post("/api/v1/events/validate", headers=HEADERS,
                           json={"kind": "earnings", "text": text(earnings())}).json()
        assert good["valid"] and good["events"][0]["reaction_date"] == "2024-05-03"
        rejected = client.post("/api/v1/events/sets", headers=HEADERS,
                               json={"kind": "earnings", "text": text(earnings(session="night"))})
        assert rejected.status_code == 422
        assert "第 1 条 发布时间（session）：" in zh(rejected.json()["detail"])
        saved = client.post("/api/v1/events/sets", headers=HEADERS,
                            json={"kind": "custom", "text": text({"ticker": "AAPL", "date": "2024-06-10",
                                  "session": "during", "name": "WWDC 2024"})})
        assert saved.status_code == 201
        listed = client.get("/api/v1/events/sets", params={"kind": "custom"}).json()["items"]
        assert [item["id"] for item in listed] == [saved.json()["set"]["id"]]
        prompt = client.put("/api/v1/events/prompts/custom", headers=HEADERS, params={"language": "zh"},
                            json={"text": "我的模板"}).json()
        assert prompt["text"] == "我的模板" and not prompt["is_default"]
        assert client.get("/api/v1/events/defaults").json()["window_sessions"]["earnings"] == 5


def test_daily_window_accepts_url_numbers_and_rejects_other_presets():
    seed_security('AAPL')
    created=event_service.create_set({'kind':'earnings','text':text(earnings()),'title':None,
                                    'request_id':'daily-url','analyze':True,'n':5,'benchmark':None})
    planner.plan_tick()
    run_market(CountingYahoo())
    client=TestClient(app)
    for n in (3,5,10):
        response=client.get(f"/api/v1/events/analyses/{created['analysis']['analysis_id']}?daily_n={n}")
        assert response.status_code==200
        assert response.json()['tickers'][0]['result']['daily']['n']==n
    assert client.get(f"/api/v1/events/analyses/{created['analysis']['analysis_id']}?daily_n=4").status_code==422


@pytest.mark.parametrize("kind", ["custom", "earnings"])
@pytest.mark.parametrize("symbol, standard", [("ALIAS", "CANON"), ("RVB.A", "RVBCANON"), ("BRK.B", "BRK-B")])
def test_event_analysis_freezes_canonical_symbols_and_preserves_source(kind, symbol, standard):
    from iirp.db import session
    from iirp.models import AnalysisRequest, RequestScope, Security, SecurityIdentifier

    with session() as s, s.begin():
        canonical = Security(symbol=standard, status="VERIFIED", calendar="XNYS", currency="USD")
        s.add(canonical)
        s.flush()
        canonical_id = canonical.id
        s.add(SecurityIdentifier(security_id=canonical.id, provider="yfinance", symbol=symbol, valid_from=date(2000, 1, 1)))
    created = event_service.create_set({"kind": kind, "text": text(earnings(ticker=symbol)),
                                        "request_id": str(uuid.uuid4()), "analyze": True, "benchmark": None, "sector_benchmark": None})
    assert created["set"]["events"][0]["ticker"] == symbol
    with session() as s:
        original_params = s.get(AnalysisRequest, created["analysis"]["analysis_id"]).params
        assert original_params["events"][0]["ticker"] == standard
        initial_scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == created["analysis"]["batch_id"]))
        assert (initial_scope.symbol, initial_scope.security_id) == (standard, canonical_id)
    from tests.jobs.test_lifecycle import seed_prices

    seed_prices(canonical_id, date(2024, 4, 1), date(2024, 6, 1), wide=True)
    again = event_service.create_analysis(created["set"]["id"], {"request_id": str(uuid.uuid4()), "n": 3, "benchmark": None, "sector_benchmark": None})
    # Old analyses may still freeze the original spelling; both switches and
    # refresh must resolve it again without creating another security or job.
    with session() as s, s.begin():
        original = s.get(AnalysisRequest, created["analysis"]["analysis_id"])
        original.params = {**original.params, "events": parse_events(text(earnings(ticker=symbol)), kind)}
    variant = event_service.analysis_variant(original.id, {"request_id": str(uuid.uuid4()), "n": 4})
    with session() as s, s.begin():
        repeated = event_service.repeat_analysis(s, s.get(AnalysisRequest, original.id), str(uuid.uuid4()))
        refreshed = {"analysis_id": repeated.id}
        s.get(AnalysisRequest, original.id).params = original_params
    planner.plan_tick()
    with session() as s:
        for made in [again, variant, refreshed]:
            request = s.get(AnalysisRequest, made["analysis_id"])
            assert request.params["events"][0]["ticker"] == standard
            scopes = list(s.scalars(select(RequestScope).where(RequestScope.batch_id == request.batch_id)))
            assert [(scope.symbol, scope.security_id) for scope in scopes] == [(standard, canonical_id)]
        assert not s.scalar(select(Security).where(Security.symbol == symbol))
        assert s.scalar(select(func.count()).select_from(Job)) == 0


def test_twenty_one_event_tickers_save_and_rerun_without_a_seasonal_limit():
    events = [earnings(ticker=f"STOCK{i}") for i in range(21)]
    created = event_service.create_set({"kind": "custom", "text": text(*events),
                                        "request_id": str(uuid.uuid4()), "analyze": True, "benchmark": None, "sector_benchmark": None})
    assert len(created["set"]["tickers"]) == 21
    again = event_service.create_analysis(created["set"]["id"], {"request_id": str(uuid.uuid4()), "n": 3, "benchmark": None, "sector_benchmark": None})
    assert len(event_service.get_analysis(again["analysis_id"])["tickers"]) == 21


@pytest.mark.parametrize("kind, collision", [("custom", "event"), ("earnings", "event"), ("earnings", "quarter")])
def test_resolved_event_collisions_reject_saves_reruns_variants_and_refresh(kind, collision):
    from iirp.db import session
    from iirp.models import AnalysisRequest, Batch, EventSet, SecurityIdentifier

    canonical_id = seed_security("CANON")
    rows = [earnings(ticker="ALIAS"), earnings(ticker="CANON",
        **({"date": "2024-05-03", "name": "Another release"} if collision == "quarter" else {}))]
    # Before the alias is known, the source can legitimately have been saved
    # and frozen. Later local identity evidence must be applied on every path.
    created = event_service.create_set({"kind": kind, "text": text(*rows),
        "request_id": str(uuid.uuid4()), "analyze": True, "benchmark": None, "sector_benchmark": None})
    with session() as s, s.begin():
        s.add(SecurityIdentifier(security_id=canonical_id, provider="yfinance", symbol="ALIAS", valid_from=date(2000, 1, 1)))
        before = s.scalar(select(func.count()).select_from(Batch))
    expected = "duplicate_event" if collision == "event" else "duplicate_quarter"
    with TestClient(app, headers=HEADERS) as client:
        for analyze in (False, True):
            rejected = client.post("/api/v1/events/sets", json={"kind": kind, "text": text(*rows), "analyze": analyze})
            assert rejected.status_code == 422 and expected in rejected.text
        updated = client.put(f"/api/v1/events/sets/{created['set']['id']}", json={"text": text(*rows)})
        assert updated.status_code == 422 and expected in updated.text
        rerun = client.post(f"/api/v1/events/sets/{created['set']['id']}/analyses", json={"request_id": str(uuid.uuid4())})
        assert rerun.status_code == 422 and expected in rerun.text
        variant = client.post(f"/api/v1/events/analyses/{created['analysis']['analysis_id']}/variant", json={"request_id": str(uuid.uuid4()), "n": 4})
        assert variant.status_code == 422 and expected in variant.text
    with session() as s, s.begin():
        with pytest.raises(EventInputError, match=expected):
            event_service.repeat_analysis(s, s.get(AnalysisRequest, created["analysis"]["analysis_id"]), str(uuid.uuid4()))
        assert s.scalar(select(func.count()).select_from(Batch)) == before
        assert s.get(EventSet, created["set"]["id"]).events[0]["ticker"] == "ALIAS"


@pytest.mark.parametrize("kind", ["custom", "earnings"])
def test_distinct_events_survive_ticker_resolution_and_keep_sample_counts(kind):
    from iirp.db import session
    from iirp.models import SecurityIdentifier

    from tests.jobs.test_lifecycle import seed_prices

    canonical_id = seed_security("CANON")
    with session() as s, s.begin():
        s.add(SecurityIdentifier(security_id=canonical_id, provider="yfinance", symbol="ALIAS", valid_from=date(2000, 1, 1)))
    seed_prices(canonical_id, date(2024, 4, 1), date(2024, 6, 1), wide=True)
    rows = [earnings(ticker="ALIAS"), earnings(ticker="CANON", name="Other event", fiscal_quarter=3)]
    created = event_service.create_set({"kind": kind, "text": text(*rows), "analyze": True,
        "benchmark": None, "sector_benchmark": None, "n": 3})
    assert created["set"]["event_count"] == 2
    planner.plan_tick()
    view = event_service.get_analysis(created["analysis"]["analysis_id"])
    assert len(view["tickers"]) == 1
    result = view["tickers"][0]["result"]
    assert len(result["rows"]) == 2
    assert result["summary"]["reaction"]["n"] == 2


def test_manual_session_conflict_survives_validation_set_and_analysis():
    seed_security('AAPL')
    note = conflict_note('after_close', '16:41', None, False)
    event = earnings(session='before_open', date_source='sec_yahoo', uncertain=True, note=note)
    with TestClient(app) as client:
        checked = client.post('/api/v1/events/validate', headers=HEADERS,
                              json={'kind': 'earnings', 'text': text(event)}).json()
        assert checked['valid'] and any(issue['field'] == 'uncertain' and
                                      'events.input.source_uncertain' in issue['message']
                                      for issue in checked['warnings'])
        assert checked['events'][0]['note'] == note
        saved = client.post('/api/v1/events/sets', headers=HEADERS,
                            json={'kind': 'earnings', 'text': text(event), 'analyze': True,
                                  'benchmark': None, 'sector_benchmark': None}).json()
        reopened = client.get('/api/v1/events/sets/' + saved['set']['id']).json()['events'][0]
        assert reopened['session'] == 'before_open' and reopened['uncertain'] and reopened['note'] == note
        planner.plan_tick()
        run_market(CountingYahoo())
        result = client.get('/api/v1/events/analyses/' + saved['analysis']['analysis_id']).json()
        row = result['tickers'][0]['result']['rows'][0]
        assert row['session'] == 'before_open' and row['uncertain'] and row['note'] == note
        cleared = {**event, 'session': 'after_close', 'uncertain': False, 'note': None}
        updated = client.put('/api/v1/events/sets/' + saved['set']['id'], headers=HEADERS,
                             json={'text': text(cleared)}).json()
        assert not updated['events'][0]['uncertain'] and updated['events'][0]['note'] is None
        again = event_service.create_analysis(saved['set']['id'],
                    {'request_id': str(uuid.uuid4()), 'benchmark': None, 'sector_benchmark': None})
        planner.plan_tick()
        run_market(CountingYahoo())
        fresh = event_service.get_analysis(again['analysis_id'])['tickers'][0]['result']['rows'][0]
        assert fresh['session'] == 'after_close' and not fresh['uncertain'] and fresh['note'] is None
        frozen = event_service.get_analysis(saved['analysis']['analysis_id'])['tickers'][0]['result']['rows'][0]
        assert frozen['session'] == 'before_open' and frozen['uncertain'] and frozen['note'] == note


# The longest note a user may write, with Chinese and quotes that JSON escapes.
LONG_NOTE = ('原文"盘后"核对 \\ quote "x"；' * 50)[:999] + '止'


def test_conflict_notice_limits_only_the_users_own_note():
    wrapped = conflict_note('after_close', '16:41', LONG_NOTE, True)
    assert len(LONG_NOTE) == 1000 and len(wrapped) > 1000 and wrapped.count('quote') == LONG_NOTE.count('quote')
    [event] = parse_events(text(earnings(session='before_open', uncertain=True, note=wrapped)), 'earnings')
    assert event['note'] == wrapped
    assert read_conflict(event['note']) == {'session': 'after_close', 'time': '16:41', 'note': LONG_NOTE,
                                            'uncertain': True}
    too_long = conflict_note('after_close', '16:41', LONG_NOTE + '!', False)
    assert errors(text(earnings(note=too_long))) == [(1, 'note')]
    # Anything else shaped like a notice is an ordinary note under the same limit.
    forged = json.loads(wrapped)
    forged['params']['time'] = 'later'
    assert errors(text(earnings(note=json.dumps(forged)))) == [(1, 'note')]


@pytest.mark.parametrize("original_uncertain,original_note", [
    (False, None), (True, "Existing evidence"), (False, LONG_NOTE), (True, LONG_NOTE)])
def test_reintroduced_saved_conflict_uses_local_header_and_keeps_frozen_results(original_uncertain, original_note):
    from datetime import datetime, timezone

    from iirp.db import session
    from iirp.models import EarningsSource

    seed_security('AAPL')
    with session() as s, s.begin():
        s.add(EarningsSource(symbol='AAPL', provider='sec_document', key='saved-original',
              data={'accepted_at_header': '2024-05-02T16:41:00-04:00'},
              fetched_at=datetime(2024, 5, 3, tzinfo=timezone.utc)))
        before_jobs = s.scalar(select(func.count()).select_from(Job))
    event = earnings(date_source='sec_yahoo', accession='saved-original',
                     uncertain=original_uncertain, note=original_note, announced_at=None)
    created = event_service.create_set({'kind': 'earnings', 'text': text(event)})
    identifier = created['set']['id']
    analyses = []
    for n, part in enumerate(('before_open', 'after_close', 'before_open', 'after_close'), 2):
        # Submit ordinary normalized event data, with no transient header status or comparison.
        event['session'] = part
        checked = event_service.validate('earnings', text(event))
        assert checked['valid']
        restored = event_service.update_set(identifier, {'text': text(event)})['events'][0]
        assert restored['session'] == part and restored.get('announced_at') is None
        assert restored['source_timing'] == {'session': 'after_close', 'announced_at': '2024-05-02T16:41:00-04:00'}
        assert restored == event_service.get_set(identifier)['events'][0]
        # The returned event saves again unchanged, however long its own note.
        returned = {key: value for key, value in restored.items() if key in FIELDS}
        assert event_service.validate('earnings', text(returned))['valid']
        assert event_service.update_set(identifier, {'text': text(returned)})['events'][0] == restored
        if part == 'before_open':
            note = json.loads(restored['note'])
            assert restored['uncertain'] and note['params']['time'] == '16:41'
            assert note['params']['session']['code'] == 'ui.events.session.after_close'
            assert note['params']['original_note'] == (
                {'code': 'events.dates.original_note', 'params': {'note': original_note}} if original_note else '')
            assert read_conflict(restored['note'])['note'] == original_note
            assert note['params']['original_uncertain'] == original_uncertain
            assert any(w['field'] == 'uncertain' for w in checked['warnings'])
        else:
            assert restored['uncertain'] == original_uncertain and restored['note'] == original_note
        with session() as s:
            assert s.scalar(select(func.count()).select_from(Job)) == before_jobs
        analysis = event_service.create_analysis(identifier, {'request_id': str(uuid.uuid4()),
                    'benchmark': None, 'sector_benchmark': None, 'n': n})
        assert not analysis['reused']
        planner.plan_tick()
        run_market(CountingYahoo())
        with session() as s:
            before_jobs = s.scalar(select(func.count()).select_from(Job))
        fresh = event_service.get_analysis(analysis['analysis_id'])['tickers'][0]['result']['rows'][0]
        assert fresh['session'] == part
        assert fresh['note'] == restored['note'] and fresh['uncertain'] == restored['uncertain']
        analyses.append((analysis['analysis_id'], fresh))
    # Reading an old result never restores or clears a manual conflict from today's header.
    for analysis_id, expected in analyses:
        frozen = event_service.get_analysis(analysis_id)['tickers'][0]['result']['rows'][0]
        assert frozen == expected


@pytest.mark.parametrize("kind, collision", [("custom", "event"), ("earnings", "quarter")])
@pytest.mark.parametrize("order", ["canonical_first", "alias_first"])
def test_resolved_collisions_fail_preflight_in_pasted_order(kind, collision, order):
    from iirp.db import session
    from iirp.messages import decode
    from iirp.models import SecurityIdentifier

    canonical_id = seed_security("CANON")
    with session() as s, s.begin():
        s.add(SecurityIdentifier(security_id=canonical_id, provider="yfinance", symbol="ALIAS",
                                 valid_from=date(2000, 1, 1)))
    # The first row sorts after both duplicates, so saved order and pasted order differ.
    other = {"date": "2024-05-03", "name": "Another release"} if collision == "quarter" else {}
    pair = [earnings(ticker="CANON"), earnings(ticker="ALIAS", **other)]
    rows = [earnings(ticker="OTHER", date="2024-06-03", fiscal_quarter=3),
            *(pair if order == "canonical_first" else pair[::-1])]
    expected = "与第 2 条重复：ALIAS 即 CANON（日期和名称相同）" if collision == "event" \
        else "ALIAS 即 CANON，FY2024 Q2 与第 2 条重复"
    with TestClient(app, headers=HEADERS) as client:
        checked = client.post("/api/v1/events/validate", json={"kind": kind, "text": text(*rows)})
        assert checked.status_code == 200 and checked.json()["valid"] is False
        [problem] = checked.json()["errors"]
        assert problem["index"] == 3 and expected in zh(problem["message"])
        saved = client.post("/api/v1/events/sets", json={"kind": kind, "text": text(*rows)})
    assert saved.status_code == 422
    assert "第 3 条" in zh(saved.json()["detail"]) and expected in zh(saved.json()["detail"])
    # The same spelling twice keeps the plain message.
    same = [earnings(ticker="ALIAS"), earnings(ticker="ALIAS", **other)]
    with pytest.raises(EventInputError) as caught:
        check_events(text(*same), kind, resolve=event_service._standard_codes(None))
    assert not decode(caught.value.errors[0]["message"])["code"].endswith("_alias")


def test_date_sources_count_earnings_events_by_source():
    events = [{"date_source": "sec"}, {"date_source": "ai"}, {"date_source": "sec"}, {}]
    counts = event_service.date_source_counts({"event_kind": "earnings", "events": events})
    assert counts == {"sec": 2, "ai": 2} and list(counts) == ["sec", "ai"]
    assert event_service.date_source_counts({"event_kind": "custom", "events": events}) == {}
