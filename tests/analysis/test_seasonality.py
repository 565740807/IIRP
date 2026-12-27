"""A stock's seasonality: the monthly study of the long-term store, read locally.

The bars are synthetic but deterministic: every session's open and close come
from its position in the calendar, so a month's open → close change is known
from its first open and last close. The reference result is the monthly
analysis's own input path: the long-term series copied into an analysis cache
(``materialize``), read with the job's bar reader and computed by the research
engine; the seasonality read must equal it cell by cell.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from iirp.analysis.calendar import ET, sessions
from iirp.analysis.dependencies import research_ranges
from iirp.analysis.research import compute_research
from iirp.analysis.seasonality import seasonality
from iirp.db import session
from iirp.market import long_prices
from iirp.market.cache import price_bars
from iirp.messages import decode
from iirp.models import Batch, Job, LongPriceBar, LongPriceSeries, Security, SourceObservation, now
from sqlalchemy import func, select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

# Wednesday after the close: October 2026 runs, November has not begun.
AT = datetime(2026, 10, 28, 18, tzinfo=ET)


def price(index: int, shift: int) -> Decimal:
    return Decimal(100 + (index * 7 + shift) % 41) + Decimal(index % 13) / 10


def store(symbol: str, first: date, last: date = date(2026, 10, 28), *, active=True) -> str:
    days = sessions(first, last)
    with session() as s, s.begin():
        security = Security(symbol=symbol, instrument="EQUITY", calendar="XNYS", status="VERIFIED")
        s.add(security)
        s.flush()
        series = LongPriceSeries(symbol=symbol, security_id=security.id,
                                 retain_from=date(2016, 1, 1), start_date=days[0],
                                 end_date=days[-1], complete_through=days[-1], fetched_at=now(),
                                 needs_full=False, active=active, details={})
        s.add(series)
        s.flush()
        for index, day in enumerate(days):
            opening, closing = price(index, 0), price(index, 19)
            s.add(LongPriceBar(cache_id=series.id, session_date=day, open=opening, close=closing,
                               high=max(opening, closing) + 1, low=min(opening, closing) - 1,
                               status="VALID"))
        return series.id


def analysis_reference(series_id: str, cutoff: date) -> dict:
    """The monthly analysis's computation of the same series, through its cache copy."""
    params = {"kind": "monthly", "historical_years": 10, "cutoff_date": cutoff.isoformat(),
              "current_year": 2026, "calendar": "XNYS"}
    with session() as s, s.begin():
        row = s.get(LongPriceSeries, series_id)
        # From the first compared year, whatever year the test runs in.
        copy = long_prices.materialize(s, row, start=date(2016, 1, 1))
        bars, _ = price_bars(s, row.security_id, copy.id, ranges=research_ranges(params))
    return compute_research(params, bars, today=cutoff)


def read(symbol: str) -> dict:
    with session() as s:
        return seasonality(s, symbol, at=AT)


def test_every_cell_and_count_equals_the_monthly_analysis():
    series_id = store("AAA", date(2016, 1, 1))
    result = read("aaa")
    reference = analysis_reference(series_id, date(2026, 10, 28))
    assert result["status"] == "available" and result["cutoff_date"] == "2026-10-28"
    assert result["historical_years"] == list(range(2016, 2026))
    assert [row["year"] for row in result["years"]] == list(range(2026, 2015, -1))
    for period in reference["periods"]:
        month = period["month"]
        summary = result["months"][month - 1]
        assert (summary["n"], summary["up"], summary["median"]) == (
            period["stats"]["n"], period["stats"]["up"], period["stats"]["median"])
        for candle in period["years"]:
            row = next(item for item in result["years"] if item["year"] == candle["year"])
            cell = row["cells"][month - 1]
            assert (cell["month"], cell["status"], cell["change"]) == (
                month, candle["status"], candle["change"])
    assert result["this_month"] == result["months"][9] and result["this_month"]["n"] == 10
    assert result["next_month"] == result["months"][10]


def test_a_month_is_its_first_open_to_its_last_close():
    store("AAA", date(2016, 1, 1))
    days = sessions(date(2016, 1, 1), date(2026, 10, 28))
    october = [day for day in days if (day.year, day.month) == (2025, 10)]
    first, last = days.index(october[0]), days.index(october[-1])
    cell = next(row for row in read("AAA")["years"] if row["year"] == 2025)["cells"][9]
    step = Decimal("1e-20")
    expected = price(last, 19) / price(first, 0) - 1
    assert Decimal(cell["change"]).quantize(step) == expected.quantize(step)


