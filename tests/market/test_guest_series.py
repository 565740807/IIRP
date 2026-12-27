"""A guest reads the long-term prices as if the owner kept no watchlist (``long_prices.owner_only``).

A series held only for the owner's watchlist (or a feature's retained codes) is absent to a
guest process and to the worker carrying out a guest's request; series an index, a past
membership or a feature's own list keeps stay readable. Disposable iirp_v1_test_* database.
"""
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from iirp.analysis.calendar import previous_session
from iirp.analysis.sectors import stocks_today
from iirp.config import settings
from iirp.db import session
from iirp.extensions import KeptSeries
from iirp.guest import PLANNING, REQUEST
from iirp.jobs import planner
from iirp.jobs.batch_views import linked_jobs
from iirp.market import company_size, long_prices, refresh
from iirp.market.cache import current_cache, display_caches, persist_prices, price_bars
from iirp.market.reads import kept_codes
from iirp.market.split_reads import saved_splits
from iirp.models import (
    Batch,
    CompanyShares,
    GuestPriceCache,
    GuestSandbox,
    GuestWatchlistItem,
    IndexMembership,
    Issuer,
    Job,
    LongPriceBar,
    LongPriceSeries,
    PriceCache,
    PriceCacheBar,
    RequestScope,
    Security,
    StockSize,
    WatchlistItem,
    now,
)
from sqlalchemy import select

from tests.market.test_kept_series import kept  # noqa: F401
from tests.market.test_long_prices import LAST, STAMP, clock, response, target  # noqa: F401
from tests.market.test_long_prices import series as new_series
from tests.market.test_market_lifecycle import bar, clean_market, market_database  # noqa: F401

# Held only for the owner; past member; a feature's own series; a current index's series.
OWNED, FORMER, KEPT, MEMBER = "OWNED", "FORMER", "KEPT", "MEMBER"
SANDBOX = "guest-series-sandbox"


def stored(s, symbol, details):
    security = Security(symbol=symbol, name=f"SYNTHETIC {symbol}", instrument="EQUITY",
                        currency="USD", exchange="NYQ", calendar="XNYS", status="VERIFIED",
                        metadata_json={})
    s.add(security)
    s.flush()
    first = LAST - timedelta(days=30)
    row = LongPriceSeries(symbol=symbol, security_id=security.id, retain_from=first,
                          start_date=first, end_date=LAST, complete_through=LAST,
                          fetched_at=now(), needs_full=False, details={**details, "records": 1})
    s.add(row)
    s.flush()
    s.add(LongPriceBar(cache_id=row.id, session_date=LAST, open=10, high=10, low=10, close=10,
                       volume=100, status="VALID"))
    s.add(StockSize(symbol=symbol, close=10, close_on=LAST, dollar_volume=1000, computed_at=now()))
    return security.id


@pytest.fixture
def series(kept):  # noqa: F811
    kept.append(KeptSeries(KEPT, 2000))
    watched = {long_prices.WATCHED: True}
    with session() as s, s.begin():
        # The past member and the feature's series are watched as well; an idle round has passed
        # them (``REACHED``), as it would have downloaded them unwatched.
        reached = {**watched, long_prices.REACHED: True}
        ids = {OWNED: stored(s, OWNED, watched), FORMER: stored(s, FORMER, reached),
               KEPT: stored(s, KEPT, reached), MEMBER: stored(s, MEMBER, {})}
        # A watched past member is marked watched; unwatched, it would be kept as a past member.
        s.add(IndexMembership(index_name="sp500", ticker=FORMER, joined_on=date(2010, 1, 4),
                              removed_on=LAST - timedelta(days=400)))
        s.add_all(WatchlistItem(ticker=code, added_at=now()) for code in (OWNED, FORMER, KEPT))
        s.add(GuestSandbox(id=SANDBOX, principal="0" * 32, created_at=now(),
                           expires_at=now() + timedelta(hours=3)))
    return ids


@pytest.fixture
def guest(monkeypatch):
    def switch():
        monkeypatch.setattr(settings(), "guest", True)
    return switch


