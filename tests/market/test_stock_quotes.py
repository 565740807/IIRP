"""Visible-stock batching, persistent reuse and stock quote cadence."""

from datetime import date, datetime, time, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from iirp.analysis.calendar import ET
from iirp.db import session
from iirp.jobs.queue import claim, fenced, should_yield_to_manual
from iirp.market import stock_quotes
from iirp.market.stock_quotes import (
    KIND,
    fetch_stock_quotes,
    market_phase,
    overnight_trade,
    overnight_views,
    overnight_window,
    persist_stock_quotes,
    request_stock_quotes,
    shown_extended,
    shown_overnight,
    stock_quote,
    stock_quote_views,
    stock_session,
)
from iirp.models import (
    Batch,
    BatchJob,
    Job,
    MarketQuote,
    RequestScope,
    SourceBudget,
    Subscription,
)
from sqlalchemy import select

from tests.market.test_market_lifecycle import clean_market, market_database  # noqa: F401


def at(value):
    return datetime.fromisoformat(value)


@pytest.mark.parametrize(("instant", "period", "due"), [
    ("2026-10-07T15:00:00+00:00", "regular", "2026-10-07T15:01:00+00:00"),
    ("2026-10-07T12:00:00+00:00", "pre", "2026-10-07T12:05:00+00:00"),
    ("2026-10-07T21:00:00+00:00", "post", "2026-10-07T21:05:00+00:00"),
    ("2026-10-10T15:00:00+00:00", "closed", "2026-10-12T08:00:00+00:00"),
    # Black Friday closes at 13:00 Eastern, not at the ordinary 16:00.
    ("2026-11-27T18:05:00+00:00", "post", "2026-11-27T18:10:00+00:00"),
])
def test_stock_refresh_uses_exchange_sessions(instant, period, due):
    actual_period, actual_due = stock_session(at(instant))
    assert actual_period == period and actual_due == at(due)


def test_closed_quotes_use_regular_close_and_extended_quotes_use_paired_time():
    raw = {"regularMarketPrice": 100, "regularMarketTime": at("2026-10-07T20:00:00+00:00").timestamp(),
           "postMarketPrice": 101, "postMarketTime": at("2026-10-07T21:00:00+00:00").timestamp()}
    extended = stock_quote("SYNTH", raw, at("2026-10-07T21:01:00+00:00"))
    assert extended["value"] == "101" and extended["price_session"] == "post"
    closed = stock_quote("SYNTH", raw, at("2026-10-08T01:00:00+00:00"))
    assert closed["value"] == "100" and closed["as_of"] == "2026-10-07"
    assert closed["status"] == "CLOSED"
    raw["postMarketTime"] = at("2026-10-08T21:00:00+00:00").timestamp()
    assert stock_quote("SYNTH", raw, at("2026-10-07T21:01:00+00:00"))["value"] is None


def snapshot(session, quoted, fetched=None, regular="100"):
    """A saved quote whose price was quoted in the given extended session at ``quoted``."""
    field = "preMarket" if session == "pre" else "postMarket"
    raw = {"regularMarketPrice": regular,
           "regularMarketTime": (quoted - timedelta(hours=1)).timestamp(),
           field + "Price": 94.4, field + "Time": quoted.timestamp()}
    data = stock_quote("SYNTH", raw, fetched or quoted + timedelta(minutes=1))
    assert data["price_session"] == session
    return data


def shown(data, instant):
    extended = shown_extended(data, at(instant))
    return extended and (extended["session"], extended["at"])


