"""When each watched stock was last seen, and the side panel's marks: a big move, earnings
within a week and new Insider trades.

Uses a disposable iirp_v1_test_* database.
"""

import importlib.util
from datetime import datetime, timedelta
from pathlib import Path

from iirp import extensions, watchlist
from iirp.analysis.calendar import ET
from iirp.db import session
from iirp.market import stock_quotes
from iirp.messages import decode
from iirp.models import EarningsSource, MarketQuote, WatchlistItem, now
from iirp.watchlist import acknowledge, board, since
from iirp.watchlist_marks import _earnings, _move, marks, next_earnings, upcoming_earnings
from sqlalchemy import select

from tests.insider.test_overview import AT, seed
from tests.jobs.test_lifecycle import (  # noqa: F401
    clean_lifecycle,
    lifecycle_client,
    lifecycle_database,
)

ROOT = Path(__file__).resolve().parents[1]
NVDA = "0000000401"
# Monday 10:00 Eastern, in the regular session.
MONDAY = datetime(2026, 10, 26, 10, tzinfo=ET)


def watch(*codes, added=AT - timedelta(days=20)):
    with session() as s, s.begin():
        s.add_all(WatchlistItem(ticker=code, added_at=added) for code in codes)


def seen_times():
    with session() as s:
        return dict(s.execute(select(WatchlistItem.ticker, WatchlistItem.seen_at)).all())


def text(mark):
    message = decode(mark["text"])
    return message["code"], message["params"]


# --- seen ---------------------------------------------------------------------------

def test_seen_only_moves_forward_and_never_past_now(lifecycle_client):  # noqa: F811
    client = lifecycle_client
    watch("NVDA", "AAPL")
    first = now() - timedelta(days=2)
    body = client.put("/api/v1/watchlist/NVDA/seen", json={"at": first.isoformat()}).json()
    assert {item["ticker"]: item["seen_at"] for item in body["items"]}["AAPL"] is None
    assert seen_times()["NVDA"] == first
    # An older read (another browser) keeps the newer time.
    client.put("/api/v1/watchlist/nvda/seen", json={"at": (first - timedelta(days=1)).isoformat()})
    assert seen_times()["NVDA"] == first
    # A time after now is taken as now.
    client.put("/api/v1/watchlist/NVDA/seen", json={"at": (now() + timedelta(days=3)).isoformat()})
    assert first < seen_times()["NVDA"] <= now()
    assert client.put("/api/v1/watchlist/NVDA/seen", json={"at": "2026-10-01T00:00:00"}).status_code == 422
    # A code not watched (a star pressed on its page is saved alongside) keeps nothing.
    missing = client.put("/api/v1/watchlist/MSFT/seen", json={"at": first.isoformat()})
    assert missing.status_code == 200 and "MSFT" not in seen_times()


def test_each_code_starts_from_its_own_seen_time():
    added = AT - timedelta(days=20)
    watch("NVDA", "AAPL", added=added)
    watch("MSFT", added=AT)
    with session() as s, s.begin():
        watchlist.seen(s, "NVDA", AT - timedelta(days=3))
    with session() as s:
        assert since(s) == {"NVDA": AT - timedelta(days=3), "AAPL": added, "MSFT": AT}
    # Acknowledging the whole list moves every code forward, never back.
    with session() as s, s.begin():
        acknowledge(s, AT - timedelta(days=5))
    with session() as s:
        assert since(s) == {"NVDA": AT - timedelta(days=3), "AAPL": AT - timedelta(days=5), "MSFT": AT}