def test_only_a_series_kept_for_the_owner_alone_is_owner_only(series):
    with session() as s:
        assert long_prices.owner_only(s, [OWNED, FORMER, KEPT, MEMBER, "ABSENT"]) == {OWNED}
        assert long_prices.owner_only(s, ["owned"]) == {OWNED}
        assert long_prices.owner_only(s, []) == set()


def test_the_owner_reads_every_series(series):
    with session() as s:
        assert {current_cache(s, sid).symbol for sid in series.values()} == set(series)
        assert set(display_caches(s, series.values())) == set(series.values())
        assert kept_codes(s, list(series)) == set(series)
        assert set(company_size.lookup(s, symbols=list(series), at=STAMP)[0]) == set(series)
        assert refresh._populated_series(s, series[OWNED]) is not None


def test_a_guest_process_reads_the_owners_series_as_absent(series, guest):
    guest()
    with session() as s:
        assert current_cache(s, series[OWNED]) is None
        assert long_prices.local_series(s, series[OWNED]) is None
        assert long_prices.local_series(s, series[FORMER]) is not None
        assert set(display_caches(s, series.values())) == set(series.values()) - {series[OWNED]}
        # No detail page, no sizes and no update state tell which codes the owner watches.
        assert kept_codes(s, list(series)) == {FORMER, KEPT, MEMBER}
        assert set(company_size.lookup(s, symbols=list(series), at=STAMP)[0]) == {FORMER, KEPT, MEMBER}
        assert refresh._populated_series(s, series[OWNED]) is None


def test_a_guest_gets_no_small_line_of_the_owners_series(series, guest):
    with session() as s, s.begin():
        for security_id in series.values():
            row = s.scalar(select(LongPriceSeries).where(LongPriceSeries.security_id == security_id))
            s.add(LongPriceBar(cache_id=row.id, session_date=previous_session(LAST), open=9, high=9,
                               low=9, close=9, volume=100, status="VALID"))
        licensed_bar(s, series[KEPT])

    def lines():
        with session() as s:
            return {item["symbol"]: item["trend"] and item["trend"]["closes"]
                    for item in stocks_today(s, list(series), STAMP, trend=40)}
    line = ["9.00", "10.00"]
    assert lines() == {OWNED: line, FORMER: line, KEPT: line, MEMBER: line}
    guest()
    assert lines() == {OWNED: None, FORMER: line, KEPT: None, MEMBER: line}


def licensed_bar(s, security_id, day=None):
    """Name the source of one of the security's bars Tiingo's, as its backfill writes them."""
    row = s.scalar(select(LongPriceSeries).where(LongPriceSeries.security_id == security_id))
    bar = s.scalar(select(LongPriceBar).where(LongPriceBar.cache_id == row.id,
                                              *([LongPriceBar.session_date == day] if day else []))
                   .order_by(LongPriceBar.session_date).limit(1))
    bar.provider = "tiingo"
    return row


def test_a_guest_reads_no_series_holding_tiingo_bars(series, guest):
    """Tiingo's free plan licenses its prices to the token holder alone: a series holding a bar
    it wrote reads as absent to a guest, by its symbol, its security or its saved id."""
    with session() as s, s.begin():
        member = licensed_bar(s, series[MEMBER])
    with session() as s:
        assert long_prices.local_series(s, series[MEMBER]) is not None
        assert long_prices.owner_only(s, [MEMBER]) == set()
        assert price_bars(s, series[MEMBER], member.id)[0]
    guest()
    with session() as s:
        assert long_prices.local_series(s, series[MEMBER]) is None
        assert long_prices.local_series(s, series[FORMER]) is not None
        assert long_prices.licensed(s, [MEMBER.lower(), FORMER]) == {MEMBER}
        assert long_prices.owner_only(s, [FORMER, MEMBER, OWNED]) == {MEMBER, OWNED}
        assert set(display_caches(s, series.values())) == (
            set(series.values()) - {series[OWNED], series[MEMBER]})
        assert set(company_size.lookup(s, symbols=list(series), at=STAMP)[0]) == {FORMER, KEPT}
        # An analysis saved the series' id before the bar was written; reading it again is
        # checked against the series as it is now.
        assert price_bars(s, series[MEMBER], member.id) == ([], None)


