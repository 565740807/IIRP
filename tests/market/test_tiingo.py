"""Synthetic Tiingo Starter responses, including failed calls and exhausted budgets."""

import io
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zipfile import ZipFile

import httpx
import pytest
from iirp import source_requests
from iirp.db import session
from iirp.market import tiingo
from iirp.models import SourcePoll, SourceRequestDay
from sqlalchemy import select

from tests.market.test_market_lifecycle import clean_market, market_database  # noqa: F401

STAMP = datetime(2025, 1, 31, 20, 0, tzinfo=tiingo.EST)
START, END = date(2024, 7, 1), date(2024, 7, 8)
SPANS = [(START, END)]
CATALOGUE = """ticker,exchange,assetType,priceCurrency,startDate,endDate
OLD,NASDAQ,Stock,USD,2009-12-01,2024-07-08
REUSED,NYSE,Stock,USD,2024-09-01,2025-01-31
DUP,NYSE,Stock,USD,1998-01-01,2024-07-08
DUP,NYSE,ETF,USD,2024-09-01,2025-01-31
NEXT,NYSE,Stock,USD,1998-01-01,2024-12-31
NEXT,NYSE,Stock,USD,2024-08-01,2025-01-31
CLOSED,NYSE,Stock,USD,1998-01-01,2024-08-30
CAD,TSX,Stock,CAD,1998-01-01,2024-07-08
ACQ,NYSE,Stock,USD,1998-01-01,2024-07-05
GONE,NYSE,Stock,USD,1998-01-01,2024-06-20
BANKQ,PINK,Stock,USD,1998-01-01,2024-07-08
STRAY,NYSE,Stock,USD,1998-01-01,2024-07-08
STRAY,,Stock,USD,2018-11-09,2018-11-09
TWICE,NYSE,Stock,USD,1998-01-01,2024-07-08
TWICE,NASDAQ,Stock,USD,2001-01-01,2024-07-08
LABEL,NYSE,ETF,USD,1998-01-01,2024-07-08
NEWCODE,NASDAQ,Stock,USD,1998-01-01,2025-01-31
CHAIN,NYSE,Stock,USD,1998-01-01,2024-09-05
LIVE,NYSE,Stock,USD,1998-01-01,2025-01-31
BOTH,NYSE,Stock,USD,1984-09-07,2024-07-08
BOTH,NYSE,Stock,USD,1985-02-04,2024-08-30
SAME,NYSE,Stock,USD,1998-01-01,2024-07-08
SAME,NASDAQ,Stock,USD,1998-01-01,2024-07-08
"""
PRICES = """date,open,high,low,close,volume,adjClose,divCash,splitFactor
2024-07-01,98,101,97,100,1000,49,2,1
2024-07-02,49,51,45,50,2000,49.5,0,2
2024-07-03,51,51,45,50,2500,49.5,0,1
2024-07-05,51,51,45,50,2500,49.5,0,1
2024-07-08,50,52,49,51,3000,51,0,1
"""


def mapped(monkeypatch, tickers=None, halts=None):
    """``tickers`` as the hand-kept table and ``halts`` as the checked halts."""
    real = tiingo.refresh()
    config = {**real, "tiingo": {**real["tiingo"], "tickers": tickers or {},
                                 "halts": halts or {}}}
    monkeypatch.setattr(tiingo, "refresh", lambda: config)


def entry(ticker, listed="1998-01-01", through=END, **extra):
    return {"ticker": ticker, "listed": date.fromisoformat(listed), "through": through, **extra}


@pytest.fixture
def source(monkeypatch):
    def install(*, token="example", prices=PRICES, status=200, catalogue_status=200,
                answers=None):
        """``answers`` maps other Tiingo codes to their (status, prices)."""
        requests = []

        def request(req):
            requests.append(req)
            if str(req.url) == tiingo.CATALOG:
                assert "authorization" not in req.headers
                return httpx.Response(catalogue_status, content=source_zip())
            code = req.url.path.split("/")[-2]
            assert str(req.url).startswith(f"{tiingo.DAILY}/{code}/prices?")
            assert req.headers["authorization"] == "Token " + token
            if code in (answers or {}):
                answer_status, answer = answers[code]
                return httpx.Response(answer_status, text=answer)
            assert code == "OLD"
            params = {"startDate": str(START), "endDate": str(END), "format": "csv"}
            assert dict(req.url.params) == params
            return httpx.Response(status, text=prices)

        transport = httpx.MockTransport(request)
        monkeypatch.setattr(source_requests, "transport", lambda: transport)
        monkeypatch.setattr(tiingo.settings(), "tiingo_api_key", token)
        monkeypatch.setattr(tiingo, "now", lambda: STAMP)
        return requests

    def forget():
        tiingo.listings.cache_clear()
        tiingo._catalogue_file(STAMP.date()).unlink(missing_ok=True)

    forget()
    yield install
    forget()


