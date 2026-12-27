"""AI dates keep their origin and compare with stored SEC facts without source requests."""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from iirp.api.app import app
from iirp.db import session
from iirp.events import prompts, service
from iirp.events.input import parse_events
from iirp.events.verify import annotate, check
from iirp.models import EarningsSource, Job
from sqlalchemy import func, select

from tests.events.test_ai_json_events import earnings, text
from tests.events.test_earnings_dates import filing
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401


def local():
    return {"start": "2024-05-02", "end": "2024-08-01", "records": [
        {"date": "2024-05-02", "session": "after_close", "announced_at": "2024-05-02T16:05:00-04:00",
         "source_url": "https://www.sec.gov/Archives/"}]}


@pytest.mark.parametrize("day,part,status,apart", [
    ("2024-05-02", "after_close", "match", 0),
    ("2024-05-01", "after_close", "near", 1),
    ("2024-05-03", "after_close", "near", 1),
    ("2024-05-04", "after_close", "review", 2),
    ("2024-05-06", "after_close", "review", 2),
    ("2024-05-02", "before_open", "review", 0),
    ("2024-05-02", "unknown", "review", 0),
])
def test_comparison_uses_exchange_sessions_and_keeps_sec_values(day, part, status, apart):
    result = check(earnings(date=day, session=part), local())
    assert result["status"] == status and result["sessions_apart"] == apart
    assert result["sec_date"] == "2024-05-02" and result["sec_session"] == "after_close"
    session_reason = [] if part == "after_close" else ["session_unknown"] if part == "unknown" else ["session"]
    assert result["reasons"] == ["date"] * (apart > 1) + session_reason


def test_every_review_reason_has_a_status_label():
    import json
    from itertools import product
    from pathlib import Path

    root = Path(__file__).parents[2] / "frontend/src/locales"
    labels = {}
    for day, part in product(("2024-05-02", "2024-05-08"), ("after_close", "before_open", "unknown")):
        reasons = check(earnings(date=day, session=part), local())["reasons"]
        if reasons:
            labels["ui.events.dates.check.review_" + "_".join(reasons)] = reasons
    assert len(labels) == 5
    for language in ("en", "zh"):
        texts = json.loads((root / language / "translation.json").read_text())
        assert all(texts.get(key) for key in labels), language
    zh = json.loads((root / "zh/translation.json").read_text())
    assert zh["ui.events.dates.check.review_date"] == "需核对（日期）"
    assert zh["ui.events.dates.check.review_session"] == "需核对（时段）"
    assert zh["ui.events.dates.check.review_session_unknown"] == "需核对（AI 未给时段）"


def test_local_records_take_the_session_from_the_stored_filing_header():
    from iirp.events import collection
    from iirp.events.verify import local_records

    accession = "0000320193-24-000069"
    url = "https://www.sec.gov/Archives/edgar/data/320193/000032019324000069/0000320193-24-000069.hdr.sgml"
    # The submissions stamp says 16:05; the original header says 08:05 Eastern.
    response = collection.operation("sec_earnings_document", {"url": url}, lambda _: (
        b"<SEC-HEADER>0000320193-24-000069.hdr.sgml : 20240502\n<ACCEPTANCE-DATETIME>20240502080500\n"))
    fetched = datetime(2024, 8, 1, tzinfo=timezone.utc)
    with session() as s, s.begin():
        s.add(EarningsSource(symbol="AAPL", provider="sec_page", key="recent",
                            data={"rows": [filing()]}, fetched_at=fetched))
        s.add(EarningsSource(symbol="AAPL", provider="sec_document", key=accession, fetched_at=fetched,
                            data={k: v for k, v in response.items() if k != "source_documents"}))
    with session() as s:
        record = local_records(s, "AAPL")["records"][0]
        assert record["session"] == "before_open"
        assert record["announced_at"] == "2024-05-02T08:05:00-04:00"
        result = annotate(s, [earnings(date="2024-05-02", session="before_open")])[0]["date_check"]
        assert result["status"] == "match"


