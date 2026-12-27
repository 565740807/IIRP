"""Linking long-term stocks to their CIK from saved lists, intervals and SEC's ticker table."""
import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

from iirp.db import session
from iirp.jobs.batches import defaults
from iirp.jobs.handlers import execute_business
from iirp.jobs.queue import claim, create_job
from iirp.market import constituents, issuer_links, long_prices
from iirp.models import IndexMembership, Issuer, LongPriceSeries, Security, WatchlistItem
from iirp.sec.fetch import run_sec_operation
from sqlalchemy import select

from tests.market.test_long_prices import no_etfs
from tests.market.test_market_lifecycle import (  # noqa: F401
    clean_market,
    market_database,
)

SAVED = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
BERKSHIRE, ALPHA, OTHER, LATER = "0001067983", "0000000011", "0000000022", "0000000033"


def lists(s, **members):
    """Save index lists whose members carry the given CIK (None for none)."""
    for name, rows in members.items():
        constituents.persist_success(s, name, [
            {"index_name": name, "ticker": ticker, "cik": cik, "name": f"{ticker} Inc",
             "industry": None, "sub_industry": None, "classification": None}
            for ticker, cik in rows.items()], at=SAVED)


def table(*rows):
    return json.dumps({"fields": ["cik", "name", "ticker", "exchange"],
                       "data": [[int(cik), f"{ticker} Corp", ticker, "NYSE"]
                                for ticker, cik in rows]}).encode()


def ciks(s):
    """CIK per long-term stock; funds and indexes are never linked."""
    return {row.symbol: row.issuer_id for row in s.scalars(
        select(Security).join(LongPriceSeries, LongPriceSeries.security_id == Security.id))
        if row.symbol not in long_prices.funds()}


def test_list_interval_and_sec_table_ciks_link_stocks_once(monkeypatch):
    no_etfs(monkeypatch)
    with session() as s, s.begin():
        defaults(s)
        # The list writes classes with "." and the series with "-"; one CIK for both classes.
        lists(s, sp500={"BRK.B": BERKSHIRE, "BRK.A": BERKSHIRE, "AAA": ALPHA, "NOCIK": None})
        # A former member known only from an interval's CIK.
        s.add(IndexMembership(index_name="sp500", ticker="OLD", cik=OTHER,
                              joined_on=date(2018, 1, 2), removed_on=date(2024, 6, 3),
                              source="observed"))
        s.add(WatchlistItem(ticker="WAT"))
        s.flush()
        long_prices.reconcile(s)
        assert ciks(s) == {"BRK-B": BERKSHIRE, "BRK-A": BERKSHIRE, "AAA": ALPHA, "OLD": OTHER,
                           "NOCIK": None, "WAT": None}
        assert s.get(Issuer, BERKSHIRE).name == "BRK.A Inc"
        # SEC's table names the watched stock; SPY is a fund and stays unlinked.
        rows = issuer_links.ticker_table(run_sec_operation(
            "sec_identity", {}, fetch=lambda url: table(("WAT", LATER), ("SPY", "884394"))))
        assert issuer_links.link(s, rows) == {"linked": {"WAT": LATER}, "conflicts": {}}
        assert ciks(s)["WAT"] == LATER and s.get(Issuer, LATER).name == "WAT Corp"
        # Running again changes nothing, and a linked stock is not relinked by other evidence.
        assert issuer_links.link(s, issuer_links.ticker_table(run_sec_operation(
            "sec_identity", {}, fetch=lambda url: table(("AAA", OTHER))))) \
            == {"linked": {}, "conflicts": {}}
        long_prices.reconcile(s)
        assert ciks(s)["AAA"] == ALPHA and ciks(s)["NOCIK"] is None


def test_a_code_with_two_ciks_is_not_linked_and_is_reported(monkeypatch):
    no_etfs(monkeypatch)
    with session() as s, s.begin():
        defaults(s)
        lists(s, sp500={"AAA": ALPHA, "BBB": OTHER}, nasdaq100={"AAA": ALPHA})
        # A code that named another company in an earlier interval.
        s.add(IndexMembership(index_name="nasdaq100", ticker="BBB", cik=LATER,
                              joined_on=date(2017, 1, 3), removed_on=date(2019, 1, 2),
                              source="observed"))
        s.flush()
        long_prices.reconcile(s)
        assert ciks(s) == {"AAA": ALPHA, "BBB": None}
        result = issuer_links.link(s)
        assert result == {"linked": {}, "conflicts": {"BBB": [OTHER, LATER]}}
        assert issuer_links.link(s) == result


def test_the_sec_table_disagreeing_with_a_list_links_neither():
    with session() as s, s.begin():
        defaults(s)
        lists(s, sp500={"CCC": ALPHA})
        security = Security(symbol="CCC", instrument="EQUITY")
        s.add(security)
        s.flush()
        s.add(LongPriceSeries(symbol="CCC", security_id=security.id, retain_from=date(2016, 1, 1)))
        s.flush()
        rows = [{"ticker": "CCC", "cik": OTHER, "name": "CCC Corp"}]
        assert issuer_links.link(s, rows) == {"linked": {}, "conflicts": {"CCC": [ALPHA, OTHER]}}
        assert security.issuer_id is None


def test_an_identity_job_links_other_stocks_from_the_table_it_read(monkeypatch):
    no_etfs(monkeypatch)
    with session() as s, s.begin():
        defaults(s)
        lists(s, sp500={"DDD": None, "EEE": None})
        long_prices.reconcile(s)
    payload = table(("DDD", ALPHA), ("EEE", OTHER), ("ZZZ", LATER))
    create_job("sec_identity", {"tickers": ["DDD"]})
    job = claim(allowed_kinds={"sec_identity"})
    runner = SimpleNamespace(run=lambda kind, target, checkpoint: {
        "ok": True, "data": run_sec_operation(kind, target, fetch=lambda url: payload)})
    execute_business(job, runner=runner)
    with session() as s:
        # One request: EEE is linked from the same table, ZZZ has no series.
        assert ciks(s) == {"DDD": ALPHA, "EEE": OTHER}
        assert s.get(Issuer, LATER) is None


def test_a_watched_stock_is_linked_from_the_codes_kept_from_sec_s_table(monkeypatch):
    no_etfs(monkeypatch)
    with session() as s, s.begin():
        defaults(s)
        lists(s, sp500={"AAA": ALPHA})
        # The last table read kept each saved issuer's codes; a stock watched later is in no list.
        s.add_all([Issuer(id=LATER, name="Watched Inc", sec_tickers="WAT, WAT-B"),
                   Issuer(id=OTHER, name="Other Inc", sec_tickers="AAA")])
        s.add(WatchlistItem(ticker="WAT-B"))
        s.flush()
        long_prices.reconcile(s)
        # AAA's list and the kept codes disagree: it is reported, not linked.
        assert ciks(s) == {"AAA": None, "WAT-B": LATER}
        assert issuer_links.link(s) == {"linked": {}, "conflicts": {"AAA": [ALPHA, OTHER]}}
        assert s.get(Issuer, LATER).name == "Watched Inc"