def test_a_series_is_licensed_until_downloads_replace_each_licensed_bar(guest):
    """A Yahoo update of recent sessions keeps the older Tiingo bars and their mark; a session it
    answers again is its own; a dividend kept from a Tiingo bar stays Tiingo's; a whole range
    answered with every value replaces them all and the series is readable again."""
    first, window = date(2026, 8, 3), date(2026, 10, 1)
    licensed_days = (first, date(2026, 8, 4), date(2026, 10, 2))

    def sources(s):
        return dict(s.execute(select(LongPriceBar.session_date, LongPriceBar.provider).where(
            LongPriceBar.session_date.in_(licensed_days))).all())

    with session() as s, s.begin():
        security = Security(symbol="SYNTH", name="SYNTHETIC", instrument="EQUITY", currency="USD",
                            exchange="NYQ", calendar="XNYS", status="VERIFIED", metadata_json={})
        s.add(security)
        s.flush()
        security_id = security.id
        row = new_series(s, security_id)
        long_prices.persist(s, target(row), response())
        for day in licensed_days:
            stored = s.get(LongPriceBar, (row.id, day))
            stored.provider = "tiingo"
            stored.dividends = Decimal("1") if day == licensed_days[1] else stored.dividends
    with session() as s, s.begin():
        row = s.get(LongPriceSeries, row.id)
        assert not long_prices.persist(s, target(row, full=False, first=window),
                                       response(window)).get("correction")
        assert sources(s) == {first: "tiingo", licensed_days[1]: "tiingo", licensed_days[2]: None}
        assert long_prices.licensed(s, ["SYNTH"]) == {"SYNTH"}
        # The whole range again, without the dividend: the bar's prices are unchanged, so the
        # dividend is kept (``keep_dividends``), and with it its source.
        long_prices.persist(s, target(row), response())
        assert sources(s) == {first: None, licensed_days[1]: "tiingo", licensed_days[2]: None}
        assert s.get(LongPriceBar, (row.id, licensed_days[1])).dividends == 1
    guest()
    with session() as s:
        assert long_prices.local_series(s, security_id) is None
    with session() as s, s.begin():
        row = s.get(LongPriceSeries, row.id)
        answer = response()
        for record in answer["records"]:
            record["dividends"] = "1" if record["date"] == str(licensed_days[1]) else "0"
        long_prices.persist(s, target(row), answer)
        assert set(sources(s).values()) == {None} and long_prices.licensed(s, ["SYNTH"]) == set()
    with session() as s:
        assert long_prices.local_series(s, security_id) is not None


def test_a_guest_reads_the_frames_count_of_a_company_kept_only_for_the_owner(series, guest):
    # Reports are read only for the companies of long-term series: a count read from one for a
    # company whose only series is the owner's would tell a guest it is watched.
    companies = {OWNED: "0000000901", MEMBER: "0000000902", FORMER: "0000000903"}
    read = {"source": "report", "as_of": LAST, "accession": "R"}
    frames = {"frames_shares": 40, "frames_as_of": LAST - timedelta(days=200),
              "frames_source": "cover", "frames_accession": "F"}
    with session() as s, s.begin():
        for code, cik in companies.items():
            s.add(Issuer(id=cik, name=code))
            s.flush()
            s.get(Security, series[code]).issuer_id = cik
        s.add_all([CompanyShares(cik="0000000901", shares=50, **read, **frames, updated_at=now()),
                   CompanyShares(cik="0000000902", shares=60, **read, **frames, updated_at=now()),
                   CompanyShares(cik="0000000903", shares=70, **read, updated_at=now()),
                   # A company no longer watched: no series, no frames count.
                   CompanyShares(cik="0000000904", shares=80, **read, updated_at=now()),
                   CompanyShares(cik="0000000905", shares=90, source="cover", as_of=LAST,
                                 accession="C", updated_at=now())])
    ciks = ["0000000901", "0000000902", "0000000903", "0000000904", "0000000905"]

    def counts():
        with session() as s:
            return {cik: (int(row.shares), row.source)
                    for cik, row in company_size.lookup(s, ciks=ciks, at=STAMP)[1].items()}

    assert counts() == {"0000000901": (50, "report"), "0000000902": (60, "report"),
                        "0000000903": (70, "report"), "0000000904": (80, "report"),
                        "0000000905": (90, "cover")}
    guest()
    assert counts() == {"0000000901": (40, "cover"), "0000000902": (60, "report"),
                        "0000000903": (70, "report"), "0000000905": (90, "cover")}