def test_local_records_read_only_the_forms_they_use_and_keep_the_result(monkeypatch):
    from iirp.events import verify
    from iirp.events.verify import local_records

    release = filing(day="2024-05-02", clock="16:05:00")
    report = filing(day="2024-05-03", accessionNumber="0000320193-24-000070", form="10-Q", items="",
                    reportDate="2024-03-30")
    notes = [filing(day=f"2024-0{month}-10", accessionNumber=f"0000320193-24-00010{month}",
                    form="424B2", items="") for month in range(1, 4)]
    old = filing(day="2023-11-02", accessionNumber="0000320193-23-000106")
    fetched = datetime(2024, 8, 1, tzinfo=timezone.utc)
    with session() as s, s.begin():
        s.add(EarningsSource(symbol="AAPL", provider="sec_page", key="recent", fetched_at=fetched,
                             data={"rows": [*notes, release, report], "fiscalYearEnd": "0928"}))
        older = [{**notes[0], "filingDate": "2019-06-01"}, old, {"form": "4"}]
        s.add(EarningsSource(symbol="AAPL", provider="sec_page", key="recent-001",
                             fetched_at=fetched, data={"rows": older}))
    reads = []
    monkeypatch.setattr(verify, "_read_records", lambda s, symbol, read=verify._read_records: (
        reads.append(symbol), read(s, symbol))[1])
    with session() as s:
        local = local_records(s, "AAPL")
        # The span starts at the earliest filing of any form; prospectus rows add no release.
        assert local["start"] == "2019-06-01" and local["end"] == "2024-07-31"
        assert [(r["date"], r["fiscal_year"], r["fiscal_quarter"]) for r in local["records"]] == [
            ("2024-05-02", 2024, 2), ("2023-11-02", None, None)]
        local["records"].clear()
        assert len(local_records(s, "AAPL")["records"]) == 2
        assert reads == ["AAPL"]
    accession = release["accessionNumber"]
    with session() as s, s.begin():
        s.add(EarningsSource(symbol="AAPL", provider="sec_document", key=accession,
                             fetched_at=fetched,
                             data={"accepted_at_header": "2024-05-02T08:05:00-04:00"}))
    with session() as s:
        assert local_records(s, "AAPL")["records"][0]["session"] == "before_open"
        assert reads == ["AAPL"] * 2
    with session() as s, s.begin():
        page = s.get(EarningsSource, ("AAPL", "sec_page", "recent"))
        page.fetched_at = datetime(2024, 9, 3, tzinfo=timezone.utc)
    with session() as s:
        assert local_records(s, "AAPL")["end"] == "2024-09-02"
        assert local_records(s, "MSFT") is None
        assert reads == ["AAPL"] * 3
    monkeypatch.setattr(verify, "RECORDS_KEPT", 1)
    with session() as s:
        s.add(EarningsSource(symbol="MSFT", provider="sec_page", key="recent", fetched_at=fetched,
                             data={"rows": [release]}))
        s.flush()
        local_records(s, "MSFT")
        assert list(verify._records) == ["MSFT"]


def test_missing_and_absent_records_are_distinct():
    assert check(earnings(), None)["status"] == "unchecked"
    assert check(earnings(date="2024-07-15"), local())["status"] == "missing"


def test_records_fetched_before_the_release_leave_it_unchecked():
    # Records fetched on 2024-08-01 say nothing about a later release, even with
    # another 2.02 inside the same-quarter window.
    records = local()
    records["records"].append({"date": "2024-07-25", "session": "before_open", "announced_at": None,
                               "source_url": None})
    assert check(earnings(date="2024-08-05", session="after_close"), records)["status"] == "unchecked"
    assert check(earnings(date="2024-07-26", session="before_open"), records)["status"] == "near"