def test_extended_prices_show_in_their_own_window_and_carry_after_hours_overnight():
    # Tuesday 2026-10-27 (EDT): a pre-market price only before the open of the same day.
    pre = snapshot("pre", at("2026-10-27T07:55:00-04:00"))
    assert shown(pre, "2026-10-27T08:00:00-04:00") == ("pre", at("2026-10-27T07:55:00-04:00"))
    assert shown_extended(pre, at("2026-10-27T08:00:00-04:00"))["change"] == "-0.056000"
    for instant in ("2026-10-27T10:00:00-04:00", "2026-10-27T17:00:00-04:00",
                    "2026-10-28T08:00:00-04:00"):
        assert shown(pre, instant) is None
    # After hours from the close to 20:00, then until 04:00 the next session day.
    post = snapshot("post", at("2026-10-27T19:58:00-04:00"))
    for instant in ("2026-10-27T19:59:00-04:00", "2026-10-27T22:00:00-04:00",
                    "2026-10-28T03:59:00-04:00"):
        assert shown(post, instant) == ("post", at("2026-10-27T19:58:00-04:00"))
    for instant in ("2026-10-27T15:59:00-04:00", "2026-10-28T04:00:00-04:00",
                    "2026-10-28T10:00:00-04:00", "2026-10-28T17:00:00-04:00"):
        assert shown(post, instant) is None
    # The regular session shows none, and a regular quote has none to show.
    closing = at("2026-10-27T19:00:00+00:00")
    raw = {"regularMarketPrice": 100, "regularMarketTime": closing.timestamp()}
    regular = stock_quote("SYNTH", raw, closing + timedelta(minutes=1))
    assert shown(regular, "2026-10-27T22:00:00-04:00") is None


def test_after_hours_carry_over_weekends_and_holidays_by_the_exchange_calendar():
    friday = snapshot("post", at("2026-10-23T19:58:00-04:00"))
    for instant in ("2026-10-24T12:00:00-04:00", "2026-10-25T23:00:00-04:00",
                    "2026-10-26T03:59:00-04:00"):
        assert shown(friday, instant) == ("post", at("2026-10-23T19:58:00-04:00"))
    assert shown(friday, "2026-10-26T04:00:00-04:00") is None
    # Thursday's after hours are stale by Saturday: Friday had its own.
    thursday = snapshot("post", at("2026-10-22T19:00:00-04:00"))
    assert shown(thursday, "2026-10-24T12:00:00-04:00") is None
    # Thanksgiving (Thursday 11/26) keeps Wednesday's; Friday closes at 13:00 and its after
    # hours start then.
    wednesday = snapshot("post", at("2026-11-25T18:00:00-05:00"))
    for instant in ("2026-11-26T12:00:00-05:00", "2026-11-27T03:59:00-05:00"):
        assert shown(wednesday, instant) == ("post", at("2026-11-25T18:00:00-05:00"))
    assert shown(wednesday, "2026-11-27T14:00:00-05:00") is None
    early = snapshot("post", at("2026-11-27T13:30:00-05:00"))
    assert shown(early, "2026-11-27T14:00:00-05:00") == ("post", at("2026-11-27T13:30:00-05:00"))


def test_extended_windows_follow_eastern_time_across_daylight_saving_changes():
    # Clocks fall back on Sunday 2026-11-01: Monday's pre-market starts at 09:00 UTC, not 08:00.
    friday = snapshot("post", at("2026-10-30T23:30:00+00:00"))
    assert shown(friday, "2026-11-02T08:30:00+00:00") == ("post", at("2026-10-30T23:30:00+00:00"))
    assert shown(friday, "2026-11-02T09:00:00+00:00") is None
    # Friday's after hours end at 20:00 EDT (00:00 UTC); a later price is not Friday's.
    later = {**friday, "source_time": "2026-10-31T00:30:00+00:00"}
    assert shown(later, "2026-11-01T12:00:00+00:00") is None
    monday = snapshot("pre", at("2026-11-02T09:05:00+00:00"))
    assert shown(monday, "2026-11-02T09:10:00+00:00") == ("pre", at("2026-11-02T09:05:00+00:00"))
    # Clocks spring forward on Sunday 2026-03-08: Monday's pre-market starts at 08:00 UTC.
    march = snapshot("post", at("2026-03-07T00:30:00+00:00"))
    assert shown(march, "2026-03-09T07:59:00+00:00") == ("post", at("2026-03-07T00:30:00+00:00"))
    assert shown(march, "2026-03-09T08:00:00+00:00") is None


