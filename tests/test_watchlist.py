"""Watched stock codes: kept in the database, compared like every code, local only.

Uses a disposable iirp_v1_test_* database.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal

import httpx
from iirp.analysis.calendar import ET, sessions
from iirp.analysis.sectors import stock_today
from iirp.api.watchlist import WatchlistBoard
from iirp.db import session
from iirp.market import stock_quotes, yahoo
from iirp.market.classification import sector_of
from iirp.messages import decode
from iirp.models import (
    Batch,
    IndexConstituent,
    Issuer,
    Job,
    LongPriceBar,
    LongPriceSeries,
    MarketQuote,
    Preferences,
    PriceCache,
    PriceCacheBar,
    Security,
    SourceObservation,
    WatchlistItem,
    now,
)
from iirp.watchlist import board
from sqlalchemy import func, select

from tests.jobs.test_lifecycle import (  # noqa: F401
    clean_lifecycle,
    lifecycle_client,
    lifecycle_database,
)


def tickers(body):
    return [item["ticker"] for item in body["items"]]


def test_add_remove_and_dot_dash_are_one_code(lifecycle_client):  # noqa: F811
    client = lifecycle_client
    assert client.get("/api/v1/watchlist").json() == {"items": [], "limit": 500, "acknowledged_at": None,
                                                          "move_threshold": 5.0}
    assert tickers(client.post("/api/v1/watchlist", json={"ticker": "brk.b"}).json()) == ["BRK-B"]
    # The same code in another spelling is already there; adding it again changes nothing.
    again = client.post("/api/v1/watchlist", json={"ticker": "BRK-B"}).json()
    assert tickers(again) == ["BRK-B"]
    assert tickers(client.post("/api/v1/watchlist", json={"ticker": " $nvda "}).json()) == ["BRK-B", "NVDA"]
    assert tickers(client.delete("/api/v1/watchlist/BRK.B").json()) == ["NVDA"]
    # Removing a code that is not watched is not an error.
    assert tickers(client.delete("/api/v1/watchlist/MSFT").json()) == ["NVDA"]
    rejected = client.post("/api/v1/watchlist", json={"ticker": "^GSPC"})
    assert rejected.status_code == 422 and rejected.json()["detail"]["code"] == "watchlist.ticker_invalid"
    with session() as s:
        assert s.scalars(select(WatchlistItem.ticker)).all() == ["NVDA"]


def test_import_reports_new_existing_and_invalid_codes_and_keeps_unknown_ones(lifecycle_client):  # noqa: F811
    client = lifecycle_client
    with session() as s, s.begin():
        s.add(Issuer(id="0000320193", name="APPLE INC", ticker="AAPL"))
        s.add(IndexConstituent(index_name="sp500", ticker="MSFT", cik="0000789019", name="Microsoft",
                               updated_at=now()))
    client.post("/api/v1/watchlist", json={"ticker": "AAPL"})
    body = client.post("/api/v1/watchlist/import",
                       json={"text": "aapl, MSFT\nBRK.B BRK-B;ZZZQ\t^GSPC,,  ES=F, toolongcodexx"}).json()
    assert body["added"] == ["MSFT", "BRK-B", "ZZZQ"]
    assert body["existing"] == ["AAPL"]
    assert body["invalid"] == ["^GSPC", "ES=F", "toolongcodexx"]
    assert body["over_limit"] == []
    items = {item["ticker"]: item for item in body["items"]}
    # The list order: the code added first, then the pasted ones in the pasted order.
    assert list(items) == ["AAPL", "MSFT", "BRK-B", "ZZZQ"]
    assert (items["AAPL"]["name"], items["AAPL"]["issuer_id"], items["AAPL"]["local"]) == ("APPLE INC", "0000320193", True)
    # The index list's name comes first; its CIK opens the company page.
    assert (items["MSFT"]["name"], items["MSFT"]["issuer_id"]) == ("Microsoft", "0000789019")
    # Nothing local knows ZZZQ: it is kept all the same, without a name.
    assert (items["ZZZQ"]["name"], items["ZZZQ"]["issuer_id"], items["ZZZQ"]["local"]) == (None, None, False)
    assert client.post("/api/v1/watchlist/import", json={"text": "x" * 10_001}).status_code == 422
    # The side panel lists one import in the pasted order.
    board_order = tickers(client.get("/api/v1/watchlist/board").json())
    assert board_order == ["AAPL", "MSFT", "BRK-B", "ZZZQ"]


def test_at_most_five_hundred_codes(lifecycle_client):  # noqa: F811
    client = lifecycle_client
    with session() as s, s.begin():
        s.add_all(WatchlistItem(ticker=f"T{index:03d}") for index in range(498))
    body = client.post("/api/v1/watchlist/import", json={"text": "AAA BBB CCC T001"}).json()
    assert (body["added"], body["existing"], body["over_limit"]) == (["AAA", "BBB"], ["T001"], ["CCC"])
    full = client.post("/api/v1/watchlist", json={"ticker": "CCC"})
    assert full.status_code == 422 and full.json()["detail"] == {"code": "watchlist.full", "params": {"limit": 500}}
    # A code already watched can still be "added" when the list is full.
    assert client.post("/api/v1/watchlist", json={"ticker": "AAA"}).status_code == 200
    client.delete("/api/v1/watchlist/AAA")
    assert client.post("/api/v1/watchlist", json={"ticker": "CCC"}).status_code == 200
    with session() as s:
        assert s.scalar(select(func.count()).select_from(WatchlistItem)) == 500


def test_acknowledgement_is_kept_on_the_server_and_only_moves_forward(lifecycle_client):  # noqa: F811
    client = lifecycle_client
    first = now() - timedelta(days=7)
    body = client.put("/api/v1/watchlist/acknowledged", json={"at": first.isoformat()}).json()
    assert body["acknowledged_at"] == first.isoformat().replace("+00:00", "Z")
    # An older time (another browser that read earlier) never moves it back.
    older = client.put("/api/v1/watchlist/acknowledged", json={"at": (first - timedelta(days=1)).isoformat()}).json()
    assert older["acknowledged_at"] == body["acknowledged_at"]
    # A time in the future is taken as now.
    later = client.put("/api/v1/watchlist/acknowledged", json={"at": (now() + timedelta(days=3)).isoformat()}).json()
    assert first < datetime.fromisoformat(later["acknowledged_at"]) <= now()
    assert client.put("/api/v1/watchlist/acknowledged", json={"at": "2026-10-01T00:00:00"}).status_code == 422
    # Every browser reads the same time; the general preferences do not show it.
    assert client.get("/api/v1/watchlist").json()["acknowledged_at"] == later["acknowledged_at"]
    assert "watchlist" not in client.get("/api/v1/preferences").json()["values"]
    with session() as s:
        assert "acknowledged_at" in s.get(Preferences, 1).values["watchlist"]


def test_nothing_is_fetched_or_queued(lifecycle_client, monkeypatch):  # noqa: F811
    def forbidden(*args, **kwargs):
        raise AssertionError("the watchlist must not ask a source")

    monkeypatch.setattr(yahoo, "fetch_market", forbidden)
    monkeypatch.setattr(stock_quotes, "fetch_stock_quotes", forbidden)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
    client = lifecycle_client
    client.post("/api/v1/watchlist", json={"ticker": "NVDA"})
    client.post("/api/v1/watchlist/import", json={"text": "AAPL MSFT NOLOCAL"})
    client.get("/api/v1/watchlist")
    client.put("/api/v1/watchlist/order", json={"tickers": ["NOLOCAL", "MSFT", "AAPL", "NVDA"]})
    client.put("/api/v1/watchlist/acknowledged", json={"at": now().isoformat()})
    client.delete("/api/v1/watchlist/NVDA")
    with session() as s:
        assert s.scalar(select(func.count()).select_from(SourceObservation)) == 0
        assert s.scalar(select(func.count()).select_from(Job)) == 0
        assert s.scalar(select(func.count()).select_from(Batch)) == 0


# --- side panel board ------------------------------------------------------------

def save_closes(s, symbol, through, close="100", days=21):
    """A 24-hour cache of ``symbol`` with flat closes for the ``days`` days through ``through``."""
    security = Security(symbol=symbol, instrument="EQUITY", calendar="XNYS", status="VERIFIED")
    s.add(security)
    s.flush()
    days = sessions(through - timedelta(days=days - 1), through)
    cache = PriceCache(security_id=security.id, start_date=days[0], end_date=through,
                       complete_through=through, fetched_at=now(),
                       expires_at=now() + timedelta(hours=24), details={})
    s.add(cache)
    s.flush()
    s.add_all(PriceCacheBar(cache_id=cache.id, session_date=day, open=close, high=close, low=close,
                            close=close, status="VALID") for day in days)
    return security


def test_the_board_is_empty_without_watched_codes(lifecycle_client):  # noqa: F811
    body = lifecycle_client.get("/api/v1/watchlist/board").json()
    assert body["items"] == [] and body["updated_at"] is None and body["limit"] == 500
    assert body["period"] in ("regular", "pre", "post", "overnight", "closed")


def test_the_board_lists_codes_as_added_with_the_headers_price_and_change(
        lifecycle_client, monkeypatch):  # noqa: F811
    friday = datetime(2026, 10, 9, 11, 0, tzinfo=ET)
    monkeypatch.setattr(stock_quotes, "now", lambda: friday)
    with session() as s, s.begin():
        s.add(Issuer(id="0000320193", name="APPLE INC", ticker="AAPL"))
        save_closes(s, "AAPL", date(2026, 10, 8))
        save_closes(s, "MSFT", date(2026, 10, 8))
        s.add(MarketQuote(symbol="AAPL", fetched_at=friday, data=stock_quotes.stock_quote(
            "AAPL", {"regularMarketPrice": 101, "regularMarketTime": friday.timestamp(),
                     "regularMarketPreviousClose": 99}, friday)))
        # Added in this order: the list keeps it rather than sorting by code.
        for minutes, ticker in enumerate(["ZZZQ", "AAPL", "MSFT"]):
            added = friday - timedelta(hours=1) + timedelta(minutes=minutes)
            s.add(WatchlistItem(ticker=ticker, added_at=added))
    with session() as s:
        result = board(s, friday)
        header = {symbol: stock_today(s, symbol, friday) for symbol in ("AAPL", "MSFT", "ZZZQ")}
    assert [item["ticker"] for item in result["items"]] == ["ZZZQ", "AAPL", "MSFT"]
    items = {item["ticker"]: item for item in result["items"]}
    # The same price and change as the stock's page header, from the same function.
    for symbol, item in items.items():
        assert item["quote"]["price"] == header[symbol]["price"]
        assert item["quote"]["change"] == header[symbol]["today"]["value"]
    aapl = items["AAPL"]["quote"]
    assert (items["AAPL"]["name"], items["AAPL"]["issuer_id"]) == ("APPLE INC", "0000320193")
    assert (aapl["price"], aapl["change"], aapl["session"]) == ("101", "0.010000", "intraday")
    assert datetime.fromisoformat(aapl["as_of"]) == friday and aapl["delayed"] is False
    # Without a quote in session: the last two closes (10/7 and 10/8), as the header shows.
    msft = items["MSFT"]["quote"]
    assert (msft["change"], msft["session"]) == ("0.000000", "close")
    assert msft["end_date"] == "2026-10-08"
    # A code nothing local knows: no name, no price, still listed.
    zzzq = items["ZZZQ"]
    assert (zzzq["name"], zzzq["quote"]["price"], zzzq["quiet"]) == (None, None, False)
    assert result["period"] == "regular" and result["updated_at"] == friday.isoformat()


def test_the_board_gives_each_stocks_last_closes_for_a_small_line(
        lifecycle_client, monkeypatch):  # noqa: F811
    friday = datetime(2026, 10, 9, 11, 0, tzinfo=ET)
    monkeypatch.setattr(stock_quotes, "now", lambda: friday)
    # Prices of the 60 sessions through 10/8, the last at 159; a penny stock's, two of them bad.
    days = sessions(date(2026, 7, 1), date(2026, 10, 8))[-60:]
    with session() as s, s.begin():
        for symbol, start, step in (("LONG", 100, 1), ("PENNY", Decimal("0.1"), Decimal("0.01"))):
            security = Security(symbol=symbol, instrument="EQUITY", calendar="XNYS", status="VERIFIED")
            s.add(security)
            s.flush()
            series = LongPriceSeries(
                symbol=symbol, security_id=security.id, retain_from=days[0], start_date=days[0],
                end_date=days[-1], complete_through=days[-1], fetched_at=now(), details={})
            s.add(series)
            s.flush()
            for index, day in enumerate(days):
                close = start + step * index
                bad = symbol == "PENNY" and index in (30, 31)
                s.add(LongPriceBar(cache_id=series.id, session_date=day, open=close, high=close,
                                   low=close, close=close, status="INVALID" if bad else "VALID"))
        # One close is no line, and a code without daily prices has none.
        save_closes(s, "FRESH", date(2026, 10, 8), days=1)
        s.add_all(WatchlistItem(ticker=code, added_at=friday - timedelta(days=1))
                  for code in ("LONG", "PENNY", "FRESH", "ZZZQ"))
    with session() as s:
        body = WatchlistBoard.model_validate(board(s, friday)).model_dump(mode="json")
        # A stock's own page does not read them.
        assert "trend" not in stock_today(s, "LONG", friday)
    trend = {item["ticker"]: item["trend"] for item in body["items"]}
    assert trend["LONG"] == {"closes": [f"{100 + index}.00" for index in range(20, 60)],
                             "start_date": str(days[20]), "end_date": "2026-10-08"}
    # A bad bar is left out and an earlier session takes its place.
    assert len(trend["PENNY"]["closes"]) == 40 and trend["PENNY"]["start_date"] == str(days[18])
    assert trend["PENNY"]["closes"][-1] == "0.6900"
    assert trend["FRESH"] is None and trend["ZZZQ"] is None


def test_the_board_gives_the_after_hours_price_the_big_move_mark_counts(
        lifecycle_client, monkeypatch):  # noqa: F811
    # Friday 10/9 after hours, then the weekend: the same saved quote, read again.
    friday = datetime(2026, 10, 9, 17, 30, tzinfo=ET)
    saturday = datetime(2026, 10, 10, 12, tzinfo=ET)
    monkeypatch.setattr(stock_quotes, "now", lambda: friday)
    close = datetime(2026, 10, 9, 16, tzinfo=ET)
    raw = {"regularMarketPrice": 100, "regularMarketTime": close.timestamp(),
           "regularMarketPreviousClose": 99, "postMarketPrice": 94.42,
           "postMarketTime": (friday - timedelta(minutes=1)).timestamp()}
    with session() as s, s.begin():
        save_closes(s, "AAPL", date(2026, 10, 8))
        s.add(MarketQuote(symbol="AAPL", fetched_at=friday,
                          data=stock_quotes.stock_quote("AAPL", raw, friday)))
        s.add(MarketQuote(symbol="MSFT", fetched_at=friday, data=stock_quotes.stock_quote(
            "MSFT", {"regularMarketPrice": 50, "regularMarketTime": close.timestamp()}, friday)))
        s.add_all(WatchlistItem(ticker=code, added_at=friday - timedelta(days=1))
                  for code in ("AAPL", "MSFT"))
    for instant in (friday, saturday):
        monkeypatch.setattr(stock_quotes, "now", lambda instant=instant: instant)
        with session() as s:
            items = {item["ticker"]: item for item in board(s, instant)["items"]}
        extended = items["AAPL"]["extended"]
        assert (extended["session"], extended["price"]) == ("post", "94.42")
        assert extended["change"] == "-0.055800"
        assert extended["at"] == friday - timedelta(minutes=1)
        # The big-move mark counts the same change.
        [mark] = items["AAPL"]["marks"]
        assert mark["kind"] == "move" and decode(mark["text"])["params"]["change"] == "-5.58"
        # No after-hours price was quoted for MSFT.
        assert items["MSFT"]["extended"] is None
    with session() as s:
        body = WatchlistBoard.model_validate(board(s, saturday)).model_dump(mode="json")
    assert body["items"][0]["extended"] == {
        "session": "post", "price": "94.42", "change": "-0.055800", "at": "2026-10-09T21:29:00Z"}


def test_the_board_marks_a_watched_stock_whose_daily_prices_stopped(
        lifecycle_client, monkeypatch):  # noqa: F811
    at = datetime(2026, 10, 16, 18, 0, tzinfo=ET)
    monkeypatch.setattr(stock_quotes, "now", lambda: at)
    with session() as s, s.begin():
        for symbol, through, watched in (("GONE", date(2026, 10, 8), True),
                                         ("LATE", date(2026, 10, 12), True),
                                         ("INDEX", date(2026, 10, 1), False)):
            security = save_closes(s, symbol, through)
            s.add(LongPriceSeries(symbol=symbol, security_id=security.id,
                                  retain_from=date(2016, 1, 1), complete_through=through,
                                  details={"watched": True} if watched else {}))
            s.add(WatchlistItem(ticker=symbol, added_at=at - timedelta(days=30)))
    with session() as s:
        items = {item["ticker"]: item for item in board(s, at)["items"]}
    # Five sessions without a new bar (10/9 to 10/16) for a series kept only for the list.
    assert items["GONE"]["quiet"] is True
    assert items["LATE"]["quiet"] is False and items["INDEX"]["quiet"] is False
    # The close-to-close change of the last two sessions it has, like the header.
    assert items["GONE"]["quote"]["session"] == "close"


def test_the_board_gives_each_stock_the_sector_the_analysis_page_compares_with(
        lifecycle_client):  # noqa: F811
    with session() as s, s.begin():
        s.add(IndexConstituent(index_name="sp500", ticker="BRK.B", name="Berkshire Hathaway",
                               industry="Financials", sub_industry="Multi-Sector Holdings",
                               classification="GICS", updated_at=now()))
        s.add(Security(symbol="ARM", status="VERIFIED", instrument="EQUITY",
                       metadata_json={"sector": "Technology"}))
        s.add(Security(symbol="OLDCO", status="VERIFIED", instrument="EQUITY", metadata_json={}))
    lifecycle_client.post("/api/v1/watchlist/import", json={"text": "BRK.B ARM OLDCO NOLOCAL"})
    items = lifecycle_client.get("/api/v1/watchlist/board").json()["items"]
    with session() as s:
        expected = {code: sector_of(s, code)["sector"]
                    for code in ("BRK-B", "ARM", "OLDCO", "NOLOCAL")}
    assert {item["ticker"]: item["sector"]["id"] for item in items} == {
        code: sector["id"] if sector else "other" for code, sector in expected.items()}
    sectors = {item["ticker"]: item["sector"] for item in items}
    # Named as the home sector strip names it; a stock no rule places is "other".
    assert sectors["BRK-B"] == {"id": "financials", "name_key": "ui.sectors.name.financials"}
    assert sectors["ARM"]["id"] == "information_technology"
    assert sectors["OLDCO"] == sectors["NOLOCAL"] == {
        "id": "other", "name_key": "ui.watchlist.rail.sector.other"}


def test_the_board_asks_no_source(lifecycle_client, monkeypatch):  # noqa: F811
    def forbidden(*args, **kwargs):
        raise AssertionError("the board must not ask a source")

    monkeypatch.setattr(stock_quotes, "fetch_stock_quotes", forbidden)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
    lifecycle_client.post("/api/v1/watchlist/import", json={"text": "AAPL BRK.B NOLOCAL"})
    body = lifecycle_client.get("/api/v1/watchlist/board").json()
    assert [item["ticker"] for item in body["items"]] == ["AAPL", "BRK-B", "NOLOCAL"]
    with session() as s:
        # The only queued work is the local read-ahead, never a provider request.
        assert list(s.scalars(select(Job.kind))) == ["page_snapshot"]