def test_validate_save_and_read_do_not_queue_or_fetch():
    with session() as s, s.begin():
        s.add(EarningsSource(symbol="AAPL", provider="sec_page", key="recent",
                            data={"rows": [filing()]}, fetched_at=datetime(2024, 8, 1, tzinfo=timezone.utc)))
    raw = text(earnings(date="2024-05-06", session="unknown"))
    with TestClient(app) as client:
        value = client.post("/api/v1/events/validate", headers={"x-iirp-client": "web"},
                            json={"kind": "earnings", "text": raw}).json()
        assert value["valid"]
        event = value["events"][0]
        assert event["date_source"] == "ai" and event["date_check"]["status"] == "review"
        assert event["announced_at"] is None
        created = service.create_set({"kind": "earnings", "text": raw})
        saved = service.get_set(created["set"]["id"])["events"][0]
        assert saved["date_check"] == event["date_check"]
        assert saved["date_source"] == "ai" and "announced_at" not in saved
        with session() as s:
            assert s.scalar(select(func.count()).select_from(Job)) == 0
            other = annotate(s, [earnings(ticker="MSFT")])[0]
            assert other["date_check"]["status"] == "unchecked"
    assert parse_events(raw, "earnings")[0]["date_source"] == "ai"


@pytest.mark.parametrize("language", ["en", "zh"])
def test_templates_save_and_restore_independently(language):
    with TestClient(app) as client:
        base = "/api/v1/events/prompts/"
        headers = {"x-iirp-client": "web"}
        for kind in ("earnings", "earnings_context"):
            default = client.get(base + kind, params={"language": language}).json()
            assert default["text"] == prompts.DEFAULTS[(kind, language)]
            response = client.put(base + kind, params={"language": language}, headers=headers,
                                  json={"text": kind + " {{tickers}}"})
            assert response.status_code == 200
        restored = client.delete(base + "earnings", params={"language": language}, headers=headers).json()
        assert restored["is_default"]
        context = client.get(base + "earnings_context", params={"language": language}).json()
        assert not context["is_default"] and context["text"] == "earnings_context {{tickers}}"
        client.delete(base + "earnings_context", params={"language": language}, headers=headers)


def test_date_prompt_requires_release_date_unknown_and_citations():
    english = prompts.DEFAULTS[("earnings", "en")]
    assert "first made public" in english and "use unknown" in english
    assert "every number from a source" in english and "do not make up a clock time" in english
    assert "{{confirmed_dates}}" not in english


def test_ai_unknown_publication_day_and_filters():
    from datetime import date

    from iirp.analysis.event_windows import analyze_events, project_result

    from tests.events.test_ai_json_events import BARS

    event = earnings(date="2024-06-08", session="unknown", date_source="ai")
    result = analyze_events([event], BARS, n=2, cutoff=date(2024, 6, 12), kind="earnings")
    assert result["rows"][0]["publication"]["zero_date"] == "2024-06-10"
    assert result["rows"][0]["publication"]["shifted"]
    assert result["rows"][0]["announced_at"] is None
    for part in ("before_open", "after_close"):
        assert not project_result(result, session=part)["rows"]
    assert len(project_result(result)["rows"]) == 1


def test_only_explicit_8k_request_creates_a_batch(monkeypatch):
    from iirp.events import collection
    from iirp.models import Batch

    monkeypatch.setattr(collection, "configured", lambda: True)
    service.validate("earnings", text(earnings(ticker="MSFT")))
    with session() as s:
        assert s.scalar(select(func.count()).select_from(Batch)) == 0
    with TestClient(app) as client:
        response = client.post("/api/v1/events/earnings-dates", headers={"x-iirp-client": "web"},
                               json={"symbol": "MSFT", "years": 8})
        assert response.status_code == 202
    with session() as s:
        assert s.scalar(select(func.count()).select_from(Batch)) == 1