@pytest.mark.parametrize(("instant", "session"), [
    # Sunday evening opens Monday's overnight hours (the exchanges join at 21:00).
    ("2026-12-06T20:00:00-05:00", "2026-12-07"),
    ("2026-12-06T21:30:00-05:00", "2026-12-07"),
    ("2026-12-07T03:59:00-05:00", "2026-12-07"),
    ("2026-12-07T04:00:00-05:00", None),
    ("2026-12-07T19:59:00-05:00", None),
    ("2026-12-07T20:00:00-05:00", "2026-12-08"),
    # No overnight hours on Friday or Saturday evening, or Sunday before 20:00.
    ("2026-12-04T21:00:00-05:00", None),
    ("2026-12-05T02:00:00-05:00", None),
    ("2026-12-05T22:00:00-05:00", None),
    ("2026-12-06T19:59:00-05:00", None),
    # Not the evening before Christmas (Friday), but the evening before the Christmas Eve half day.
    ("2026-12-24T21:00:00-05:00", None),
    ("2026-12-23T21:00:00-05:00", "2026-12-24"),
    # A holiday's evening opens the next session's hours (Thanksgiving, Martin Luther King Jr. Day).
    ("2026-11-26T21:00:00-05:00", "2026-11-27"),
    ("2027-01-17T21:00:00-05:00", None),
    ("2027-01-18T21:00:00-05:00", "2027-01-19"),
    # Eastern time across the daylight saving changes (Sunday 2026-11-01 and 2027-03-14).
    ("2026-11-02T01:30:00+00:00", "2026-11-02"),
    ("2027-03-15T00:30:00+00:00", "2027-03-15"),
])
def test_overnight_hours_run_from_20_00_before_a_session_to_04_00(instant, session):
    actual = overnight_window(at(instant))
    if session is None:
        assert actual is None
        return
    day = date.fromisoformat(session)
    start = datetime.combine(day - timedelta(days=1), time(20), tzinfo=ET)
    assert actual == (start, datetime.combine(day, time(4), tzinfo=ET), day)
    # In Eastern time whatever the offset: 20:00 EST in November, 20:00 EDT in March.
    assert actual[0].astimezone(ET).hour == 20 and actual[1].astimezone(ET).hour == 4


@pytest.mark.parametrize(("instant", "phase"), [
    ("2026-12-07T10:00:00-05:00", "regular"),
    ("2026-12-07T05:00:00-05:00", "pre"),
    ("2026-12-07T17:00:00-05:00", "post"),
    ("2026-12-07T22:00:00-05:00", "overnight"),
    ("2026-12-06T21:30:00-05:00", "overnight"),
    ("2026-12-04T21:00:00-05:00", "closed"),
    ("2026-12-05T12:00:00-05:00", "closed"),
])
def test_the_market_phase_names_the_overnight_hours_and_keeps_the_quote_cadence(instant, phase):
    assert market_phase(at(instant)) == phase
    # Fetching, fills and calculations keep the session's own period: closed overnight.
    assert stock_session(at(instant))[0] == ("closed" if phase == "overnight" else phase)


# Recorded 2026-12-04 at 04:51 Eastern from Yahoo's quote endpoint with the overnight fields (the
# pre-market price, and the last trade of the overnight hours that ended at 04:00).
RECORDED = {"symbol": "AAPL", "marketState": "PRE", "regularMarketPrice": 346.85,
            "regularMarketTime": 1796331601, "regularMarketPreviousClose": 350.95,
            "preMarketPrice": 348.1, "preMarketTime": 1796377895,
            "overnightMarketPrice": 346.99, "overnightMarketTime": 1796374779,
            "overnightMarketSource": "BOATS Real Time Price"}


def test_a_quote_keeps_its_overnight_trade_beside_the_regular_and_pre_market_prices():
    data = stock_quote("AAPL", RECORDED, at("2026-12-04T09:51:50+00:00"))
    assert data["price_session"] == "pre" and data["value"] == "348.1"
    assert data["regular_value"] == "346.85"
    assert data["overnight"] == {"price": "346.99", "at": "2026-12-04T08:59:39+00:00",
                                 "change": "0.000404", "source": "BOATS Real Time Price",
                                 "session_day": "2026-12-04"}