def test_no_key_skips_catalogue_and_budget(source):
    requests = source(token="")
    assert tiingo.fetch("OLD", START, END, SPANS)["outcome"] == "disabled"
    assert requests == []
    with session() as s:
        assert s.get(SourcePoll, tiingo.PROVIDER) is None


def test_listing_must_cover_each_span_and_be_unambiguous(source):
    requests = source()
    assert {ticker: tiingo.fetch(ticker, START, END, SPANS)["outcome"]
            for ticker in ("REUSED", "BOTH", "CAD", "ABSENT")} == {
        "REUSED": "listing_active", "BOTH": "ambiguous_listing", "CAD": "no_listing",
        "ABSENT": "no_listing"}
    assert len(requests) == 1


def source_zip():
    archive = io.BytesIO()
    with ZipFile(archive, "w") as zipped:
        zipped.writestr("supported_tickers.csv", CATALOGUE)
    return archive.getvalue()


def _catalogue(monkeypatch, tickers):
    """The parsed synthetic catalogue, with ``tickers`` as the hand-kept table."""
    mapped(monkeypatch, tickers)
    monkeypatch.setattr(tiingo, "_catalogue_zip", lambda _day: source_zip())
    return tiingo.listings.__wrapped__(STAMP.date())


def match(catalogue, symbol, spans=SPANS):
    """The matched code and spans, or the outcome naming why there is none."""
    try:
        listing, covered = tiingo.matching(catalogue, symbol, spans)
    except tiingo.Unavailable as exc:
        return exc.outcome
    return listing.ticker, listing.end, covered


@pytest.mark.parametrize(("symbol", "expected"), [
    # An index removal days after the last trade: the span ends at the last trade (07-05).
    ("ACQ", ("ACQ", date(2024, 7, 5), [(START, date(2024, 7, 5))])),
    # A one-day listing that ended years earlier does not hide the served one.
    ("STRAY", ("STRAY", END, SPANS)),
    # Removed more than removal_grace_days after the last trade: not covered.
    ("GONE", "no_listing"),
    # Two listings ending together, on two exchanges or not; or two lasting listings over the
    # membership (another company took the code over with its own older history).
    ("TWICE", "ambiguous_listing"),
    ("SAME", "ambiguous_listing"),
    ("BOTH", "ambiguous_listing"),
    # The code's next listing began after the membership: it holds none of its prices. The
    # earlier one is cut the day before it, when the catalogue dates its end later.
    ("DUP", ("DUP", END, SPANS)),
    ("NEXT", ("NEXT", date(2024, 7, 31), SPANS)),
    # A stock the catalogue labels an ETF; a code still trading, which Yahoo would have.
    ("LABEL", "no_listing"),
    ("LIVE", "listing_active"),
    # A bankrupt company's "Q" code is another code: matched only by a hand-kept entry.
    ("BANK", "no_listing"),
])
def test_rules_match_only_one_ended_stock_listing_by_the_own_code(monkeypatch, symbol, expected):
    assert match(_catalogue(monkeypatch, {}), symbol) == expected


def test_an_entry_names_the_listing_checked_and_the_last_day_of_the_security(monkeypatch):
    catalogue = _catalogue(monkeypatch, {
        "LABEL": entry("LABEL", through=date(2024, 7, 5), etf=True),
        "RENAMED": entry("NEWCODE", through=date(2024, 7, 3)),
        "BANK": entry("BANKQ"),
        "UNLABELLED": entry("LABEL"),
        "MOVED": entry("BANKQ", listed="1999-01-01"),
        "OLD": entry("GONE", through=date(2024, 6, 20)),
        "EARLY": entry("ACQ", through=END),
        "FIRST": entry("BOTH", listed="1984-09-07", closes={str(START): 100}),
        "NEITHER": entry("BOTH", listed="1990-01-01", closes={str(START): 100})})
    # Cut at the last day of the security, though the listing goes on (still trading).
    assert match(catalogue, "LABEL") == ("LABEL", date(2024, 7, 5), [(START, date(2024, 7, 5))])
    assert match(catalogue, "RENAMED") == ("NEWCODE", date(2024, 7, 3),
                                           [(START, date(2024, 7, 3))])
    assert match(catalogue, "BANK") == ("BANKQ", END, SPANS)
    # An ETF label not accepted by hand, a catalogue record changed since it was checked, or a
    # listing ending before the security's last day: checked again by hand first.
    for symbol in ("UNLABELLED", "MOVED", "EARLY", "NEITHER"):
        assert match(catalogue, symbol) == "mapping_changed"
    assert match(catalogue, "OLD") == "no_listing"
    # One of two listings of the time, when the entry has closes to tell them apart by.
    assert match(catalogue, "FIRST") == ("BOTH", END, SPANS)