def test_a_guest_reads_a_filed_class_without_the_owners_codes(series, guest):
    # A filing that names two classes shows the one with a long-term series, else a stock linked
    # to the company, else the first: a guest's choice leaves out the owner's watched code.
    from iirp.insider.prices import issuer_code, issuer_code_context

    with session() as s, s.begin():
        s.add(Issuer(id="0000000911", name="SYNTHETIC OWNED"))
        s.flush()
        s.get(Security, series[OWNED]).issuer_id = "0000000911"

    def chosen():
        with session() as s:
            context = issuer_code_context(s, [("0000000911", "OWNA, OWNED")])["0000000911"]
            return issuer_code("OWNA, OWNED", **context), list(context["mapped"])

    assert chosen() == (OWNED, [OWNED])
    guest()
    assert chosen() == ("OWNA", [])


def test_a_guests_request_reads_as_the_guest_and_finds_their_own_codes(series):
    with session() as s, s.begin():
        s.add(GuestWatchlistItem(sandbox_id=SANDBOX, ticker=OWNED, added_at=now()))
    token = REQUEST.set({"sandbox": SANDBOX, "made": set()})
    try:
        with session() as s:
            # The guest's own code has its detail page; its prices still come as theirs would.
            assert kept_codes(s, [OWNED, MEMBER]) == {OWNED, MEMBER}
            assert current_cache(s, series[OWNED]) is None
    finally:
        REQUEST.reset(token)


def test_a_guests_history_request_finds_no_stock_the_owner_alone_keeps(series):
    from iirp.market.reads import request_history
    from iirp.messages import NotFoundError

    token = REQUEST.set({"sandbox": SANDBOX, "made": set()})
    try:
        # The reply the guest reads: as for a code nobody keeps, not the owner's detail page.
        with pytest.raises(NotFoundError):
            request_history(OWNED)
    finally:
        REQUEST.reset(token)


def copy_of(s, security_id, splits=None):
    """A 24-hour copy of the series, as an analysis of the owner's builds (``materialize``)."""
    row = PriceCache(security_id=security_id, start_date=LAST - timedelta(days=300), end_date=LAST,
                     complete_through=LAST, provider="local_long_prices", fetched_at=now(),
                     expires_at=now() + timedelta(hours=24), details={})
    s.add(row)
    s.flush()
    s.add(PriceCacheBar(cache_id=row.id, session_date=LAST, open=10, high=10, low=10, close=10,
                        splits=splits, status="VALID"))
    return row


def scoped(s, security_id, symbol, trigger):
    batch = Batch(request_id=f"guest-series-{trigger}-{symbol}",
                  scope_key=f"guest-series-{trigger}-{symbol}", kind="market_history",
                  title="SYNTHETIC", params={"tickers": [symbol]}, trigger=trigger)
    s.add(batch)
    s.flush()
    scope = RequestScope(batch_id=batch.id, symbol=symbol, security_id=security_id,
                         start_date=LAST - timedelta(days=20), end_date=LAST, checkpoint={})
    s.add(scope)
    s.flush()
    return batch, scope


@contextmanager
def planning_for_a_guest():
    token = PLANNING.set(True)
    try:
        yield
    finally:
        PLANNING.reset(token)