def test_an_overnight_trade_needs_a_price_and_a_time_in_overnight_hours():
    fetched = at("2026-12-04T09:51:50+00:00")
    assert overnight_trade({**RECORDED, "overnightMarketPrice": 0}, fetched) is None
    assert overnight_trade({**RECORDED, "overnightMarketTime": None}, fetched) is None
    # Quoted in the pre-market, or after the fetch: not an overnight trade.
    assert overnight_trade({**RECORDED, "overnightMarketTime": 1796377895}, fetched) is None
    assert overnight_trade(RECORDED, at("2026-12-04T08:30:00+00:00")) is None
    # Without the regular close the change is unknown, the trade still shows.
    assert overnight_trade({**RECORDED, "regularMarketPrice": None}, fetched)["change"] is None


def night(price, quoted, regular=100):
    raw = {"regularMarketPrice": regular,
           "regularMarketTime": at("2026-12-04T16:00:00-05:00").timestamp(),
           "overnightMarketPrice": price, "overnightMarketTime": at(quoted).timestamp(),
           "overnightMarketSource": "BOATS Real Time Price"}
    return stock_quote("SYNTH", raw, at(quoted) + timedelta(minutes=1))


def test_overnight_trades_show_from_20_00_until_the_open_of_their_session():
    data = night(101, "2026-12-06T21:30:00-05:00")
    assert data["overnight"]["session_day"] == "2026-12-07"
    trade = shown_overnight(data, at("2026-12-06T21:40:00-05:00"))
    assert trade["state"] == "trade" and trade["price"] == "101" and trade["change"] == "0.010000"
    assert trade["quiet"] is False and trade["ended"] is False
    # Forty minutes without a trade: the time shows; after 04:00 the pre-market comes first.
    assert shown_overnight(data, at("2026-12-06T22:11:00-05:00"))["quiet"] is True
    assert shown_overnight(data, at("2026-12-07T05:00:00-05:00"))["quiet"] is False
    assert shown_overnight(data, at("2026-12-07T05:00:00-05:00"))["ended"] is True
    assert shown_overnight(data, at("2026-12-07T09:29:00-05:00"))["state"] == "trade"
    assert shown_overnight(data, at("2026-12-07T09:30:00-05:00")) is None
    assert shown_overnight(data, at("2026-12-07T17:00:00-05:00")) is None
    # The next night shows no trade until one is saved for it, and Friday night has none.
    assert shown_overnight(data, at("2026-12-07T20:30:00-05:00")) == {"state": "none"}
    friday = night(101, "2026-12-11T03:00:00-05:00")
    assert shown_overnight(friday, at("2026-12-11T21:00:00-05:00")) is None
    assert shown_overnight({}, at("2026-12-06T21:40:00-05:00")) == {"state": "none"}
    hidden = shown_overnight(data, at("2026-12-06T21:40:00-05:00"), hidden=True)
    assert hidden == {"state": "hidden"}


def test_a_guest_sees_overnight_trades_of_the_quotes_they_read_only(monkeypatch):
    from iirp.guest import quotes as guest_quotes

    stamp = at("2026-12-06T21:40:00-05:00")
    saved = {code: night(price, "2026-12-06T21:30:00-05:00")
             for code, price in (("AAPL", 101), ("TVTX", 57), ("MINE", 9))}
    # AAPL is public; MINE the guest's own, its quote fetched since they asked (``shown_quotes``).
    monkeypatch.setattr(guest_quotes, "public", lambda s, symbols: {"AAPL"} & set(symbols))
    monkeypatch.setattr(stock_quotes, "shown_quotes", lambda s, symbols: {
        code: None for code in ("AAPL", "MINE") if code in symbols})
    monkeypatch.setattr(stock_quotes, "for_guest", lambda: True)
    views = overnight_views(None, ["AAPL", "TVTX", "GME", "MINE"], stamp, saved)
    assert views["AAPL"]["state"] == views["MINE"]["state"] == "trade"
    # Hidden whether or not a trade is saved: the answer cannot tell what the owner watches.
    assert views["TVTX"] == views["GME"] == {"state": "hidden"}
    monkeypatch.setattr(stock_quotes, "for_guest", lambda: False)
    owner = overnight_views(None, ["AAPL", "TVTX", "GME"], stamp, saved)
    assert owner["TVTX"]["state"] == "trade" and owner["GME"] == {"state": "none"}
    assert overnight_views(None, ["AAPL"], at("2026-12-07T12:00:00-05:00"), saved) == {"AAPL": None}