@pytest.mark.parametrize(("closes", "saved"), [
    ({"2024-07-01": 100.4, "2024-07-08": 51}, True),  # as traded, before the 2:1 split
    ({"2024-07-01": 50}, False),                      # another company's, or another class's
    ({"2024-07-01": 100, "2024-07-08": 52}, False),
    ({"2024-07-04": 100}, False),                     # a day without a bar
    ({"2023-07-03": 100}, False),                     # none on a day the answer spans
])
def test_an_entry_with_published_closes_needs_an_answer_holding_them(source, monkeypatch,
                                                                     closes, saved):
    source(answers={"BOTH": (200, PRICES)})
    mapped(monkeypatch, {"FIRST": entry("BOTH", listed="1984-09-07", closes=closes)})
    result = tiingo.fetch("FIRST", START, END, SPANS)
    assert ("records" in result) is saved
    assert result.get("outcome") == (None if saved else "identity_conflict")


def test_matched_code_is_requested_up_to_the_last_day_and_counted(source, monkeypatch):
    last = date(2024, 7, 5)
    requests = source(answers={"BANKQ": (200, "\n".join(PRICES.splitlines()[:-1]))})
    mapped(monkeypatch, {"BANK": entry("BANKQ", through=last)})
    result = tiingo.fetch("BANK", START, END, SPANS)
    assert result["symbol"] == "BANK"
    assert result["listing"] == {"ticker": "BANKQ", "exchange": "PINK", "start": str(START),
                                 "end": str(last)}
    assert str(requests[-1].url).startswith(tiingo.DAILY + "/BANKQ/prices?")
    assert dict(requests[-1].url.params)["endDate"] == str(last)
    with session() as s:
        assert s.get(SourcePoll, tiingo.PROVIDER).catchup["symbols"] == ["BANKQ"]


# Another security under the same code after a break longer than reused_gap_days.
LATER = """2024-09-03,10,10,10,10,100,10,0,1
2024-09-04,10,10,10,10,100,10,0,4
2024-09-05,3,3,3,3,400,3,0,1
"""


def test_history_after_a_break_belongs_to_another_security(source):
    source(answers={"CHAIN": (200, PRICES + LATER)})
    chained = tiingo.fetch("CHAIN", START, date(2024, 9, 5), SPANS)
    assert chained["listing"] == {"ticker": "CHAIN", "exchange": "NYSE", "start": str(START),
                                  "end": str(END), "listed_through": "2024-09-05"}
    # The later security's 4:1 split does not rebase the kept prices.
    assert chained["records"] == tiingo.fetch("OLD", START, END, SPANS)["records"]


def test_a_break_inside_the_membership_saves_nothing(source):
    source(answers={"CHAIN": (200, PRICES + LATER)})
    spans = [(START, date(2024, 9, 5))]
    assert tiingo.fetch("CHAIN", START, date(2024, 9, 5), spans)["outcome"] == (
        "incomplete_history")


def test_a_recycled_code_answered_without_a_bar_saves_nothing(source):
    """Tiingo lists the earlier company but may keep only the later one's prices."""
    requests = source(answers={"DUP": (200, PRICES.splitlines()[0])})
    assert tiingo.fetch("DUP", START, END, SPANS)["outcome"] == "incomplete_history"
    assert dict(requests[-1].url.params)["endDate"] == str(END)


STALE = """2024-07-09,51,51,51,51,0,51,0,1
2024-07-10,51,51,51,51,0,51,0,1
"""


@pytest.mark.parametrize(("prices", "end"), [
    (PRICES, END),
    # Repeated prices without volume, then a gap, then one more: none of them a trade.
    (PRICES + STALE + "2024-07-15,51,51,51,51,0,51,0,1\n", END),
    # A 2:1 split after the gap does not rebase the prices kept before it.
    (PRICES + "2024-07-15,25,25,25,25,90,25,0,2\n", END),
    # The last trade a session before the membership's end, within removal_grace_days.
    ("\n".join(PRICES.splitlines()[:-1]), date(2024, 7, 5)),
])
def test_a_history_ends_at_the_last_trade_not_at_the_catalogues_later_end(source, prices, end):
    """CLOSED's listing ends on 2024-08-30 in the catalogue; it was acquired in July."""
    source(answers={"CLOSED": (200, prices)})
    result = tiingo.fetch("CLOSED", START, date(2024, 12, 31), SPANS)
    assert result["listing"] == {"ticker": "CLOSED", "exchange": "NYSE", "start": str(START),
                                 "end": str(end), "listed_through": "2024-08-30"}
    assert result["records"][-1]["date"] == str(end)
    assert result["records"][0]["close"] == "50"