@pytest.mark.parametrize("years_back,day,years", [(0, "03-15", 1), (1, "12-31", 1), (3, "06-30", 3), (40, "01-02", 30)])
def test_an_8k_check_reaches_back_to_the_earliest_ai_date(monkeypatch, years_back, day, years):
    from iirp.events import collection
    from iirp.events.dates import ET
    from iirp.models import Batch, now

    monkeypatch.setattr(collection, "configured", lambda: True)
    today = now().astimezone(ET).date()
    since = f"{today.year - years_back}-{day}"
    with TestClient(app) as client:
        response = client.post("/api/v1/events/earnings-dates", headers={"x-iirp-client": "web"},
                               json={"symbol": "MSFT", "since": since})
        assert response.status_code == 202
    with session() as s:
        batch = s.get(Batch, response.json()["batch_id"])
        assert batch.params["historical_years"] == years
        assert str(batch.params["start_date"]) == f"{today.year - years}-01-01"
        if years_back <= 30:
            assert str(batch.params["start_date"]) <= since
        assert s.scalar(select(func.count()).select_from(Batch)) == 1
        # Still the ordinary planned fetch: nothing is requested until the worker runs it.
        assert s.scalar(select(func.count()).select_from(Job)) == 0


def test_fiscal_quarter_identifies_a_release_even_when_the_ai_date_is_far_away():
    records = local()
    records["records"][0].update(fiscal_year=2024, fiscal_quarter=2)
    result = check(earnings(date="2024-07-15"), records)
    assert result["status"] == "review" and result["reasons"] == ["date"]
    assert result["sec_date"] == "2024-05-02" and result["sessions_apart"] > 1


def test_an_earlier_release_of_the_same_quarter_does_not_hide_the_nearer_one():
    records = local()
    records["records"][0].update(fiscal_year=2024, fiscal_quarter=2)
    # A release of another quarter lies nearby and must not be taken for this one.
    records["records"].append({"date": "2024-04-02", "session": "before_open", "fiscal_year": 2024,
                               "fiscal_quarter": 1, "announced_at": None, "source_url": None})
    result = check(earnings(date="2024-05-03", fiscal_year=2024, fiscal_quarter=2), records)
    assert result["status"] == "near" and result["sec_date"] == "2024-05-02"
    # An earlier release labelled with the same quarter must lose to the nearer, unlabelled one.
    unlabeled = local()
    unlabeled["records"].append({"date": "2024-04-02", "session": "before_open", "fiscal_year": 2024,
                                 "fiscal_quarter": 2, "announced_at": None, "source_url": None})
    result = check(earnings(date="2024-05-03", fiscal_year=2024, fiscal_quarter=2), unlabeled)
    assert result["status"] == "near" and result["sec_date"] == "2024-05-02"


def test_manual_header_comparison_requires_exact_source_identity_and_keeps_warning_indices():
    with session() as s, s.begin():
        s.add(EarningsSource(symbol='AAPL', provider='sec_document', key='saved-original',
              data={'accepted_at_header': '2024-05-02T16:41:00-04:00'},
              fetched_at=datetime(2024, 5, 3, tzinfo=timezone.utc)))
    edited = earnings(date='2024-06-03', session='before_open', fiscal_year=None, fiscal_quarter=None,
                      accession='saved-original', date_source='sec_yahoo')
    earlier = earnings(date='2024-04-01', fiscal_year=None, fiscal_quarter=None)
    result = service.validate('earnings', text(edited, earlier))
    assert [e['date'] for e in result['events']] == ['2024-04-01', '2024-06-03']
    assert [w['index'] for w in result['warnings'] if w['field'] == 'uncertain'] == [1]
    assert result['events'][1]['source_timing']['session'] == 'after_close'
    for change in ({'ticker': 'MSFT'}, {'accession': 'unrelated'}, {'date_source': 'yahoo'}):
        other = service.validate('earnings', text({**edited, **change}))['events'][0]
        assert not other.get('uncertain') and not other.get('source_timing')