def test_an_extended_price_needs_the_regular_close():
    data = snapshot("post", at("2026-10-27T17:00:00-04:00"))
    assert shown(data, "2026-10-27T17:05:00-04:00")
    for missing in ({"regular_value": None}, {"source_time": None}, {"value": None}):
        assert shown_extended({**data, **missing}, at("2026-10-27T17:05:00-04:00")) is None


def test_all_visible_symbols_use_one_quote_endpoint_call(monkeypatch):
    from iirp.market import http

    calls = []
    def get(url, **kwargs):
        calls.append((url, kwargs))
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None,
            json=lambda: {"quoteResponse": {"result": [{"symbol": "AAPL"}, {"symbol": "MSFT"}], "error": None}})
    monkeypatch.setattr(stock_quotes, "_crumb", "synthetic")
    monkeypatch.setattr(http, "timed_session", lambda: SimpleNamespace(
        reset=lambda: None, snapshot=lambda: {"http_requests": len(calls)}, session=SimpleNamespace(get=get)))
    result = fetch_stock_quotes({"symbols": ["MSFT", "AAPL", "MSFT"]})
    assert len(calls) == 1 and calls[0][1]["params"]["symbols"] == "AAPL,MSFT"
    # The fields are named, so the quote carries the latest overnight trade too.
    fields = calls[0][1]["params"]["fields"].split(",")
    assert {"regularMarketPrice", "bid", "overnightMarketPrice", "overnightMarketTime"} <= set(
        fields)
    assert calls[0][1]["params"]["overnightPrice"] == "true"
    assert result["symbols"] == ["AAPL", "MSFT"]
    assert "crumb" not in result and result["timing"]["http_requests"] == 1


def test_visible_stock_requests_reuse_overlap_and_fresh_cache(monkeypatch):
    current = at("2026-10-07T15:00:00+00:00")
    monkeypatch.setattr(stock_quotes, "now", lambda: current)
    with session() as s, s.begin():
        first = request_stock_quotes(s, ["AAPL", "MSFT"])
        assert request_stock_quotes(s, ["MSFT", "AAPL"]) == first
        overlapping = request_stock_quotes(s, ["MSFT", "NVDA"])
        assert first[0] in overlapping and len(overlapping) == 2
        targets = [job.target["symbols"] for job in s.scalars(select(Job).where(Job.kind == KIND))]
        assert sorted(targets) == [["AAPL", "MSFT"], ["NVDA"]]
        s.add(MarketQuote(symbol="GOOG", data={"next_refresh_at": (current + timedelta(seconds=60)).isoformat()}, fetched_at=current))
        s.flush()
        assert request_stock_quotes(s, ["GOOG"]) == []


def test_a_caller_may_ask_sooner_than_the_quotes_own_cadence_without_changing_it(monkeypatch):
    """Pre-market quotes refresh every five minutes for pages; a caller passing ``every``
    asks again once its quote is that old, and the saved next refresh stays as it was."""
    fetched = at("2026-10-07T12:00:00+00:00")
    target = SimpleNamespace(target={"symbols": ["AAPL"]})
    with session() as s, s.begin():
        persist_stock_quotes(s, target, {"fetched_at": fetched.isoformat(), "quotes": [
            {"symbol": "AAPL", "regularMarketPrice": 100, "regularMarketTime": fetched.timestamp()}]})
        planned = s.get(MarketQuote, "AAPL").data["next_refresh_at"]
    assert planned == (fetched + timedelta(minutes=5)).isoformat()
    for seconds, page, sooner in ((59, False, False), (61, False, True), (301, True, True)):
        monkeypatch.setattr(stock_quotes, "now", lambda: fetched + timedelta(seconds=seconds))
        with session() as s:
            assert bool(request_stock_quotes(s, ["AAPL"])) is page
            assert bool(request_stock_quotes(s, ["AAPL"], every=60)) is sooner
            s.rollback()
    # Closed: a completed close needs nothing, whatever the caller asks.
    monkeypatch.setattr(stock_quotes, "now", lambda: at("2026-10-08T01:00:00+00:00"))
    with session() as s, s.begin():
        persist_stock_quotes(s, target, {"fetched_at": at("2026-10-07T20:10:00+00:00").isoformat(),
                                         "quotes": [{"symbol": "AAPL", "regularMarketPrice": 100,
                                                     "regularMarketTime": at("2026-10-07T20:00:00+00:00").timestamp()}]})
        assert request_stock_quotes(s, ["AAPL"], every=60) == []