def test_a_session_missing_between_the_first_and_last_bar_saves_nothing(source, monkeypatch):
    """Without the split day (07-02) the earlier prices would stay unrebased, twice their
    value; a missing ordinary day is as unexplained, unless checked by hand as a halt."""
    lines = PRICES.splitlines()
    for missing in (2, 3):
        source(prices="\n".join(lines[:missing] + lines[missing + 1:]))
        assert tiingo.fetch("OLD", START, END, SPANS) == {
            "provider": "tiingo", "outcome": "incomplete_history",
            "missing": [lines[missing][:10]]}
    mapped(monkeypatch, halts={"OLD": ["2024-07-03"]})
    halted = tiingo.fetch("OLD", START, END, SPANS)["records"]
    assert [record["date"] for record in halted] == [
        "2024-07-01", "2024-07-02", "2024-07-05", "2024-07-08"]
    assert halted[0]["close"] == "50"


def test_a_checked_halt_may_end_a_span_or_break_the_history(source, monkeypatch):
    """A halt on the first session (a span's end), and a halt longer than reused_gap_days
    inside the membership, both listed in [tiingo.halts]: the same security."""
    lines = PRICES.splitlines()
    source(prices="\n".join(lines[:1] + lines[2:]))
    assert tiingo.fetch("OLD", START, END, SPANS)["outcome"] == "incomplete_history"
    mapped(monkeypatch, halts={"OLD": [str(START)]})
    assert tiingo.fetch("OLD", START, END, SPANS)["records"][0]["date"] == "2024-07-02"

    def bar(day):
        return tiingo.Bar(day, {"close": 1}, 1, 0, 1)

    rows = [bar(START), bar(date(2024, 7, 2)), bar(date(2024, 8, 20)), bar(date(2024, 8, 21))]
    spans = [(START, date(2024, 8, 21))]
    with pytest.raises(tiingo.Unavailable):
        tiingo.unbroken(rows, spans)
    halted = set(tiingo.sessions(date(2024, 7, 3), date(2024, 8, 19)))
    assert tiingo.unbroken(rows, spans, halted) == rows


def test_prices_adjust_splits_but_leave_dividends_in_price_returns(source):
    requests = source()
    result = tiingo.fetch("OLD", START, END, SPANS)
    assert result["provider"] == "tiingo"
    first, split, *_ = result["records"]
    assert first == {"date": str(START), "open": "49", "high": "50.5", "low": "48.5",
                     "close": "50", "volume": "2000", "dividends": "1", "splits": "0"}
    assert split["splits"] == "2"
    assert split["close"] == "50"
    assert len(requests) == 2
    with session() as s:
        assert sum(s.scalars(select(SourceRequestDay.requests)
                             .where(SourceRequestDay.source == "tiingo"))) == 2


@pytest.mark.parametrize(("status", "prices", "outcome"), [
    (404, "no history", "http_error"),
    (429, "rate limited", "http_error"),
    (503, "provider unavailable", "http_error"),
    (200, "\n".join(PRICES.splitlines()[:1] + PRICES.splitlines()[2:]), "incomplete_history"),
    (200, PRICES.replace(",0,2", ",0,NaN"), "invalid_response"),
])
def test_failed_or_short_response_cannot_publish_records(source, status, prices, outcome):
    requests = source(status=status, prices=prices)
    result = tiingo.fetch("OLD", START, END, SPANS)
    assert result["outcome"] == outcome
    assert "records" not in result
    if status == 429:
        assert tiingo.fetch("OLD", START, END, SPANS)["outcome"] == "deferred"
        assert len(requests) == 2
    with session() as s:
        assert s.get(SourcePoll, tiingo.PROVIDER).catchup["daily"] == 1


def test_catalogue_is_shared_between_processes_and_failures_wait(source):
    requests = source()
    assert tiingo.fetch("ABSENT", START, END, SPANS)["outcome"] == "no_listing"
    tiingo.listings.cache_clear()  # A new worker process reads the day's saved catalogue.
    assert tiingo.fetch("ABSENT", START, END, SPANS)["outcome"] == "no_listing"
    assert len(requests) == 1


