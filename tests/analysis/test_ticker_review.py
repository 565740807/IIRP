"""Ticker review is local evidence, not another provider or a batch planner."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from iirp.api.app import app
from iirp.db import session
from iirp.messages import msg
from iirp.models import (
    Batch,
    IndexConstituent,
    Issuer,
    Job,
    PriceCache,
    PriceCacheBar,
    Security,
    SecurityIdentifier,
    now,
)
from sqlalchemy import func, select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401


def security(symbol, **kwargs):
    with session() as s, s.begin():
        row = Security(**{"symbol": symbol, "name": symbol, "status": "VERIFIED", "calendar": "XNYS", "currency": "USD", **kwargs})
        s.add(row)
        s.flush()
        return row.id


def review(text):
    with TestClient(app) as client:
        response = client.post("/api/v1/tickers/check", json={"text": text}, headers={"X-IIRP-Client": "web"})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("text,parts,symbol", [("me ta", "me ta", "META"), ("nfl x", "nfl x", "NFLX"), ("AAPL, me  ta;MSFT", "me  ta", "META"), ("m e ta", "m e ta", "META")])
def test_suggestions_replace_only_a_whitespace_span(text, parts, symbol):
    security(symbol)
    result = review(text)
    suggestion = next(row for row in result["suggestions"] if row["symbol"] == symbol)
    assert suggestion == {"parts": parts, "symbol": symbol, "replacement": text.replace(parts, symbol), "blocking": True}
    assert not result["valid"]
    assert review(symbol)["valid"]


@pytest.mark.parametrize("text", ["me,ta", "me;ta", "me，ta", "me；ta"])
def test_explicit_separators_never_offer_an_ime_join(text):
    security("META")
    assert review(text)["suggestions"] == []


def test_local_identity_sources_alias_validity_and_deduplication():
    identity = security("META")
    security("CURRENT", status="PENDING")
    with session() as s, s.begin():
        s.add(IndexConstituent(index_name="sp500", ticker="BRK.B", name="Class B", updated_at=now()))
        s.add(Issuer(id="0000000001", name="Issuer", ticker="ISS, OTHER"))
        s.add_all([SecurityIdentifier(security_id=identity, provider="yfinance", symbol="CURRENT", valid_from=date(2000, 1, 1)),
                   SecurityIdentifier(security_id=identity, provider="other", symbol="OLD", valid_from=date(2000, 1, 1), valid_to=date(2001, 1, 1)),
                   SecurityIdentifier(security_id=identity, provider="other", symbol="FUTURE", valid_from=now().date()+timedelta(days=1))])
    result = review("brk.b, ISS; META meta CURRENT OLD FUTURE")
    assert [(row["symbol"], row["status"]) for row in result["items"]] == [
        ("BRK-B", "needs_prices"), ("ISS", "needs_prices"), ("META", "needs_prices"), ("OLD", "unknown"), ("FUTURE", "unknown")]
    assert result["valid"]


def test_known_missing_prices_are_not_an_empty_provider_answer():
    identity = security("EMPTY")
    assert review("EMPTY")["valid"]
    with session() as s, s.begin():
        cache = PriceCache(security_id=identity, start_date=date(2020, 1, 1), end_date=date(2020, 1, 2),
                           complete_through=date(2020, 1, 2), expires_at=now()+timedelta(hours=1))
        s.add(cache)
        s.flush()
        cache_id = cache.id
    assert review("EMPTY")["items"][0]["status"] == "no_data"
    assert review("em pty")["suggestions"] == [{"parts": "em pty", "symbol": "EMPTY", "replacement": "EMPTY", "blocking": True}]
    assert not review("EMPTY")["valid"]
    with session() as s, s.begin():
        s.add(PriceCacheBar(cache_id=cache_id, session_date=date(2020, 1, 2), status="VALID", open=10, high=11, low=9, close=10))
    assert review("EMPTY")["items"][0]["status"] == "ready"
    with session() as s, s.begin():
        s.get(PriceCache, cache_id).expires_at = now()-timedelta(seconds=1)
    assert review("EMPTY")["items"][0]["status"] == "needs_prices"


def test_recent_definite_failure_blocks_but_transport_errors_do_not():
    identity = security("AAA")
    with session() as s, s.begin():
        job = Job(kind="market_identity", title="AAA", idempotency_key="test", target={"symbol": "AAA", "security_id": identity},
                  status="FAILED", error=msg("market.identity_fields_missing"))
        s.add(job)
        s.flush()
        job_id = job.id
    assert review("AAA")["items"][0]["status"] == "no_data"
    with session() as s, s.begin():
        s.get(Job, job_id).error = msg("source.yahoo.cooldown")
    assert review("AAA")["valid"]
    with session() as s, s.begin():
        job = s.get(Job, job_id)
        job.error, job.updated_at = msg("market.no_data"), now()-timedelta(days=2)
    assert review("AAA")["valid"]


@pytest.mark.parametrize("status,expected", [("PENDING", "unknown"), ("NEEDS_REVIEW", "unsupported"), ("VERIFIED_MARKET", "unsupported")])
def test_an_unverified_placeholder_is_not_proof_of_a_supported_security(status, expected):
    security("AAA", status=status)
    result = review("AAA")
    assert result["valid"] == (status == "PENDING")
    assert result["items"][0]["status"] == expected


def test_review_never_creates_identities_jobs_or_batches(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("provider call")
    monkeypatch.setattr("iirp.market.yahoo.fetch_market", forbidden)
    security("META")
    def counts():
        with session() as s:
            return [s.scalar(select(func.count()).select_from(model)) for model in [Security, SecurityIdentifier, Job, Batch]]
    before = counts()
    result = review("me ta, ZZZUNKNOWN, bad/format")
    assert [row["status"] for row in result["items"]] == ["unknown", "unknown", "unknown", "invalid"]
    assert counts() == before


def test_empty_input_and_unique_limit():
    assert not review("")["valid"]
    assert len(review(" ".join(["AAPL"]*21))["items"]) == 1
    with TestClient(app) as client:
        response = client.post("/api/v1/tickers/check", json={"text": " ".join(f"S{i}" for i in range(21))}, headers={"X-IIRP-Client": "web"})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "analysis.tickers.limit"


def test_known_fragments_offer_a_nonblocking_join_suggestion():
    for symbol in ["V", "Z", "VZ"]:
        security(symbol)
    ambiguous = review("V Z")
    assert all(row["status"] == "needs_prices" for row in ambiguous["items"])
    assert ambiguous["suggestions"] == [{"parts": "V Z", "symbol": "VZ", "replacement": "VZ", "blocking": False}]
    assert ambiguous["valid"]
    assert review("ME, TA")["valid"]
    assert review("META")["valid"]


def test_usable_local_prices_take_precedence_over_a_recent_failure():
    identity = security("AAA")
    with session() as s, s.begin():
        cache = PriceCache(security_id=identity, start_date=date(2020, 1, 2), end_date=date(2020, 1, 2),
                           complete_through=date(2020, 1, 2), expires_at=now()+timedelta(hours=1))
        s.add(cache)
        s.flush()
        s.add(PriceCacheBar(cache_id=cache.id, session_date=date(2020, 1, 2), status="VALID",
                            open=10, high=11, low=9, close=10))
        s.add(Job(kind="market_history", title="AAA", idempotency_key="test", target={"security_id": identity},
                  status="FAILED", error=msg("market.no_data")))
    result = review("AAA")
    assert result["items"][0]["status"] == "ready"
    assert result["valid"]


@pytest.mark.parametrize("symbol", ["ARKK", "TLT", "SGOV", "NEWSTOCK"])
def test_unlisted_tickers_can_use_the_existing_runtime_identity_path(symbol):
    result = review(symbol)
    assert result["valid"]
    assert result["items"][0]["status"] == "unknown"
    from iirp.analysis import requests
    from iirp.api.schemas import AnalysisInput
    from iirp.jobs import planner

    created = requests.create_analysis(AnalysisInput(request_id="first-use-"+symbol, tickers=[symbol], kind="monthly",
                                                    historical_years=1, benchmark=None, sector_benchmark=None).model_dump(mode="json"))
    planner.plan_tick()
    with session() as s:
        pending = s.scalar(select(Security).where(Security.symbol == symbol))
        assert pending.status == "PENDING"
        jobs = list(s.scalars(select(Job).where(Job.kind == "market_identity")))
        assert len(jobs) == 1 and jobs[0].target["security_id"] == pending.id
        assert s.get(Batch, created["batch_id"]) is not None


def test_event_limit_preserves_one_thousand_events_and_long_inputs():
    text = ", ".join(f"S{i:019d}" for i in range(1000))
    with TestClient(app) as client:
        response = client.post("/api/v1/tickers/check", json={"text": text, "limit": 1000}, headers={"X-IIRP-Client": "web"})
    assert response.status_code == 200
    assert response.json()["valid"]
    assert len(response.json()["items"]) == 1000


def test_real_empty_market_response_is_saved_as_no_data():
    from iirp.jobs.handlers import _persist
    from iirp.messages import decode
    from iirp.storage.objects import save_object

    identity = security("EMPTYRESPONSE")
    with session() as s, s.begin():
        job = Job(kind="market_history", title="EMPTYRESPONSE", idempotency_key="empty-response",
                  target={"symbol": "EMPTYRESPONSE", "security_id": identity,
                          "start_date": "2024-01-02", "end_date": "2024-01-04"}, status="RUNNING")
        s.add(job)
        s.flush()
        source = save_object(b"empty response")
        _persist(s, job, {"records": [], "source": "synthetic"}, {"synthetic": source}, source)
        assert job.status == "PARTIAL"
        assert decode(job.error)["code"] == "market.empty_response"
    result = review("EMPTYRESPONSE")
    assert not result["valid"]
    assert result["items"][0]["status"] == "no_data"


def test_ticker_review_keeps_text_and_request_body_bounded():
    with TestClient(app) as client:
        too_long = client.post("/api/v1/tickers/check", json={"text": "A"*24001, "limit": 1000}, headers={"X-IIRP-Client": "web"})
        too_large = client.post("/api/v1/tickers/check", json={"text": "A"*170000, "limit": 1000}, headers={"X-IIRP-Client": "web"})
    assert too_long.status_code == 422
    assert too_large.status_code == 413