def test_pages_ask_for_overnight_trades_and_other_callers_fetch_nothing_overnight(monkeypatch):
    """After the close is saved nothing is due until the pre-market, but a page showing
    overnight trades asks every ``overnight_seconds`` during the overnight hours."""
    target = SimpleNamespace(target={"symbols": ["AAPL"]})
    close = at("2026-12-04T16:00:00-05:00")
    with session() as s, s.begin():
        persist_stock_quotes(s, target, {"fetched_at": at("2026-12-04T16:20:00-05:00").isoformat(),
                                         "quotes": [{"symbol": "AAPL", "regularMarketPrice": 100,
                                                     "regularMarketTime": close.timestamp()}]})
    for instant, page in (("2026-12-04T21:00:00-05:00", False),
                          ("2026-12-06T21:00:00-05:00", True),
                          ("2026-12-07T03:00:00-05:00", True),
                          ("2026-12-05T12:00:00-05:00", False)):
        monkeypatch.setattr(stock_quotes, "now", lambda instant=instant: at(instant))
        with session() as s:
            assert bool(request_stock_quotes(s, ["AAPL"], overnight=True)) is page, instant
            assert request_stock_quotes(s, ["AAPL"]) == [], instant
            s.rollback()
    fetched = at("2026-12-06T21:30:00-05:00")
    with session() as s, s.begin():
        persist_stock_quotes(s, target, {"fetched_at": fetched.isoformat(), "quotes": [
            {"symbol": "AAPL", "regularMarketPrice": 100, "regularMarketTime": close.timestamp()}]})
    for seconds, due in ((299, False), (300, True)):
        later = fetched + timedelta(seconds=seconds)
        monkeypatch.setattr(stock_quotes, "now", lambda later=later: later)
        with session() as s:
            assert bool(request_stock_quotes(s, ["AAPL"], overnight=True)) is due
            s.rollback()


def test_a_quote_without_tonights_trade_keeps_the_one_saved_earlier_tonight():
    target = SimpleNamespace(target={"symbols": ["AAPL"]})

    def answer(fetched, close, **overnight):
        quote = {"symbol": "AAPL", "regularMarketPrice": 100,
                 "regularMarketTime": at(close).timestamp()}
        if overnight:
            quote.update(overnightMarketPrice=overnight["price"],
                         overnightMarketTime=at(overnight["at"]).timestamp())
        return {"fetched_at": at(fetched).isoformat(), "quotes": [quote]}

    friday, monday = "2026-12-04T16:00:00-05:00", "2026-12-07T16:00:00-05:00"
    with session() as s, s.begin():
        persist_stock_quotes(s, target, answer("2026-12-06T21:31:00-05:00", friday,
                                               price=101, at="2026-12-06T21:30:00-05:00"))
        persist_stock_quotes(s, target, answer("2026-12-06T21:36:00-05:00", friday))
        assert s.get(MarketQuote, "AAPL").data["overnight"]["price"] == "101"
        # Not the next night's: a trade belongs to the session it counts toward.
        persist_stock_quotes(s, target, answer("2026-12-07T21:00:00-05:00", monday))
        assert s.get(MarketQuote, "AAPL").data["overnight"] is None


