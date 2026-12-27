"""Calendar event windows through the API: local reads only, kept 24 hours, redone on change."""

from datetime import date, datetime, timedelta

from fastapi.testclient import TestClient
from iirp.analysis import calendar_events
from iirp.analysis.calendar import ET, sessions
from iirp.db import session
from iirp.market import stock_quotes, yahoo
from iirp.messages import decode
from iirp.models import Batch, Job, LongPriceBar, LongPriceSeries, Security, SourceObservation, now
from sqlalchemy import func, select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

DAYS = sessions(date(2015, 1, 1), date(2026, 12, 18))


def store(symbol, days=DAYS):
    """One long-term series whose close rises 0.1% a session, except every seventh."""
    with session() as s, s.begin():
        security = Security(symbol=symbol, instrument="ETF", calendar="XNYS", status="VERIFIED")
        s.add(security)
        s.flush()
        series = LongPriceSeries(symbol=symbol, security_id=security.id, retain_from=days[0],
                                 start_date=days[0], end_date=days[-1], complete_through=days[-1],
                                 fetched_at=now(), needs_full=False, details={})
        s.add(series)
        s.flush()
        close = 100.0
        for index, day in enumerate(days):
            close *= 0.995 if index % 7 == 0 else 1.001
            s.add(LongPriceBar(cache_id=series.id, session_date=day, open=close * 0.999,
                               high=close * 1.004, low=close * 0.996, close=close, status="VALID"))


def app():
    from iirp.api.app import app as application
    return application


def count(model):
    with session() as s:
        return s.scalar(select(func.count()).select_from(model))


def test_reads_use_the_long_term_store_without_any_provider_request(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("calendar events must not call a provider")

    monkeypatch.setattr(yahoo, "fetch_market", forbidden)
    monkeypatch.setattr(stock_quotes, "fetch_stock_quotes", forbidden)
    store("SPY")
    store("QQQ")
    with TestClient(app()) as client:
        overview = client.get("/api/v1/calendar-events")
        assert overview.status_code == 200
        body = overview.json()
        states = {item["symbol"]: item for item in body["symbols"]}
        assert states["SPY"]["status"] == "available" and states["SPY"]["first_year"] == 2015
        assert states["^GSPC"]["status"] == "not_kept"
        assert decode(states["^GSPC"]["message"]) == {
            "code": "analysis.calendar_not_kept", "params": {"symbol": "^GSPC"}}
        # The built-in groups first, then those of the optional features installed.
        keys = [group["key"] for group in body["groups"]]
        assert keys[:3] == ["holiday", "season", "options"]
        assert keys == [group.key for group in calendar_events.groups()]
        christmas = next(event for event in body["groups"][0]["events"] if event["key"] == "christmas")
        assert [cell["symbol"] for cell in christmas["cells"]] == ["SPY", "QQQ"]
        stats = christmas["cells"][0]["stats"]
        assert stats["n"] == 11 and stats["baseline"]["length"] == 6
        assert stats["small_sample"] is False and stats["vol_ratio"] is not None
        detail = client.get("/api/v1/calendar-events/christmas", params={"symbols": "spy"})
        assert detail.status_code == 200
        (result,) = detail.json()["results"]
        assert result["symbol"] == "SPY" and len(result["windows"]) == 11
        latest = result["windows"][0]
        assert latest["label"] == "2025" and latest["bars"]["lead"] == 3
        assert len(latest["bars"]["candles"]) == 12
        assert {"date": "2025-12-25", "kind": "closed"} in latest["bars"]["marks"]
        assert result["single_days"]["before"]["n"] == 11 and result["barometer"] is None
        assert len(result["path"]) == 6
        january = client.get("/api/v1/calendar-events/january", params={"symbols": "QQQ"}).json()
        assert january["results"][0]["barometer"]["up"]["n"] >= 1
        quad = client.get("/api/v1/calendar-events/quad_witching", params={"symbols": "SPY"}).json()
        windows = quad["results"][0]["windows"]
        assert sum(window["bars"] is not None for window in windows) == calendar_events.SHOWN
        assert {"date": "2026-12-18", "kind": "expiry"} in windows[0]["bars"]["marks"]
        assert client.get("/api/v1/calendar-events/nothing").status_code == 404
        assert client.get("/api/v1/calendar-events", params={"symbols": "A,B,C,D,E"}).status_code == 422
    assert count(SourceObservation) == 0
    assert count(Job) == 0 and count(Batch) == 0


def test_a_computation_is_kept_24_hours_and_redone_when_the_store_changes():
    store("SPY")
    at = datetime(2026, 12, 19, 10, tzinfo=ET)
    with session() as s:
        first = calendar_events.read_overview(s, ["SPY"], at=at)
        again = calendar_events.read_event(s, "santa_rally", ["SPY"], at=at + timedelta(hours=2))
        assert again["computed_at"] == first["computed_at"] == at
        assert first["expires_at"] == at + timedelta(hours=24)
        later = calendar_events.read_overview(s, ["SPY"], at=at + timedelta(hours=24, minutes=1))
        assert later["computed_at"] == at + timedelta(hours=24, minutes=1)
    with session() as s, s.begin():
        s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "SPY")).generation += 1
    with session() as s:
        changed = calendar_events.read_overview(s, ["SPY"], at=at + timedelta(hours=25))
        assert changed["computed_at"] == at + timedelta(hours=25)