def migration():
    spec = importlib.util.spec_from_file_location(
        "migration_watchlist_seen", ROOT / "migrations/versions/0024_watchlist_seen.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_starts_every_code_from_the_lists_acknowledgement(lifecycle_client):  # noqa: F811
    watch("NVDA", "AAPL")
    with session() as s, s.begin():
        migration().fill(s.connection())
    assert seen_times() == {"NVDA": None, "AAPL": None}
    with session() as s, s.begin():
        watchlist._save(s, acknowledged_at=(AT - timedelta(days=1)).isoformat())
    with session() as s, s.begin():
        migration().fill(s.connection())
    assert seen_times() == {"NVDA": AT - timedelta(days=1), "AAPL": AT - timedelta(days=1)}


# --- threshold -----------------------------------------------------------------------

def test_the_threshold_is_kept_from_one_to_twenty_in_half_steps(lifecycle_client):  # noqa: F811
    client = lifecycle_client
    assert client.get("/api/v1/watchlist").json()["move_threshold"] == 5
    assert client.put("/api/v1/watchlist/threshold", json={"move_threshold": 7.5}).json()["move_threshold"] == 7.5
    for wrong in (0.5, 7.3, 20.5):
        refused = client.put("/api/v1/watchlist/threshold", json={"move_threshold": wrong})
        assert refused.status_code == 422
        assert refused.json()["detail"]["code"] == "watchlist.threshold_invalid"
    assert client.get("/api/v1/watchlist/board").json()["move_threshold"] == 7.5
    # The general preferences do not show it.
    assert "watchlist" not in client.get("/api/v1/preferences").json()["values"]


# --- big move ------------------------------------------------------------------------

def quote(change, as_of=None):
    return {"change": change, "as_of": as_of, "fetched_at": None}


def extended(period, price, regular, at):
    return {"price_session": period, "value": price, "regular_value": regular, "source_time": at.isoformat()}


def test_a_move_reaches_the_threshold_either_way():
    assert _move(quote("0.049900"), {}, 5.0, MONDAY) is None
    up = _move(quote("0.050000", MONDAY.isoformat()), {}, 5.0, MONDAY)
    assert (up["kind"], up["anchor"], up["at"]) == ("move", "chart", MONDAY.isoformat())
    code, params = text(up)
    assert code == "watchlist.mark.move" and (params["change"], params["threshold"]) == ("5.00", "5")
    assert decode(params["session"])["code"] == "watchlist.mark.session.regular"
    assert text(_move(quote("-0.0812"), {}, 7.5, MONDAY))[1]["change"] == "-8.12"
    assert _move(quote("-0.0712"), {}, 7.5, MONDAY) is None
    assert _move(quote(None), {}, 5.0, MONDAY) is None


def test_an_after_hours_move_counts_until_the_next_open():
    friday = datetime(2026, 10, 23, 17, tzinfo=ET)
    saved = extended("post", "94.40", "100", friday)
    for at in (friday, datetime(2026, 10, 26, 9, 29, tzinfo=ET)):
        mark = _move(quote("0.001"), saved, 5.0, at)
        assert text(mark)[1]["change"] == "-5.60" and mark["at"] == friday
        assert decode(text(mark)[1]["session"])["code"] == "watchlist.mark.session.post"
    # Monday's session is a new day: only its own change counts.
    assert _move(quote("0.001"), saved, 5.0, MONDAY) is None
    # Pre-market against the previous close, until that day's open.
    early = datetime(2026, 10, 26, 8, tzinfo=ET)
    pre = _move(quote("0.001"), extended("pre", "106", "100", early), 5.0, early)
    assert decode(text(pre)[1]["session"])["code"] == "watchlist.mark.session.pre"
    assert _move(quote("0.001"), extended("pre", "104", "100", early), 5.0, early) is None


# --- earnings ------------------------------------------------------------------------

def test_the_quote_keeps_its_earnings_fields_or_none():
    fetched = datetime(2026, 10, 23, 12, tzinfo=ET)
    raw = {"regularMarketPrice": 100, "regularMarketTime": fetched.timestamp(),
           "earningsTimestamp": 1761681600, "earningsTimestampStart": 1761681600,
           "earningsTimestampEnd": 1761681600, "isEarningsDateEstimate": False}
    earnings = stock_quotes.stock_quote("AAPL", raw, fetched)["earnings"]
    assert earnings == {"at": "2025-10-28T20:00:00+00:00", "start": "2025-10-28T20:00:00+00:00",
                        "end": "2025-10-28T20:00:00+00:00", "estimate": False}
    assert stock_quotes.stock_quote("AAPL", {"regularMarketPrice": 100}, fetched)["earnings"] is None
    only_range = stock_quotes.earnings_time({"earningsTimestampStart": 1761681600,
                                             "isEarningsDateEstimate": True})
    assert only_range == {"at": None, "start": "2025-10-28T20:00:00+00:00", "end": None, "estimate": True}


def saved_earnings(at=None, start=None, end=None, estimate=False):
    return {"earnings": {"at": at and at.isoformat(), "start": start and start.isoformat(),
                         "end": end and end.isoformat(), "estimate": estimate}}


def test_earnings_within_seven_days_show_until_the_next_open_after_a_late_release():
    late = datetime(2026, 10, 28, 16, 5, tzinfo=ET)
    saved = saved_earnings(late, late, late)
    mark = _earnings(saved, [], MONDAY)
    assert (mark["kind"], mark["anchor"], mark["at"]) == ("earnings", "earnings", late)
    code, params = text(mark)
    assert code == "watchlist.mark.earnings" and datetime.fromisoformat(params["at"]) == late
    assert params["eps"] == ""
    assert decode(params["timing"])["code"] == "watchlist.mark.timing.post"
    assert _earnings(saved, [], datetime(2026, 10, 29, 9, 29, tzinfo=ET)) is not None
    assert _earnings(saved, [], datetime(2026, 10, 29, 9, 30, tzinfo=ET)) is None
    # Seven calendar days with today: Sunday 11/1 is the last day from Monday 10/26.
    assert _earnings(saved_earnings(datetime(2026, 11, 1, 12, tzinfo=ET)), [], MONDAY) is not None
    assert _earnings(saved_earnings(datetime(2026, 11, 2, 7, tzinfo=ET)), [], MONDAY) is None
    # A release before the open is gone once its time passes.
    early = datetime(2026, 10, 27, 7, tzinfo=ET)
    assert decode(text(_earnings(saved_earnings(early), [], MONDAY))[1]["timing"])["code"] == \
        "watchlist.mark.timing.pre"
    assert _earnings(saved_earnings(early), [], early + timedelta(minutes=1)) is None
    assert _earnings({}, [], MONDAY) is None


def test_an_expected_day_shows_as_expected_until_its_end():
    # Yahoo keeps the last release's time while the next one is only expected.
    past = datetime(2026, 7, 28, 16, 5, tzinfo=ET)
    day = datetime(2026, 10, 30, 0, tzinfo=ET)
    saved = saved_earnings(past, day, day + timedelta(hours=23), estimate=True)
    code, params = text(_earnings(saved, [], MONDAY))
    assert code == "watchlist.mark.earnings_expected" and params["day"] == "2026-10-30"
    assert _earnings(saved, [], datetime(2026, 10, 30, 23, 59, tzinfo=ET)) is not None
    assert _earnings(saved, [], datetime(2026, 10, 31, 0, 0, tzinfo=ET)) is None


def test_a_quoted_time_overrides_an_older_saved_date():
    # The quote names 11/20; a snapshot fetched earlier still holds the old guess of 11/05.
    confirmed = datetime(2026, 11, 20, 16, 5, tzinfo=ET)
    saved = saved_earnings(confirmed, confirmed, confirmed)
    old = datetime(2026, 11, 5, 16, tzinfo=ET)

    def record(at, estimate):
        return {"announced_at": at.isoformat(), "earnings": {"eps_estimate": estimate}}

    stale = [record(old, 1.2)]
    for at in (datetime(2026, 11, 3, 10, tzinfo=ET), datetime(2026, 11, 5, 15, tzinfo=ET),
               datetime(2026, 11, 5, 17, tzinfo=ET), datetime(2026, 11, 6, 9, tzinfo=ET)):
        assert _earnings(saved, stale, at) is None
    # The quoted day itself, within the week, with the EPS estimate a record gives for it.
    mark = _earnings(saved, [*stale, record(confirmed, 2.4)], datetime(2026, 11, 16, 10, tzinfo=ET))
    code, params = text(mark)
    assert (code, datetime.fromisoformat(params["at"])) == ("watchlist.mark.earnings", confirmed)
    assert decode(params["eps"])["params"] == {"value": 2.4}
    # A quote without earnings fields leaves the time to the saved dates.
    code, params = text(_earnings({"earnings": None}, stale, datetime(2026, 11, 3, 10, tzinfo=ET)))
    assert (code, datetime.fromisoformat(params["at"])) == ("watchlist.mark.earnings", old)
    assert decode(params["eps"])["params"] == {"value": 1.2}


def test_saved_yahoo_dates_fill_in_and_add_the_eps_estimate(lifecycle_client):  # noqa: F811
    watch("NVDA", "BRK-B")
    late = datetime(2026, 10, 28, 16, 5, tzinfo=ET)

    def record(at, estimate):
        return {"announced_at": at.isoformat(), "earnings": {"eps_actual": None, "eps_estimate": estimate}}

    with session() as s, s.begin():
        s.add(EarningsSource(symbol="NVDA", provider="yahoo", key="old", fetched_at=MONDAY - timedelta(days=9),
                             data={"records": [record(late - timedelta(days=1), 9.9)]}))
        s.add(EarningsSource(symbol="NVDA", provider="yahoo", key="new", fetched_at=MONDAY - timedelta(days=1),
                             data={"records": [record(late, 3.0), record(late - timedelta(days=90), 2.5)]}))
        s.add(EarningsSource(symbol="BRK.B", provider="yahoo", key="new", fetched_at=MONDAY,
                             data={"records": [record(late + timedelta(days=30), 1.0)]}))
        # The quote's time comes first; the saved dates give its EPS estimate.
        s.add(MarketQuote(symbol="BRK-B", fetched_at=MONDAY, data=saved_earnings(late)))
    with session() as s:
        found = marks(s, {"NVDA": MONDAY, "BRK-B": MONDAY}, {"NVDA": quote(None), "BRK-B": quote(None)},
                      5.0, MONDAY)
    [nvda] = found["NVDA"]
    code, params = text(nvda)
    assert (code, datetime.fromisoformat(params["at"]), decode(params["eps"])["params"]) == (
        "watchlist.mark.earnings", late, {"value": 3.0})
    [brk] = found["BRK-B"]
    assert text(brk)[1]["eps"] == ""



def test_coming_earnings_over_more_days_follow_the_marks_rule(lifecycle_client):  # noqa: F811
    late = datetime(2026, 10, 28, 16, 5, tzinfo=ET)
    # Wednesday of the next week: past the mark's seven days from Monday, within fourteen.
    later = datetime(2026, 11, 4, 7, tzinfo=ET)

    def dates(at, estimate):
        return {"records": [{"announced_at": at.isoformat(), "earnings": {"eps_estimate": estimate}}]}

    with session() as s, s.begin():
        s.add(EarningsSource(symbol="NVDA", provider="yahoo", key="new", fetched_at=MONDAY,
                             data=dates(later, 1.5)))
        # The quote's time comes first, as for the mark.
        s.add(MarketQuote(symbol="AMD", fetched_at=MONDAY, data=saved_earnings(late)))
        s.add(EarningsSource(symbol="AMD", provider="yahoo", key="new", fetched_at=MONDAY,
                             data=dates(later, 0.9)))
    codes = ["NVDA", "AMD", "MSFT"]
    with session() as s:
        week = upcoming_earnings(s, codes, MONDAY.date() + timedelta(days=6), at=MONDAY)
        fortnight = upcoming_earnings(s, codes, MONDAY.date() + timedelta(days=13), at=MONDAY)
        found = marks(s, {"NVDA": MONDAY, "AMD": MONDAY}, {"NVDA": quote(None), "AMD": quote(None)},
                      5.0, MONDAY)
    amd = {"at": late, "expected": False, "eps_estimate": None}
    assert week == {"AMD": amd}
    assert fortnight == {"AMD": amd, "NVDA": {"at": later, "expected": False, "eps_estimate": 1.5}}
    assert found["NVDA"] == [] and [mark["at"] for mark in found["AMD"]] == [late]


def test_a_stocks_next_earnings_within_120_days_with_its_session(lifecycle_client):  # noqa: F811
    soon = (now() + timedelta(days=10)).astimezone(ET).replace(hour=16, minute=5, second=0, microsecond=0)
    expected_day = (now() + timedelta(days=30)).astimezone(ET).replace(hour=0, minute=0, second=0,
                                                                      microsecond=0)
    far = now() + timedelta(days=150)
    with session() as s, s.begin():
        s.add(MarketQuote(symbol="AVGO", fetched_at=now(), data=saved_earnings(soon, soon, soon)))
        # Only a day is expected: no time and no session.
        s.add(MarketQuote(symbol="BRK-B", fetched_at=now(),
                          data=saved_earnings(None, expected_day, expected_day + timedelta(hours=23),
                                              estimate=True)))
        s.add(MarketQuote(symbol="FAR", fetched_at=now(), data=saved_earnings(far, far, far)))
    with session() as s:
        assert next_earnings(s, "avgo") == {"day": soon.date(), "at": soon, "session": "post",
                                            "expected": False}
        # A class share's "." reads the quote saved under "-".
        assert next_earnings(s, "BRK.B") == {"day": expected_day.date(), "at": None, "session": None,
                                             "expected": True}
        assert next_earnings(s, "FAR") is None
        assert next_earnings(s, "NONE") is None
    body = lifecycle_client.get("/api/v1/market/AVGO/next-earnings").json()
    assert (body["day"], body["session"], body["expected"]) == (soon.date().isoformat(), "post", False)
    assert datetime.fromisoformat(body["at"]) == soon
    assert lifecycle_client.get("/api/v1/market/NONE/next-earnings").json() == {
        "symbol": "NONE", "day": None, "at": None, "session": None, "expected": False}


# --- Insider -------------------------------------------------------------------------

def test_new_insider_trades_show_until_the_company_page_is_read(lifecycle_client, monkeypatch):  # noqa: F811
    at = AT + timedelta(hours=1)
    monkeypatch.setattr(stock_quotes, "now", lambda: at)
    watch("NVDA", "AAPL")
    with session() as s, s.begin():
        seed(s, issuer=NVDA, ticker="NVDA", code="S", price="20", shares="10", accepted=AT,
             owners=("0000000502",))
        seed(s, issuer=NVDA, ticker="NVDA", code="S", price="20", shares="5", accepted=AT - timedelta(hours=1),
             owners=("0000000503",))
        seed(s, issuer=NVDA, ticker="NVDA", code="P", price="2", shares="5", accepted=AT - timedelta(hours=2),
             owners=("0000000504",))
    with session() as s:
        items = {item["ticker"]: item for item in board(s, at)["items"]}
    assert items["AAPL"]["marks"] == []
    [mark] = items["NVDA"]["marks"]
    assert (mark["kind"], mark["anchor"]) == ("insider", "insider")
    assert datetime.fromisoformat(mark["at"]) == AT
    code, params = text(mark)
    assert (code, params["count"]) == ("watchlist.mark.insider", 3)
    assert [decode(side) for side in params["sides"]] == [
        {"code": "watchlist.mark.insider.bought", "params": {"amount": "10.00"}},
        {"code": "watchlist.mark.insider.sold", "params": {"amount": "300.00"}}]
    # The page read its data after the trades: nothing is new; a later filing is.
    with session() as s, s.begin():
        watchlist.seen(s, "NVDA", AT)
    with session() as s:
        assert [item["marks"] for item in board(s, at)["items"]] == [[], []]
        seed(s, issuer=NVDA, ticker="NVDA", code="P", accepted=AT + timedelta(minutes=30), owners=("0000000505",))
        s.commit()
    with session() as s:
        [mark] = board(s, at)["items"][1]["marks"]
    assert text(mark)[1]["count"] == 1


def test_filings_another_mark_shows_leave_the_insider_count(
        lifecycle_client, monkeypatch):  # noqa: F811
    at = AT + timedelta(hours=1)
    monkeypatch.setattr(stock_quotes, "now", lambda: at)
    watch("NVDA")
    with session() as s, s.begin():
        shown = {seed(s, issuer=NVDA, ticker="NVDA", code="S", accepted=AT,
                      owners=("0000000502",)).accession}
        other = seed(s, issuer=NVDA, ticker="NVDA", code="P", accepted=AT,
                     owners=("0000000503",)).accession

    def counted():
        with session() as s:
            [item] = board(s, at)["items"]
        return [text(mark)[1]["count"] for mark in item["marks"] if mark["kind"] == "insider"]

    real = extensions.provided
    calls = []

    def covering(*features):
        def provided(name):
            return features if name == "WATCHLIST_COVERED_FILINGS" else real(name)
        return provided

    # Without a feature that marks filings itself, the count is the same as before.
    monkeypatch.setattr(extensions, "provided", covering())
    assert counted() == [2]
    monkeypatch.setattr(extensions, "provided", covering(
        lambda s, start, when: calls.append((start, when)) or shown))
    assert counted() == [1]
    assert calls == [({"NVDA": AT - timedelta(days=20)}, at)]
    # Every filing shown elsewhere: no Insider mark.
    shown.add(other)
    assert counted() == []


def test_marks_come_in_order_and_follow_the_threshold(lifecycle_client, monkeypatch):  # noqa: F811
    at = AT + timedelta(hours=1)
    monkeypatch.setattr(stock_quotes, "now", lambda: at)
    watch("NVDA")
    raw = {"regularMarketPrice": 106, "regularMarketTime": at.timestamp(), "regularMarketPreviousClose": 100,
           "earningsTimestamp": (at + timedelta(days=1)).timestamp()}
    with session() as s, s.begin():
        s.add(MarketQuote(symbol="NVDA", fetched_at=at, data=stock_quotes.stock_quote("NVDA", raw, at)))
        seed(s, issuer=NVDA, ticker="NVDA", accepted=AT, owners=("0000000502",))
    with session() as s:
        [item] = board(s, at)["items"]
    assert [mark["kind"] for mark in item["marks"]] == ["move", "earnings", "insider"]
    with session() as s, s.begin():
        watchlist.set_move_threshold(s, 6.5)
    with session() as s:
        result = board(s, at)
    assert result["move_threshold"] == 6.5
    assert [mark["kind"] for mark in result["items"][0]["marks"]] == ["earnings", "insider"]