def test_failed_symbol_is_negatively_cached_and_older_response_cannot_replace_price(monkeypatch):
    current = at("2026-10-07T15:00:00+00:00")
    monkeypatch.setattr(stock_quotes, "now", lambda: current)
    target = SimpleNamespace(target={"symbols": ["AAPL", "MISSING"]})
    response = {"fetched_at": current.isoformat(), "quotes": [
        {"symbol": "AAPL", "regularMarketPrice": 100, "regularMarketTime": current.timestamp()}]}
    with session() as s, s.begin():
        assert persist_stock_quotes(s, target, response) == {"quoted": 1, "missing_symbols": ["MISSING"]}
        assert request_stock_quotes(s, ["MISSING"]) == []
        earlier = current - timedelta(minutes=1)
        persist_stock_quotes(s, target, {"fetched_at": earlier.isoformat(), "quotes": [
            {"symbol": "AAPL", "regularMarketPrice": 99, "regularMarketTime": earlier.timestamp()}]})
        assert s.get(MarketQuote, "AAPL").data["value"] == "100"


def test_missing_refresh_retains_prior_price_and_closed_read_selects_regular_close(monkeypatch):
    current = at("2026-10-07T21:00:00+00:00")
    monkeypatch.setattr(stock_quotes, "now", lambda: current)
    target = SimpleNamespace(target={"symbols": ["AAPL"]})
    raw = {"symbol": "AAPL", "regularMarketPrice": 100,
           "regularMarketTime": at("2026-10-07T20:00:00+00:00").timestamp(),
           "postMarketPrice": 101, "postMarketTime": current.timestamp()}
    with session() as s, s.begin():
        persist_stock_quotes(s, target, {"fetched_at": current.isoformat(), "quotes": [raw]})
        persist_stock_quotes(s, target, {"fetched_at": (current + timedelta(minutes=5)).isoformat(), "quotes": []})
        assert s.get(MarketQuote, "AAPL").data["value"] == "101"
    monkeypatch.setattr(stock_quotes, "now", lambda: at("2026-10-08T01:00:00+00:00"))
    with session() as s, s.begin():
        closed = stock_quote_views(s, ["AAPL"])[0]
        assert closed["value"] == "100" and closed["status"] == "CLOSED"
        assert request_stock_quotes(s, ["AAPL"]) == []


def test_an_obsolete_lease_cannot_publish_current_quotes():
    with session() as s, s.begin():
        identifiers = request_stock_quotes(s, ["AAPL"])
        current = s.get(Job, identifiers[0])
        current.status, current.lease_token = "RUNNING", "new-token"
        current.lease_until = stock_quotes.now() + timedelta(seconds=30)
        stale = SimpleNamespace(id=current.id, kind=KIND, lease_token="old-token", control_version=0)
    assert not fenced(stale, business_write=lambda s, current: persist_stock_quotes(s, current, {
        "fetched_at": stock_quotes.now().isoformat(), "quotes": []}))
    with session() as s:
        assert s.get(MarketQuote, "AAPL") is None


def test_overview_reads_are_not_limited_to_a_visible_request_batch():
    symbols = [f"SYNTH{i}" for i in range(201)]
    with session() as s:
        assert len(stock_quote_views(s, symbols)) == 201


def test_opening_another_tab_preserves_a_paused_quote_job():
    with session() as s, s.begin():
        identifiers = request_stock_quotes(s, ["AAPL"])
        job = s.get(Job, identifiers[0])
        job.status, job.requested_action = "PAUSED", "pause"
        s.flush()
        assert request_stock_quotes(s, ["AAPL"]) == identifiers
        assert job.status == "PAUSED" and job.requested_action == "pause"


def manual_market_history(s):
    batch = Batch(request_id=str(uuid4()), scope_key=uuid4().hex, kind="market_history",
                  title="Synthetic history demand", params={}, trigger="manual")
    s.add(batch)
    s.flush()
    scope = RequestScope(batch_id=batch.id, symbol="SYNTH")
    job = Job(kind="market_history", title="Synthetic history fetch", target={"symbol": "SYNTH"},
              idempotency_key=uuid4().hex, priority=10)
    s.add_all([scope, job])
    s.flush()
    s.add(BatchJob(scope_id=scope.id, job_id=job.id, active=True))
    return job.id