def test_the_current_month_runs_and_stays_out_of_the_statistics():
    store("AAA", date(2016, 1, 1))
    result = read("AAA")
    current = result["years"][0]
    assert current["current"] and current["year"] == 2026
    assert [cell["status"] for cell in current["cells"]] == ["complete"] * 9 + [
        "in_progress", "not_started", "not_started"]
    assert current["cells"][9]["change"] is not None and current["cells"][10]["change"] is None
    # Ten complete Octobers, 2016–2025; October 2026 is shown but not counted.
    assert result["this_month"]["n"] == 10 and result["next_month"]["n"] == 10
    ytd = result["year_to_date"]
    assert (ytd["status"], ytd["start_date"], ytd["end_date"]) == (
        "available", "2025-12-31", "2026-10-28")


def test_a_stock_younger_than_ten_years_counts_the_years_it_has():
    series_id = store("NEW", date(2021, 3, 15))
    result = read("NEW")
    reference = analysis_reference(series_id, date(2026, 10, 28))
    assert result["this_month"]["n"] == 5 == reference["periods"][9]["stats"]["n"]
    # March 2021 lacks its first open; earlier years have no bars at all.
    by_year = {row["year"]: row["cells"] for row in result["years"]}
    assert by_year[2021][2]["status"] == "incomplete" and by_year[2021][3]["status"] == "complete"
    assert {cell["status"] for cell in by_year[2019]} == {"no_data"}
    assert result["months"][2]["n"] == 4 and result["months"][3]["n"] == 5


def test_a_stock_listed_this_year_has_no_year_to_date():
    store("IPO", date(2026, 6, 1))
    result = read("IPO")
    assert result["year_to_date"]["status"] == "before_listing"
    assert result["this_month"] == {"month": 10, "n": 0, "up": 0, "median": None}


def test_an_index_is_read_by_its_own_code():
    store("^GSPC", date(2016, 1, 1))
    from iirp.api.app import app

    with TestClient(app) as client:
        body = client.get("/api/v1/securities/%5EGSPC/seasonality").json()
        assert (body["symbol"], body["status"], len(body["months"])) == ("^GSPC", "available", 12)
        assert client.get("/api/v1/securities/%5EGSPC/classification").status_code == 422


def test_without_long_term_prices_the_read_says_so_and_asks_no_source():
    store("GONE", date(2016, 1, 1), active=False)
    from iirp.api.app import app

    with TestClient(app) as client:
        for symbol in ("NOPE", "GONE"):
            response = client.get(f"/api/v1/securities/{symbol}/seasonality")
            assert response.status_code == 200
            body = response.json()
            assert body["status"] == "no_prices" and body["years"] == []
            assert body["this_month"] is None
            assert body["current_month"] == now().astimezone(ET).month
            assert decode(body["reason"]) == {"code": "seasonality.no_long_prices",
                                              "params": {"symbol": symbol}}
        assert client.get("/api/v1/securities/bad code/seasonality").status_code == 422
    with session() as s:
        for model in (SourceObservation, Job, Batch):
            assert s.scalar(select(func.count()).select_from(model)) == 0


def test_the_cutoff_waits_for_the_final_bar_as_the_monthly_analysis_does(monkeypatch):
    from iirp.analysis import requests
    from iirp.api.schemas import AnalysisInput
    from iirp.market import cache
    from iirp.models import AnalysisRequest

    from tests.clock import set_clock

    # After the close, before the session's daily bar is final: the stock already holds
    # the session, the S&P 500 the previous one.
    before = datetime(2026, 10, 28, 16, 2, tzinfo=ET)
    set_clock(monkeypatch, lambda: before)
    monkeypatch.setattr(cache, "now", lambda: before)
    store("AAA", date(2016, 1, 1))
    store("^GSPC", date(2016, 1, 1), date(2026, 10, 27))
    with session() as s:
        result = seasonality(s, "AAA", at=before)
    created = requests.create_analysis(AnalysisInput(
        request_id="cutoff", tickers=["AAA"], current_year=2026).model_dump())
    with session() as s:
        frozen = s.get(AnalysisRequest, created["id"]).params["cutoff_date"]
    assert result["cutoff_date"] == frozen == "2026-10-27"
    october = result["years"][0]["cells"][9]
    assert october["status"] == "in_progress"
    assert result["year_to_date"]["end_date"] == "2026-10-27"


def test_once_the_bar_is_final_the_card_ends_at_the_latest_saved_session(monkeypatch):
    from iirp.market import cache
    from iirp.market.long_prices import settle_time

    # The monthly analysis would fetch the session now; the card reads only the store.
    final = settle_time(date(2026, 10, 28)) + timedelta(minutes=1)
    monkeypatch.setattr(cache, "now", lambda: final)
    store("AAA", date(2016, 1, 1), date(2026, 10, 27))
    with session() as s:
        result = seasonality(s, "AAA", at=final)
    assert result["cutoff_date"] == "2026-10-27"
    assert result["year_to_date"]["end_date"] == "2026-10-27"
