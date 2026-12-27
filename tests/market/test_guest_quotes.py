"""A guest reads saved intraday quotes of public codes and of their own codes only
(``iirp.guest.quotes``): the owner's pages keep fresh what the owner looks at, which would
otherwise tell a guest the owner's watchlist. Disposable iirp_v1_test_* database."""
from datetime import timedelta

import pytest
from iirp.config import settings
from iirp.db import session
from iirp.guest import REQUEST
from iirp.market.stock_quotes import request_stock_quotes, shown_quotes, stock_quote_views
from iirp.models import (
    GuestRequest,
    GuestSandbox,
    GuestWatchlistItem,
    IndexConstituent,
    MarketQuote,
    now,
)

from tests.market.test_market_lifecycle import clean_market, market_database  # noqa: F401

# An index member, a benchmark fund, a code only the owner looks at, two of a guest's own.
MEMBER, FUND, OWNERS, ASKED, LISTED = "BRK-B", "QQQ", "OWNR", "ASKD", "LIST"
SANDBOX = "guest-quotes-sandbox"


@pytest.fixture
def quotes():
    stamp = now()
    with session() as s, s.begin():
        s.add(IndexConstituent(index_name="sp500", ticker="BRK.B", name="SYNTHETIC B",
                               updated_at=stamp))
        for code in (MEMBER, FUND, OWNERS, ASKED, LISTED):
            s.add(MarketQuote(symbol=code, fetched_at=stamp, data={
                "symbol": code, "value": "10", "status": "LIVE", "fetched_at": stamp.isoformat()}))
        s.add(GuestSandbox(id=SANDBOX, principal="0" * 32, created_at=stamp,
                           expires_at=stamp + timedelta(hours=3)))
        s.flush()
        s.add(GuestWatchlistItem(sandbox_id=SANDBOX, ticker=LISTED, added_at=stamp))
        # Asked a minute before its quote was fetched (by that request).
        s.add(GuestRequest(sandbox_id=SANDBOX, kind="quotes", request_key="asked",
                           payload={"body": {"symbols": [ASKED], "manual": False}},
                           created_at=stamp - timedelta(minutes=1)))
    return [MEMBER, FUND, OWNERS, ASKED, LISTED]


def test_the_owner_reads_every_saved_quote(quotes):
    with session() as s:
        assert set(shown_quotes(s, quotes)) == set(quotes)


def test_an_anonymous_guest_reads_public_quotes_only(quotes, monkeypatch):
    monkeypatch.setattr(settings(), "guest", True)
    with session() as s:
        assert set(shown_quotes(s, quotes)) == {MEMBER, FUND}
        views = {view["symbol"]: view for view in stock_quote_views(s, quotes)}
    # Any other code reads as not quoted yet: its page shows the last close.
    assert views[OWNERS]["status"] == "NOT_FETCHED" and views[OWNERS]["value"] is None
    assert views[MEMBER]["status"] == "LIVE"


def test_a_guest_reads_the_quotes_of_their_own_codes(quotes):
    token = REQUEST.set({"sandbox": SANDBOX, "made": set()})
    try:
        with session() as s:
            assert set(shown_quotes(s, quotes)) == {MEMBER, FUND, ASKED, LISTED}
    finally:
        REQUEST.reset(token)


def test_a_guest_does_not_read_a_quote_fetched_before_they_asked(quotes):
    """The owner's rail refreshed it before the guest asked: only a fetch since the ask, which
    the guest's request makes, is theirs to read."""
    stamp = now()
    with session() as s, s.begin():
        s.add(MarketQuote(symbol="OWNQ", fetched_at=stamp - timedelta(minutes=10), data={
            "symbol": "OWNQ", "value": "10", "status": "LIVE",
            "next_refresh_at": (stamp + timedelta(minutes=10)).isoformat()}))
        s.add(GuestRequest(sandbox_id=SANDBOX, kind="quotes", request_key="owner-fresh",
                           payload={"body": {"symbols": ["OWNQ"], "manual": False}},
                           created_at=stamp))
    token = REQUEST.set({"sandbox": SANDBOX, "made": set(), "at": stamp})
    try:
        with session() as s:
            assert "OWNQ" not in shown_quotes(s, ["OWNQ"])
        with session() as s, s.begin():
            # Not due by its own next refresh, but older than the guest's request: fetched again.
            assert request_stock_quotes(s, ["OWNQ"]) == []
            assert request_stock_quotes(s, ["OWNQ"], since=stamp)
            s.get(MarketQuote, "OWNQ").fetched_at = stamp + timedelta(seconds=5)
        with session() as s:
            assert "OWNQ" in shown_quotes(s, ["OWNQ"])
    finally:
        REQUEST.reset(token)