def planned(s, scope):
    return sorted((job.kind, job.target.get("audience")) for job in linked_jobs(s, scope.id))


def test_a_guests_batch_is_planned_as_for_a_stock_nobody_keeps(series):
    """Through the planner's own entry: the owner's watched stock, with its series and a local
    copy, is planned for a guest exactly as a stock with neither."""
    with session() as s, s.begin():
        alone = Security(symbol="ALONE", name="SYNTHETIC ALONE", instrument="EQUITY",
                         currency="USD", exchange="NYQ", calendar="XNYS", status="VERIFIED",
                         metadata_json={})
        s.add(alone)
        s.flush()
        copy_of(s, series[OWNED])
        seen = {}
        for code, security_id in ((OWNED, series[OWNED]), ("ALONE", alone.id)):
            batch, scope = scoped(s, security_id, code, "guest")
            planner._plan_scope(s, scope, batch, [5], [5], [100])
            seen[code] = (planned(s, scope), scope.status,
                          scope.checkpoint.get("acquired_sessions"))
        assert seen[OWNED] == seen["ALONE"] == ([("market_history", "guest")], "RUNNING", 0)
        # The owner's own batch reads the copy, as before.
        batch, scope = scoped(s, series[OWNED], OWNED, "manual")
        planner._plan_scope(s, scope, batch, [5], [5], [100])
        assert planned(s, scope) == [] and scope.status == "READY"


def test_guests_fetch_into_their_own_caches(series):
    with session() as s, s.begin():
        owners = copy_of(s, series[OWNED]).id
    job = SimpleNamespace(target={"security_id": series[OWNED], "start_date": str(LAST),
                                  "end_date": str(LAST), "audience": "guest"})
    with session() as s, s.begin():
        assert persist_prices(s, job, {"provider": "yfinance", "records": [bar(str(LAST))]})["cached"]
    with session() as s:
        # The owner's copy stays as it was, and is still the owner's current cache.
        assert current_cache(s, series[OWNED]).id == owners
        guests = s.scalar(select(GuestPriceCache).where(
            GuestPriceCache.security_id == series[OWNED]))
        assert guests is not None and guests.provider == "yfinance"
        with planning_for_a_guest():
            assert current_cache(s, series[OWNED]).id == guests.id
            assert price_bars(s, series[OWNED])[0][0]["close"] is not None


def test_a_guests_update_fetches_its_own_and_leaves_the_owners_copy(series):
    with session() as s, s.begin():
        security = s.get(Security, series[OWNED])
        copy_of(s, security.id)
        batch, scope = scoped(s, security.id, OWNED, "guest")
        with planning_for_a_guest():
            guests = refresh._cache_job(s, scope, batch, security)
        # Its own six months, not widened to the owner's copy.
        assert guests.target["audience"] == "guest"
        assert guests.target["start_date"] > str(LAST - timedelta(days=300))
        # The owner's update never joins a guest's fetch.
        owners = refresh._cache_job(s, scope, batch, security)
        assert owners.id != guests.id and "audience" not in owners.target


def test_a_guest_reads_no_splits_of_the_owners_series_or_caches(series, guest):
    with session() as s, s.begin():
        for code in (OWNED, MEMBER):
            bar_row = s.scalar(select(LongPriceBar).join(
                LongPriceSeries, LongPriceSeries.id == LongPriceBar.cache_id)
                .where(LongPriceSeries.symbol == code))
            bar_row.splits = 2
        copy_of(s, series[OWNED], splits=2)
    with session() as s:
        assert {OWNED, MEMBER} <= set(saved_splits(s, [OWNED, MEMBER]))
    guest()
    with session() as s:
        # Neither the owner's series nor the owner's copy of it: as for a stock nobody keeps.
        assert set(saved_splits(s, [OWNED, MEMBER])) == {MEMBER}