def test_visible_quotes_are_claimed_ahead_of_manual_history_in_the_same_lane():
    with session() as s, s.begin():
        history_id = manual_market_history(s)
        quote_id = request_stock_quotes(s, ["AAPL", "MSFT"])[0]
    claimed = claim({KIND, "market_identity", "market_history", "market_quote"})
    assert claimed is not None and claimed.id == quote_id
    assert not should_yield_to_manual(claimed)
    with session() as s:
        assert s.get(Job, history_id).status == "QUEUED"


def test_a_page_asks_automatically_and_a_retry_button_as_a_person():
    from fastapi.testclient import TestClient
    from iirp.api.app import app

    with TestClient(app, headers={"X-IIRP-Client": "web"}) as client:
        assert client.post("/api/v1/insider/quotes", json={"symbols": ["AAPL"]}).status_code == 202
        assert client.post("/api/v1/insider/quotes",
                           json={"symbols": ["MSFT"], "manual": True}).status_code == 202
    with session() as s:
        made = {job.target["symbols"][0]: (job.trigger, sorted(
            (sub.source, sub.active) for sub in s.scalars(
                select(Subscription).where(Subscription.job_id == job.id))))
            for job in s.scalars(select(Job).where(Job.kind == KIND))}
    assert made == {"AAPL": ("automatic", [("page", True)]),
                    "MSFT": ("manual", [("manual", True)])}


def test_direct_quote_subscription_is_manual_demand_and_automatic_quotes_yield():
    with session() as s, s.begin():
        manual_market_history(s)
        quote_id = request_stock_quotes(s, ["AAPL"])[0]
        automatic = Job(kind="market_quote", title="Synthetic automatic quote",
                        target={"symbol": "SYNTH"}, idempotency_key=uuid4().hex,
                        priority=0, trigger="automatic", status="RUNNING",
                        lease_token=str(uuid4()), lease_until=stock_quotes.now() + timedelta(seconds=30))
        s.add(automatic)
        s.flush()
        direct_quote = s.get(Job, quote_id)
    # A page's own request is automatic and still served first.
    assert direct_quote.trigger == "automatic"
    assert not should_yield_to_manual(direct_quote)
    assert should_yield_to_manual(automatic)
    # The direct quote subscription alone also preempts background source work.
    with session() as s, s.begin():
        for batch in s.scalars(select(Batch)):
            batch.status = "SUCCEEDED"
    assert should_yield_to_manual(automatic)


def test_stock_quotes_obey_the_existing_shared_yahoo_cooldown():
    with session() as s, s.begin():
        quote_id = request_stock_quotes(s, ["AAPL"])[0]
        s.add(SourceBudget(provider="yfinance", failures=1,
                           next_allowed_at=stock_quotes.now() + timedelta(minutes=5)))
    assert claim({KIND, "market_history", "market_quote"}) is None
    with session() as s:
        job = s.get(Job, quote_id)
        assert job.status == "QUEUED" and job.attempts == 0


def test_an_optional_features_market_lane_job_obeys_the_yahoo_cooldown(monkeypatch):
    """A job kind an installed feature puts in the market lane waits out the shared cooldown
    like the built-in Yahoo kinds."""
    from iirp import extensions

    spec = extensions.JobSpec(lane="market", title="synthetic", operation=lambda kind, target: {},
                              persist=lambda *args: None, provider="yfinance")
    monkeypatch.setattr(extensions, "job_specs", lambda: {"market_synthetic_bars": spec})
    with session() as s, s.begin():
        job = Job(kind="market_synthetic_bars", title="synthetic", target={"symbol": "AAPL"},
                  idempotency_key=str(uuid4()), trigger="automatic")
        s.add(job)
        s.flush()
        job_id = job.id
        s.add(SourceBudget(provider="yfinance", failures=1,
                           next_allowed_at=stock_quotes.now() + timedelta(minutes=5)))
    assert claim({"market_synthetic_bars"}) is None
    with session() as s, s.begin():
        s.get(SourceBudget, "yfinance").next_allowed_at = stock_quotes.now() - timedelta(seconds=1)
    assert claim({"market_synthetic_bars"}).id == job_id