def test_the_upcoming_windows_and_a_running_one():
    store("SPY")
    with session() as s:
        saturday = calendar_events.read_overview(s, ["SPY"], at=datetime(2026, 12, 19, 10, tzinfo=ET))
        events = {event["key"]: event for group in saturday["groups"] for event in group["events"]}
        assert events["christmas"]["next"]["upcoming"] and not events["christmas"]["next"]["running"]
        assert events["christmas"]["next"]["starts_in_days"] == 3
        assert not events["september"]["next"]["upcoming"]
        # The quarter's expiration week ended on the cutoff: complete, not running.
        assert events["quad_witching"]["cells"][0]["running"] is None
        assert saturday["cutoff_date"] == date(2026, 12, 18)
    with session() as s, s.begin():
        series = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "SPY"))
        for day in sessions(date(2026, 12, 21), date(2026, 12, 23)):
            s.add(LongPriceBar(cache_id=series.id, session_date=day, open=150, high=151, low=149,
                               close=150, status="VALID"))
        series.complete_through = series.end_date = date(2026, 12, 23)
        series.generation += 1
    with session() as s:
        running = calendar_events.read_overview(s, ["SPY"], at=datetime(2026, 12, 23, 18, tzinfo=ET))
        events = {event["key"]: event for group in running["groups"] for event in group["events"]}
        cell = events["christmas"]["cells"][0]
        assert events["christmas"]["next"]["running"]
        assert cell["running"]["sessions"] == 2 and cell["running"]["length"] == 6
        assert cell["stats"]["last_year"] == 2025


def test_a_guest_reads_a_code_kept_only_for_the_owner_as_absent(monkeypatch):
    from iirp.market import long_prices

    store("WAT")
    store("OLD")
    with session() as s, s.begin():
        watched = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "WAT"))
        watched.details = {long_prices.WATCHED: True}
        s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "OLD")).active = False
    at = datetime(2026, 12, 19, 10, tzinfo=ET)
    with session() as s:
        owner = calendar_events.read_overview(s, ["WAT", "OLD"], at=at)
        assert [item["status"] for item in owner["symbols"]] == ["available", "not_kept"]
        monkeypatch.setattr(long_prices, "for_guest", lambda: True)
        guest = calendar_events.read_overview(s, ["WAT"], at=at)
        assert guest["symbols"][0]["status"] == "not_kept"
        assert all(not event["cells"] for group in guest["groups"] for event in group["events"])


def add_bars(days, close=150.0):
    with session() as s, s.begin():
        series = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "SPY"))
        for day in days:
            s.add(LongPriceBar(cache_id=series.id, session_date=day, open=close, high=close + 1,
                               low=close - 1, close=close, status="VALID"))
        series.complete_through = series.end_date = days[-1]
        series.generation += 1


def christmas(at):
    with session() as s:
        overview = calendar_events.read_overview(s, ["SPY"], at=at)
        detail = calendar_events.read_event(s, "christmas", ["SPY"], at=at)
    event = next(event for group in overview["groups"] for event in group["events"]
                 if event["key"] == "christmas")
    return overview, event, detail["results"][0]


def test_after_the_close_a_window_reaching_today_waits_for_the_days_bar():
    store("SPY", DAYS + sessions(date(2026, 12, 21), date(2026, 12, 22)))
    # Wednesday 16:30: the session has closed, its bar is not saved yet.
    overview, event, result = christmas(datetime(2026, 12, 23, 16, 30, tzinfo=ET))
    assert overview["cutoff_date"] == date(2026, 12, 22)
    assert overview["symbols"][0]["through"] == date(2026, 12, 22)
    assert event["next"]["running"]
    assert event["cells"][0]["running"]["sessions"] == 1
    assert result["windows"][0]["label"] == "2026" and result["windows"][0]["running"]
    # The window's last day: still running until its bar is saved, then counted.
    add_bars(sessions(date(2026, 12, 23), date(2026, 12, 29)))
    for hour, minute in ((16, 30), (18, 0)):
        _, event, _ = christmas(datetime(2026, 12, 30, hour, minute, tzinfo=ET))
        assert event["cells"][0]["running"]["sessions"] == 5
        assert event["cells"][0]["stats"]["last_year"] == 2025
    add_bars([date(2026, 12, 30)])
    _, event, result = christmas(datetime(2026, 12, 30, 18, tzinfo=ET))
    assert event["cells"][0]["running"] is None
    assert event["cells"][0]["stats"]["last_year"] == 2026 and event["cells"][0]["stats"]["n"] == 12
    assert result["windows"][0]["label"] == "2026" and not result["windows"][0]["running"]


def test_a_code_is_computed_once_while_two_requests_wait(monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor

    store("SPY")
    calls, real = [], calendar_events.compute_symbol

    def slow(bars, *args):
        calls.append(bars.symbol)
        time.sleep(0.5)
        return real(bars, *args)
    monkeypatch.setattr(calendar_events, "compute_symbol", slow)
    at = datetime(2026, 12, 19, 10, tzinfo=ET)

    def read(_):
        with session() as s:
            return calendar_events.read_overview(s, ["SPY"], at=at)["computed_at"]
    with ThreadPoolExecutor(2) as pool:
        made = list(pool.map(read, range(2)))
    assert calls == ["SPY"] and made == [at, at]
    assert calendar_events._building == {}