def test_past_members_count_as_the_owners_until_an_idle_round_reaches_them(series, monkeypatch):
    with session() as s, s.begin():
        for row in s.scalars(select(LongPriceSeries).where(LongPriceSeries.symbol.in_([FORMER, KEPT]))):
            row.details = {key: value for key, value in row.details.items()
                           if key != long_prices.REACHED}
    with session() as s:
        # Kept at all, watched or not: an unwatched one has its series before its download.
        assert long_prices.owner_only(s, [OWNED, FORMER, KEPT], listed=True) == {OWNED}
        # Its bars: unwatched, it would wait for an idle round's first downloads.
        assert long_prices.owner_only(s, [OWNED, FORMER, KEPT]) == {OWNED, FORMER, KEPT}
        assert long_prices.owner_only(s, ["A"]) == set()
    # Out of the idle window nothing is reached; in it, the round passes both and counts them
    # against its first downloads, as their unwatched downloads would.
    monkeypatch.setattr(long_prices, "idle", lambda stamp: False)
    with session() as s:
        reached = set()
        long_prices.due(s, STAMP, LAST, first=set(), reached=reached)
        assert reached == set()
    monkeypatch.setattr(long_prices, "idle", lambda stamp: True)
    with session() as s, s.begin():
        reached = set()
        long_prices.due(s, STAMP, LAST, first=set(), reached=reached)
        assert reached == {FORMER, KEPT}
        long_prices.mark_reached(s, reached)
    with session() as s:
        assert long_prices.owner_only(s, [OWNED, FORMER, KEPT]) == {OWNED}
        # Once reached, a later round passes them as it does every saved series.
        again = set()
        long_prices.due(s, STAMP, LAST, first=set(), reached=again)
        assert again == set()


def test_watching_an_already_downloaded_past_member_keeps_it_for_guests(series, guest):
    """Downloaded unwatched, a past member keeps its bars for a guest once the owner watches
    it: being watched changes nothing a guest reads."""
    with session() as s, s.begin():
        past = stored(s, "PASTX", {long_prices.FORMER: True})
        s.add(IndexMembership(index_name="sp500", ticker="PASTX", joined_on=date(2010, 1, 4),
                              removed_on=LAST - timedelta(days=400)))
    guest()
    with session() as s:
        assert long_prices.local_series(s, past) is not None
    with session() as s, s.begin():
        row = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "PASTX"))
        long_prices.mark(row, long_prices.WATCHED)
        s.add(WatchlistItem(ticker="PASTX", added_at=now()))
    with session() as s:
        assert long_prices.local_series(s, past) is not None


def test_a_fetch_state_is_the_readers_own(series):
    """A guest's failed fetch today tells the owner nothing, and the owner's tells a guest
    nothing: each waits for the fetch that fills their own caches."""
    from iirp.analysis.insider_windows import _ticker_state
    from iirp.market.cache import _today

    with session() as s, s.begin():
        alone = Security(symbol="ALONE", name="SYNTHETIC ALONE", instrument="EQUITY",
                         currency="USD", exchange="NYQ", calendar="XNYS", status="VERIFIED",
                         metadata_json={})
        s.add(alone)
        s.flush()
        s.add(Job(kind="market_history", title="SYNTHETIC", status="FAILED", trigger="automatic",
                  idempotency_key="guest-series-failed",
                  target={"security_id": alone.id, "round": _today().isoformat(),
                          "audience": "guest"}))
        alone_id = alone.id
    with session() as s:
        alone = s.get(Security, alone_id)
        assert _ticker_state(s, alone, set())["status"] == "not_fetched"
        with planning_for_a_guest():
            assert _ticker_state(s, alone, set())["status"] == "unavailable"


def test_a_guests_estimates_read_the_series_a_guest_reads(series):
    from iirp.insider.prices import daily_bars

    keys = [(code, LAST) for code in (OWNED, MEMBER)]
    with session() as s:
        # The owner's estimates read 24-hour caches only, as before.
        assert daily_bars(s, keys) == {}
        with planning_for_a_guest():
            assert set(daily_bars(s, keys)) == {(MEMBER, LAST)}