def test_failed_catalogue_is_not_downloaded_again_within_an_hour(source, monkeypatch):
    requests = source(catalogue_status=500)
    assert tiingo.fetch("OLD", START, END, SPANS)["outcome"] == "http_error"
    second = tiingo.fetch("OLD", START, END, SPANS)
    assert second == {"provider": "tiingo", "outcome": "deferred",
                      "retry_at": (STAMP + timedelta(hours=1)).isoformat()}
    assert len(requests) == 1
    monkeypatch.setattr(tiingo, "now", lambda: STAMP + timedelta(hours=1, seconds=1))
    tiingo.fetch("OLD", START, END, SPANS)
    assert len(requests) == 2


@pytest.fixture
def whole_hour(monkeypatch):
    """No part of the hourly cap kept for the latest session's late bars (``test_tiingo_latest``)."""
    monkeypatch.setitem(tiingo.refresh()["tiingo"]["latest"], "enabled", False)


def _sent(at, count):
    return [(at - timedelta(minutes=59) + timedelta(seconds=index)).isoformat()
            for index in range(count)]


def test_hourly_cap_is_a_rolling_window(whole_hour):
    """50 requests in the minute before a clock hour still fill the next hour's window."""
    tiingo.reserve("OLD", STAMP)
    burst = [STAMP - timedelta(minutes=1) + timedelta(seconds=index) for index in range(50)]
    with session() as s, s.begin():
        row = s.get(SourcePoll, tiingo.PROVIDER)
        row.catchup = {**row.catchup, "recent": [sent.isoformat() for sent in burst]}
    with pytest.raises(tiingo.Unavailable) as error:
        tiingo.reserve("OLD", STAMP)
    assert error.value.retry_at == burst[0] + timedelta(hours=1)
    tiingo.reserve("OLD", burst[0] + timedelta(hours=1))
    with session() as s:
        assert len(s.get(SourcePoll, tiingo.PROVIDER).catchup["recent"]) == 50


@pytest.mark.parametrize(("counts", "at", "ticker", "wait"), [
    ({"recent": _sent(STAMP, 50)}, STAMP, "OLD", timedelta(minutes=1)),
    ({"daily": 1000}, STAMP, "OLD", timedelta(hours=4)),
    ({"symbols": list(map(str, range(500)))}, STAMP, "NEW", timedelta(hours=4)),
    ({"bytes": 1_000_000_000}, STAMP, "OLD", timedelta(hours=4)),
])
def test_fixed_free_tier_caps(whole_hour, counts, at, ticker, wait):
    tiingo.reserve("OLD", STAMP)
    with session() as s, s.begin():
        row = s.get(SourcePoll, tiingo.PROVIDER)
        row.catchup = {**row.catchup, **counts}
    with pytest.raises(tiingo.Unavailable) as error:
        tiingo.reserve(ticker, at)
    assert error.value.retry_at == at + wait
    tiingo.reserve(ticker, at + wait)


def test_no_request_is_sent_between_eastern_midnight_and_midnight_est():
    """Tiingo resets "at midnight EST". In summer Eastern midnight comes an hour earlier; a
    request in that hour would fall on another day by one reading than by the other."""
    summer = datetime(2025, 7, 1, 0, 30, tzinfo=tiingo.ET)
    reset = datetime(2025, 7, 1, tzinfo=tiingo.EST)
    with pytest.raises(tiingo.Unavailable) as error:
        tiingo.reserve("OLD", summer)
    assert error.value.retry_at == reset
    tiingo.reserve("OLD", reset)
    with session() as s:
        state = s.get(SourcePoll, tiingo.PROVIDER).catchup
    assert (state["day"], state["month"], state["daily"]) == ("2025-07-01", "2025-07-01", 1)
    # In winter the two midnights are the same.
    tiingo.reserve("OLD", datetime(2026, 1, 2, 0, 5, tzinfo=tiingo.ET))


def test_concurrent_requests_cannot_claim_same_last_slot(whole_hour):
    tiingo.reserve("OLD", STAMP)
    with session() as s, s.begin():
        row = s.get(SourcePoll, tiingo.PROVIDER)
        row.catchup = {**row.catchup, "recent": _sent(STAMP, 49)}

    def claim(ticker):
        try:
            tiingo.reserve(ticker, STAMP)
            return True
        except tiingo.Unavailable:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(claim, ["FIRST", "SECOND"])) == [False, True]
    with session() as s:
        assert len(s.get(SourcePoll, tiingo.PROVIDER).catchup["recent"]) == 50
