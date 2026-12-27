"""Long-term facts, retained ranges and source-free analysis inputs on isolated PG."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from dateutil.relativedelta import relativedelta
from iirp.analysis import calendar
from iirp.db import session
from iirp.jobs.batches import _create, defaults
from iirp.jobs.queue import claim
from iirp.market import constituents, long_prices, membership
from iirp.market.cache import ensure_prices, expire_price_cache, price_bars
from iirp.market.classification import classify
from iirp.models import (
    Batch,
    CollectionStrategy,
    IndexConstituent,
    IndexConstituentState,
    Job,
    LongPriceBar,
    LongPriceSeries,
    PriceCache,
    RequestScope,
    Security,
    SourceObservation,
    WatchlistItem,
)
from sqlalchemy import delete, func, select

from tests.market.test_market_lifecycle import (  # noqa: F401
    bar,
    clean_market,
    market_database,
)
from tests.market.test_market_lifecycle import (
    security_id as security_id,
)

LAST = date(2026, 10, 9)
STAMP = datetime(2026, 10, 10, 22, tzinfo=timezone.utc)
FIRST = date(2026, 8, 3)
# On LAST, after the close: before its daily bar is final, and once it is (close_settle_minutes).
SETTLING = datetime(2026, 10, 9, 16, 2, tzinfo=calendar.ET).astimezone(timezone.utc)
SETTLED = long_prices.settle_time(LAST) + timedelta(minutes=1)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(long_prices, "now", lambda: STAMP)
    monkeypatch.setattr(long_prices, "last_completed_session", lambda **_: LAST)
    # Calls without a timestamp read the wall clock; pin them to STAMP so the
    # synthetic series ending on LAST stays the latest completed session.
    completed = calendar.last_completed_session
    monkeypatch.setattr(calendar, "last_completed_session",
                        lambda as_of=None, calendar="XNYS": completed(as_of or STAMP, calendar))


def series(s, security_id):
    row = LongPriceSeries(symbol="SYNTH", security_id=security_id, retain_from=FIRST)
    s.add(row)
    s.flush()
    return row


def target(row, *, full=True, first=FIRST):
    return SimpleNamespace(target={"series_id": row.id, "security_id": row.security_id,
        "generation": row.generation, "start_date": str(first), "end_date": str(LAST), "full": full})


def response(first=FIRST, *, close="100", **fields):
    return {"provider": "synthetic", "records": [bar(str(day), close=close, **fields)
        for day in long_prices.sessions(first, LAST)]}


def test_daily_dividends_ignore_adjusted_close_but_split_correction_replaces_entire_range(security_id):
    with session() as s, s.begin():
        row = series(s, security_id)
        assert long_prices.persist(s, target(row), response())["records"] > 40
        before = row.generation
        assert long_prices.persist(s, target(row, full=False, first=date(2026, 10, 1)),
            response(date(2026, 10, 1), adj_close="80"))["records"] == 7
        assert row.generation == before
        result = long_prices.persist(s, target(row, full=False, first=date(2026, 10, 1)),
            response(date(2026, 10, 1), close="50", splits="2"))
        assert result["correction"] and row.needs_full and row.generation == before + 1
        # Do not publish a mixed adjustment basis during the correction.
        assert set(s.scalars(select(LongPriceBar.close))) == {Decimal("100")}
        batch, _ = _create(s, {"kind": "market_history", "request_id": "correction", "tickers": ["SYNTH"],
            "long_prices": True, "start_date": str(FIRST), "end_date": str(LAST)}, trigger="automatic", policy_key="market")
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        long_prices.plan_scope(s, scope, batch, [1])
        job = s.get(Job, scope.checkpoint["job_id"])
        assert job.target["full"] and job.target["start_date"] == str(FIRST)
        assert long_prices.persist(s, job, response(close="50"))["records"] > 40
        assert not row.needs_full and set(s.scalars(select(LongPriceBar.close))) == {Decimal("50")}


def test_only_completed_sessions_and_tolerance(security_id):
    with session() as s, s.begin():
        row = series(s, security_id)
        data = response()
        data["records"] += [bar("2026-10-10"), bar("2026-10-12")]
        long_prices.persist(s, target(row), data)
        assert s.scalar(select(func.max(LongPriceBar.session_date))) == LAST
        old = s.scalar(select(LongPriceBar).limit(1))
        assert not long_prices.differs(old, dict.fromkeys(("open", "high", "low", "close"), Decimal("100.0005")))
        assert long_prices.differs(old, dict.fromkeys(("open", "high", "low", "close"), Decimal("100.01")))


@pytest.mark.parametrize("action,months", [("all", 0), ("year", 12), ("half_year", 6), ("quarter", 3)])
def test_deletion_advances_frontier_and_stale_download_cannot_restore_it(security_id, action, months):
    with session() as s, s.begin():
        row = series(s, security_id)
        first = date(2024, 1, 2)
        row.retain_from = first
        old_job = target(row, first=first)
        long_prices.persist(s, old_job, response(first))
        long_prices.manage(s, action)
        cutoff = STAMP.date() - relativedelta(months=months)
        assert row.retain_from == cutoff
        assert long_prices.persist(s, old_job, response())["superseded"]
        assert not s.scalar(select(LongPriceBar.session_date).where(LongPriceBar.session_date < cutoff).limit(1))
        assert not row.needs_full
        remaining = s.scalar(select(func.count()).select_from(LongPriceBar))
        assert remaining == len(long_prices.sessions(cutoff, LAST))
        if action == "all":
            assert s.scalar(select(func.count()).select_from(LongPriceBar)) == 0
        long_prices.manage(s, "refill")
        assert row.retain_from == long_prices.history_start() and row.needs_full


def listed(s, at, **lists):
    """Save index lists as the weekly update does, recording membership intervals."""
    for name, tickers in lists.items():
        constituents.persist_success(s, name, [
            {"index_name": name, "ticker": ticker, "cik": None, "name": ticker, "industry": None,
             "sub_industry": None, "classification": None} for ticker in tickers], at=at)


def test_new_members_fill_and_removed_members_keep_updating(security_id, monkeypatch):
    no_etfs(monkeypatch)
    removed = STAMP + timedelta(days=7)
    with session() as s, s.begin():
        defaults(s)
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        listed(s, STAMP, sp500=["SYNTH", "BRK.B"], nasdaq100=["OTHER"])
        long_prices.schedule(s)
        assert row.active and long_prices.FORMER not in row.details
        listed(s, removed, sp500=["BRK.B"], nasdaq100=["NEW"])
        long_prices.reconcile(s)
        # Kept, still updated and read; shown as having left the index on the list's day.
        assert row.active and row.removed_on is None and row.details[long_prices.FORMER]
        assert classify(s, "SYNTH")["removed_on"] == removed.date()
        assert {"symbol": "SYNTH", "removed_on": removed.date()} in long_prices.status(s)["removed"]
        assert long_prices.local_series(s, security_id) == row
        assert long_prices.series_target(row, False, "round")[long_prices.FORMER]
        row.complete_through = long_prices.sessions(LAST - timedelta(days=7), LAST)[-2]
        assert "SYNTH" in long_prices.due(s, STAMP, LAST, daily=False)
        assert s.scalar(select(func.count()).select_from(LongPriceBar)) > 0
        added = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "NEW"))
        assert added.active and added.needs_full
        assert {item["symbol"] for item in long_prices.status(s)["removed"]} == {"SYNTH", "OTHER"}
        # Watching or unwatching a former member does not change why it is kept.
        s.add(WatchlistItem(ticker="SYNTH"))
        s.flush()
        long_prices.reconcile(s)
        s.execute(delete(WatchlistItem))
        s.flush()
        long_prices.reconcile(s)
        assert row.active and row.details[long_prices.FORMER]
        assert long_prices.WATCHED not in row.details
        # Listed again: a member, not a former one.
        listed(s, removed + timedelta(days=7), sp500=["SYNTH", "BRK.B"])
        long_prices.reconcile(s)
        assert row.active and long_prices.FORMER not in row.details
        assert classify(s, "SYNTH")["removed_on"] is None
        s.get(CollectionStrategy, "market").enabled = False
        before = s.scalar(select(func.count()).select_from(Batch))
        long_prices.schedule(s)
        assert s.scalar(select(func.count()).select_from(Batch)) == before


def test_membership_intervals_answer_a_day(monkeypatch):
    first, second, third = (STAMP + timedelta(days=7 * week) for week in range(3))
    with session() as s, s.begin():
        assert membership.members(s, "sp500", first.date()) is None
        listed(s, first, sp500=["AAA", "BRK.B"])
        listed(s, second, sp500=["BRK.B", "CCC"])
        listed(s, third, sp500=["AAA", "BRK.B", "CCC"])
        assert membership.known_from(s, "sp500") == first.date()
        assert membership.members(s, "sp500", first.date() - timedelta(days=1)) is None
        assert membership.members(s, "sp500", first.date()) == {"AAA", "BRK-B"}
        assert membership.members(s, "sp500", second.date()) == {"BRK-B", "CCC"}
        assert membership.members(s, "sp500", third.date()) == {"AAA", "BRK-B", "CCC"}
        spans = [(row["joined_on"], row["removed_on"])
                 for row in membership.intervals(s, ticker="aaa")]
        assert spans == [(first.date(), second.date()), (third.date(), None)]
        # Dropped and listed again on one day: one interval.
        listed(s, third, sp500=["AAA", "BRK.B"])
        listed(s, third, sp500=["AAA", "BRK.B", "CCC"])
        assert [row["removed_on"] for row in membership.intervals(s, ticker="CCC")] == [None]
        assert membership.left(s) == {}


def no_etfs(monkeypatch):
    import iirp.analysis.sectors as sectors
    monkeypatch.setattr(sectors, "sector_etfs", lambda: [])
    monkeypatch.setattr(sectors, "group_etfs", lambda: [])


def long_batch(s):
    return s.scalar(select(Batch).where(Batch.params["long_prices"].astext == "true"))


def test_a_watched_stock_is_kept_long_term_from_the_next_round(security_id, monkeypatch):
    no_etfs(monkeypatch)
    with session() as s, s.begin():
        defaults(s)
        s.get(CollectionStrategy, "market").enabled = False
        s.add(WatchlistItem(ticker="BRK-B"))
        s.flush()
        long_prices.schedule(s)
        # With market collection off nothing is opened or fetched.
        assert s.scalar(select(func.count()).select_from(LongPriceSeries)) == 0
        assert long_batch(s) is None
        s.get(CollectionStrategy, "market").enabled = True
        long_prices.schedule(s)
        row = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "BRK-B"))
        assert row.active and row.needs_full and row.details == {long_prices.WATCHED: True}
        batch = long_batch(s)
        assert batch.trigger == "automatic" and "BRK-B" in batch.params["tickers"]
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id,
                                                    RequestScope.security_id == row.security_id))
        long_prices.plan_scope(s, scope, batch, [1])
        assert s.get(Job, scope.checkpoint["job_id"]).priority == 60


def test_a_watched_code_the_source_does_not_verify_gets_no_series(security_id, monkeypatch):
    no_etfs(monkeypatch)
    with session() as s, s.begin():
        defaults(s)
        s.get(Security, security_id).status = "NEEDS_REVIEW"
        s.add(WatchlistItem(ticker="SYNTH"))
        s.flush()
        long_prices.schedule(s)
        assert s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "SYNTH")) is None
        # The benchmarks are opened as always; no scope is opened for the code.
        assert not s.scalar(select(RequestScope).where(RequestScope.security_id == security_id))
        # A stopped watched series is not resumed for it either.
        row = series(s, security_id)
        row.active, row.details = False, {long_prices.WATCHED: True}
        long_prices.reconcile(s)
        assert not row.active


def test_an_unverified_held_series_waits_between_rounds(security_id, monkeypatch):
    no_etfs(monkeypatch)
    with session() as s, s.begin():
        defaults(s)
        s.get(Security, security_id).status = "NEEDS_REVIEW"
        row = series(s, security_id)
        long_prices.schedule(s)
        batch = long_batch(s)
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id,
                                                    RequestScope.security_id == security_id))
        long_prices.plan_scope(s, scope, batch, [1])
        assert scope.status == "PARTIAL" and "job_id" not in scope.checkpoint
        assert row.attempted_at == STAMP
        assert "SYNTH" not in long_prices.due(s, STAMP, LAST)
        later = STAMP + timedelta(seconds=long_prices.config()["retry_seconds"])
        assert "SYNTH" in long_prices.due(s, later, LAST)


def test_an_unwatched_stock_stops_and_reads_the_24_hour_cache(security_id, monkeypatch):
    no_etfs(monkeypatch)
    with session() as s, s.begin():
        defaults(s)
        s.add(WatchlistItem(ticker="SYNTH"))
        row = series(s, security_id)
        # Held for an index list that has not been loaded: kept whatever the watchlist says.
        held = Security(symbol="HELD")
        s.add(held)
        s.flush()
        kept = LongPriceSeries(symbol="HELD", security_id=held.id, retain_from=FIRST)
        s.add(kept)
        s.flush()
        long_prices.reconcile(s)
        long_prices.persist(s, target(row), response())
        assert row.details[long_prices.WATCHED] and row.details["records"] > 0
        batch, _ = _create(s, {"kind": "market_history", "request_id": "read", "tickers": ["SYNTH"],
            "start_date": str(FIRST), "end_date": str(LAST)})
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        security = s.get(Security, security_id)
        assert ensure_prices(s, scope, security, FIRST, LAST)["job"] is None
        s.execute(delete(PriceCache))
        s.execute(delete(WatchlistItem))
        s.flush()
        long_prices.reconcile(s)
        assert not row.active and row.removed_on == STAMP.date()
        # Never an index member: not shown as one that left an index.
        assert row.details[long_prices.WATCHED]
        assert classify(s, "SYNTH")["removed_on"] is None
        assert "SYNTH" not in {item["symbol"] for item in long_prices.status(s)["removed"]}
        assert kept.active and kept.removed_on is None
        assert s.scalar(select(func.count()).select_from(LongPriceBar)
                        .where(LongPriceBar.cache_id == row.id)) > 0
        assert long_prices.local_series(s, security_id) is None
        assert ensure_prices(s, scope, security, FIRST, LAST)["job"].kind == "market_history"
        # Watched again: resumed with its bars, not fetched whole again.
        s.add(WatchlistItem(ticker="SYNTH"))
        s.flush()
        long_prices.reconcile(s)
        assert row.active and row.removed_on is None and not row.needs_full
        assert row.details[long_prices.WATCHED]
        resumed = long_prices.series_target(row, row.needs_full, "round")
        through = row.complete_through
        overlap = long_prices.sessions(through - timedelta(days=40), through)
        assert resumed["full"] is False
        assert resumed["start_date"] == str(overlap[-long_prices.config()["recent_sessions"]])


def test_codes_a_feature_retains_are_kept_like_watched_ones(security_id, monkeypatch):
    import iirp.extensions as extensions

    no_etfs(monkeypatch)
    installed = extensions.provided
    retained = set()

    def provided(name):
        return (lambda s: retained,) if name == "RETAINED_TICKERS" else installed(name)

    monkeypatch.setattr(extensions, "provided", provided)
    with session() as s, s.begin():
        defaults(s)
        s.add(WatchlistItem(ticker="SYNTH"))
        s.flush()
        long_prices.reconcile(s)
        row = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "SYNTH"))
        # Retained (named in any letter case): still wanted after leaving the watchlist.
        retained.add("synth")
        s.execute(delete(WatchlistItem))
        s.flush()
        long_prices.reconcile(s)
        assert row.active and row.details == {long_prices.WATCHED: True}
        # Retained by nothing (as without any such feature): it stops as before.
        retained.clear()
        long_prices.reconcile(s)
        assert not row.active


def test_an_unwatched_index_member_keeps_its_series(security_id, monkeypatch):
    no_etfs(monkeypatch)
    with session() as s, s.begin():
        defaults(s)
        row = series(s, security_id)
        for name in ("sp500", "nasdaq100"):
            s.add(IndexConstituentState(index_name=name, updated_at=STAMP))
        s.add(IndexConstituent(index_name="sp500", ticker="SYNTH", name="Synthetic",
                               updated_at=STAMP))
        s.add(WatchlistItem(ticker="SYNTH"))
        s.flush()
        long_prices.reconcile(s)
        assert row.active and long_prices.WATCHED not in row.details
        s.execute(delete(WatchlistItem))
        s.flush()
        long_prices.reconcile(s)
        assert row.active and row.removed_on is None
        # Leaving the index while still watched keeps it, now for the watchlist.
        s.add(WatchlistItem(ticker="SYNTH"))
        s.execute(delete(IndexConstituent))
        s.add(IndexConstituent(index_name="sp500", ticker="OTHER", name="Other",
                               updated_at=STAMP))
        s.flush()
        long_prices.reconcile(s)
        assert row.active and row.details[long_prices.WATCHED]


def test_a_former_member_watched_and_unwatched_keeps_its_series(security_id, monkeypatch):
    no_etfs(monkeypatch)
    with session() as s, s.begin():
        defaults(s)
        row = series(s, security_id)
        listed(s, STAMP, sp500=["SYNTH"], nasdaq100=["OTHER"])
        s.add(WatchlistItem(ticker="SYNTH"))
        s.flush()
        long_prices.reconcile(s)
        listed(s, STAMP + timedelta(days=7), sp500=["OTHER"])
        long_prices.reconcile(s)
        # Kept for the watchlist first; off it, kept as a former member.
        assert row.active and row.details == {long_prices.WATCHED: True}
        s.execute(delete(WatchlistItem))
        s.flush()
        long_prices.reconcile(s)
        assert row.active and row.removed_on is None
        assert row.details == {long_prices.FORMER: True}


def test_a_watched_stock_that_stopped_trading_is_tried_once_a_day(security_id, monkeypatch):
    no_etfs(monkeypatch)
    after = long_prices.sessions(LAST + timedelta(days=1), LAST + timedelta(days=20))
    with session() as s, s.begin():
        defaults(s)
        s.add(WatchlistItem(ticker="SYNTH"))
        s.flush()
        long_prices.reconcile(s)
        row = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "SYNTH"))
        long_prices.persist(s, target(row), response())
        assert row.complete_through == LAST
        empty = long_prices.persist(s, target(row, full=False), {"provider": "yfinance"})
        assert not empty["cached"] and row.complete_through == LAST
        retry = timedelta(seconds=long_prices.config()["retry_seconds"])
        # Four sessions without a bar: still retried after the normal delay.
        last = after[3]
        stamp = datetime.combine(last, datetime.min.time(), timezone.utc) + timedelta(hours=23)
        row.attempted_at = stamp - retry
        assert not long_prices.quiet(row, last) and "SYNTH" in long_prices.due(s, stamp, last)
        # Five: tried once a day.
        last = after[4]
        stamp = datetime.combine(last, datetime.min.time(), timezone.utc) + timedelta(hours=23)
        row.attempted_at = stamp - retry
        assert long_prices.quiet(row, last) and "SYNTH" not in long_prices.due(s, stamp, last)
        assert "SYNTH" in long_prices.due(s, stamp + timedelta(days=1) - retry, last)
        monkeypatch.setattr(long_prices, "last_completed_session", lambda **_: last)
        assert long_prices.status(s)["quiet"] == ["SYNTH"]
        # A former member is paced the same way and keeps its bars.
        long_prices.mark(row, long_prices.FORMER)
        assert long_prices.quiet(row, last) and "SYNTH" not in long_prices.due(s, stamp, last)
        assert long_prices.series_target(row, False, "round")[long_prices.FORMER]
        # Its whole range reaching ``last`` with the sessions after LAST missing: still
        # counted from its last bar. A watched stock counts from ``complete_through``.
        row.complete_through = last
        row.details = {**row.details, "missing_dates": [str(day) for day in after[:5]]}
        assert long_prices.last_saved(row) == LAST
        assert long_prices.quiet(row, last) and "SYNTH" not in long_prices.due(s, stamp, last)
        long_prices.mark(row, long_prices.WATCHED)
        assert not long_prices.quiet(row, last)
        row.complete_through = LAST
        # A current member (no mark) is not quiet: it is late until it leaves its list.
        long_prices.mark(row, None)
        assert not long_prices.quiet(row, last) and "SYNTH" in long_prices.due(s, stamp, last)


def ask_empty(s, monkeypatch, row, last, stamp=None):
    """An answer without a bar for the recent sessions up to ``last``, given at ``stamp``
    (the evening of ``last`` by default)."""
    stamp = stamp or datetime.combine(last, time(22), calendar.ET)
    monkeypatch.setattr(long_prices, "now", lambda: stamp)
    monkeypatch.setattr(long_prices, "last_completed_session", lambda **_: last)
    long_prices.persist(s, span(row, last - timedelta(days=14), last, full=False),
                        {"provider": "yfinance"})


def due_after(s, row, days, last):
    """Whether the series is due on the evening of ``last``, ``days`` after its last attempt."""
    stamp = datetime.combine(last, datetime.min.time(), timezone.utc) + timedelta(hours=23)
    row.attempted_at = stamp - timedelta(days=days)
    return row.symbol in long_prices.due(s, stamp, last)


def test_a_stopped_series_answering_empty_is_tried_weekly_until_it_has_bars(
        security_id, monkeypatch):
    after = long_prices.sessions(LAST + timedelta(days=1), LAST + timedelta(days=60))
    answers = long_prices.config()["silent_answers"]
    with session() as s, s.begin():
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        long_prices.mark(row, long_prices.FORMER)
        for day in after[:answers - 1]:
            ask_empty(s, monkeypatch, row, day)
        assert row.details[long_prices.EMPTY_ANSWERS] == answers - 1
        silent = after[long_prices.config()["silent_bar_sessions"] - 1]
        # One session short: still tried once a day.
        assert not long_prices.weekly(row, silent) and due_after(s, row, 1, silent)
        ask_empty(s, monkeypatch, row, after[answers - 1])
        assert long_prices.weekly(row, silent)
        assert not due_after(s, row, 1, silent) and not due_after(s, row, 6, silent)
        assert due_after(s, row, 7, silent)
        # Listed with its last bar as having no recent prices at the source.
        monkeypatch.setattr(long_prices, "last_completed_session", lambda **_: silent)
        assert long_prices.status(s)["silent"] == [{"symbol": "SYNTH", "last_bar": LAST}]
        # Its last bar one session too recent: daily.
        recent = after[long_prices.config()["silent_bar_sessions"] - 2]
        assert not long_prices.weekly(row, recent) and due_after(s, row, 1, recent)
        # A current member answering empty is late, not stopped: tried after the retry delay.
        long_prices.mark(row, None)
        row.details = {**row.details, long_prices.EMPTY_ANSWERS: answers}
        retry = long_prices.config()["retry_seconds"] / 86400
        assert not long_prices.weekly(row, silent) and due_after(s, row, retry, silent)
        # A bar again brings back the daily tries.
        long_prices.mark(row, long_prices.FORMER)
        row.details = {**row.details, long_prices.EMPTY_ANSWERS: answers}
        long_prices.persist(s, target(row, full=False, first=date(2026, 10, 1)),
                            response(date(2026, 10, 1)))
        assert long_prices.EMPTY_ANSWERS not in row.details
        assert long_prices.EMPTY_THROUGH not in row.details
        assert not long_prices.weekly(row, silent) and due_after(s, row, 1, silent)


def test_empty_answers_count_once_per_session(security_id, monkeypatch):
    wednesday, friday = date(2026, 11, 25), date(2026, 11, 27)
    with session() as s, s.begin():
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        # The evening's retries and Thanksgiving all ask for Wednesday's session.
        for stamp in (datetime(2026, 11, 25, 18), datetime(2026, 11, 25, 23, 30),
                      datetime(2026, 11, 26, 12)):
            ask_empty(s, monkeypatch, row, wednesday, stamp.replace(tzinfo=calendar.ET))
        assert row.details[long_prices.EMPTY_ANSWERS] == 1
        # Friday (a half day) counts; the weekend asks for it again and does not.
        ask_empty(s, monkeypatch, row, friday)
        ask_empty(s, monkeypatch, row, friday, datetime(2026, 11, 28, 12, tzinfo=calendar.ET))
        assert row.details[long_prices.EMPTY_ANSWERS] == 2
        assert row.details[long_prices.EMPTY_THROUGH] == str(friday)
        # A count kept one per attempt, without its session, starts again.
        row.details = {**{key: value for key, value in row.details.items()
                          if key != long_prices.EMPTY_THROUGH}, long_prices.EMPTY_ANSWERS: 9}
        ask_empty(s, monkeypatch, row, friday)
        assert row.details[long_prices.EMPTY_ANSWERS] == 1


def test_a_series_never_answered_with_bars_is_tried_weekly_and_shown(security_id, monkeypatch):
    days = long_prices.sessions(LAST + timedelta(days=1), LAST + timedelta(days=30))
    answers = long_prices.config()["silent_answers"]
    with session() as s, s.begin():
        s.add(CollectionStrategy(key="market", enabled=True))
        row = series(s, security_id)
        for day in days[:answers - 1]:
            ask_empty(s, monkeypatch, row, day)
        last = days[answers - 1]
        # Four sessions without a bar: still retried after the normal delay.
        retry = long_prices.config()["retry_seconds"] / 86400
        assert not long_prices.weekly(row, last) and due_after(s, row, retry, last)
        assert long_prices.status(s)["silent"] == []
        assert long_prices.status(s)["status"] == "backfilling"
        ask_empty(s, monkeypatch, row, last)
        assert long_prices.weekly(row, last)
        assert not due_after(s, row, 1, last) and not due_after(s, row, 6, last)
        assert due_after(s, row, 7, last)
        status = long_prices.status(s)
        assert status["silent"] == [{"symbol": "SYNTH", "last_bar": None}]
        # Listed as having no prices at the source, not as still filling.
        assert status["status"] == "ready"
        # Its first bars bring back the daily schedule.
        long_prices.persist(s, span(row, FIRST, last, full=True), response(FIRST))
        assert not long_prices.weekly(row, last) and long_prices.status(s)["silent"] == []


@pytest.mark.parametrize("error", ["prices", "timezone"])
def test_a_watched_stock_without_prices_is_an_answer_not_a_failure(monkeypatch, error):
    import yfinance as yf
    from iirp.market.yahoo import fetch_market
    from yfinance.exceptions import YFPricesMissingError, YFTzMissingError

    class Ticker:
        def history(self, **parameters):
            raise (YFPricesMissingError("GONE", "") if error == "prices"
                   else YFTzMissingError("GONE"))

    monkeypatch.setattr(yf, "Ticker", lambda symbol, **kwargs: Ticker())
    monkeypatch.setattr(yf, "set_tz_cache_location", lambda path: None)
    wanted = {"symbol": "GONE", "start_date": "2026-10-01", "end_date": "2026-10-09"}
    for mark in (long_prices.WATCHED, long_prices.FORMER):
        result = fetch_market("market_history", {**wanted, mark: True})
        assert result["records"] == [] and result["metadata"] == {}
    with pytest.raises((YFPricesMissingError, YFTzMissingError)):
        fetch_market("market_history", wanted)


def test_covered_analysis_requests_use_local_prices_with_zero_source_requests(security_id, monkeypatch):
    import iirp.market.yahoo as yahoo
    calls = []
    monkeypatch.setattr(yahoo, "fetch_market", lambda *args: calls.append(args))
    with session() as s, s.begin():
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        batch, _ = _create(s, {"kind": "market_history", "request_id": "local", "tickers": ["SYNTH"],
            "start_date": str(FIRST), "end_date": str(LAST)})
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        security = s.get(Security, security_id)
        for start, end in [(FIRST, LAST), (date(2026, 9, 1), LAST), (date(2026, 10, 1), LAST)]:
            ensured = ensure_prices(s, scope, security, start, end)
            assert ensured["job"] is None
            assert price_bars(s, security_id, ensured["cache"].id)[0]
        assert calls == []
        assert s.scalar(select(func.count()).select_from(SourceObservation)) == 0
        assert s.scalar(select(func.count()).select_from(Job).where(Job.kind.in_(("market_history", "market_long_history")))) == 0
        cache = s.scalar(select(PriceCache))
        cache.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    expire_price_cache()
    with session() as s, s.begin():
        assert s.scalar(select(func.count()).select_from(LongPriceBar)) > 0
        security = s.get(Security, security_id)
        scope = s.get(RequestScope, scope.id)
        assert ensure_prices(s, scope, security, FIRST, LAST)["job"] is None
        assert calls == []


def test_immediate_history_claim_precedes_backfill(security_id):
    with session() as s, s.begin():
        row = series(s, security_id)
        batch, _ = _create(s, {"kind": "market_history", "request_id": "background", "tickers": ["SYNTH"],
            "long_prices": True, "start_date": str(FIRST), "end_date": str(LAST)}, trigger="automatic", policy_key="market")
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        long_prices.plan_scope(s, scope, batch, [1])
        assert s.get(Job, scope.checkpoint["job_id"]).priority == 60
        manual, _ = _create(s, {"kind": "market_history", "request_id": "immediate", "tickers": ["SYNTH"],
            "start_date": str(FIRST), "end_date": str(LAST)})
        front = s.scalar(select(RequestScope).where(RequestScope.batch_id == manual.id))
        ensured = ensure_prices(s, front, s.get(Security, row.security_id), FIRST, LAST)
        foreground_id = ensured["job"].id
    assert claim({"market_history", "market_long_history"}).id == foreground_id


def test_new_members_respect_global_deletion(security_id, monkeypatch):
    import iirp.analysis.sectors as sectors
    monkeypatch.setattr(sectors, "sector_etfs", lambda: [])
    monkeypatch.setattr(sectors, "group_etfs", lambda: [])
    with session() as s, s.begin():
        defaults(s)
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        long_prices.manage(s, "quarter")
        s.add(IndexConstituent(index_name="sp500", ticker="NEW", name="New", updated_at=STAMP))
        s.flush()
        long_prices.reconcile(s)
        new = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == "NEW"))
        assert new.retain_from == STAMP.date() - relativedelta(months=3)
        long_prices.manage(s, "refill")
        assert new.retain_from == long_prices.history_start()


def test_daily_update_waits_for_1730_eastern(security_id, monkeypatch):
    monkeypatch.setattr(long_prices, "reconcile", lambda s: None)
    stamp = datetime(2026, 10, 9, 21, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(long_prices, "now", lambda: stamp)
    with session() as s, s.begin():
        defaults(s)
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        row.complete_through = date(2026, 10, 8)
        assert not row.needs_full
        long_prices.schedule(s)
        assert s.scalar(select(func.count()).select_from(Batch)) == 0
        stamp += timedelta(minutes=30)
        long_prices.schedule(s)
        assert s.scalar(select(func.count()).select_from(Batch)) == 1
        batch = s.scalar(select(Batch))
        assert batch.params["tickers"] == ["SYNTH"]


def test_the_daily_update_asks_for_the_shown_codes_before_the_past_members(security_id, monkeypatch):
    # What runs after the close waits for the index members, the watched stocks and the funds;
    # past members serve studies.
    from iirp.jobs.planner import plan_tick

    monkeypatch.setattr(long_prices, "reconcile", lambda s: None)
    monkeypatch.setattr(long_prices, "now", lambda: datetime(2026, 10, 9, 21, 45, tzinfo=timezone.utc))
    old = [f"A{index}" for index in range(8)]
    codes = [*old, "MMM", "SPY", "ZZZ.B"]
    with session() as s, s.begin():
        defaults(s)
        s.add(IndexConstituent(index_name="sp500", ticker="ZZZ.B", name="Synthetic", updated_at=STAMP))
        s.add(WatchlistItem(ticker="MMM"))
        for code in codes:
            security = Security(symbol=code.replace(".", "-"), instrument="EQUITY", calendar="XNYS",
                                status="VERIFIED")
            s.add(security)
            s.flush()
            row = series(s, security.id)
            row.symbol = security.symbol
            s.flush()
        long_prices.schedule(s)
        batch = s.scalar(select(Batch))
        assert batch.params["tickers"] == sorted([*old, "MMM", "SPY", "ZZZ-B"])
        planned = s.scalars(select(RequestScope.symbol).order_by(RequestScope.id)).all()
        assert planned[:3] == ["MMM", "SPY", "ZZZ-B"] and planned[3:] == old
    plan_tick()
    with session() as s:
        queued = [job.target["symbol"] for job in s.scalars(select(Job).where(
            Job.kind == "market_long_history").order_by(Job.created_at))]
        assert set(queued[:3]) == {"MMM", "SPY", "ZZZ-B"} and len(queued) == 11


@pytest.mark.parametrize("kind", ["monthly", "interval"])
def test_real_analysis_and_expired_result_recompute_without_yahoo_requests(security_id, monkeypatch, kind):
    import iirp.market.yahoo as yahoo
    from iirp.analysis import requests
    from iirp.jobs import planner
    from iirp.models import AnalysisResult

    from tests.analysis.test_performance_pipeline import finish_compute, params
    from tests.clock import set_clock
    calls = []
    monkeypatch.setattr(yahoo, "fetch_market", lambda *args: calls.append(args))
    # A monthly study runs through the latest close, so the request's clock
    # must agree with the series' last session.
    set_clock(monkeypatch, lambda: STAMP)
    with session() as s, s.begin():
        row = series(s, security_id)
        first = date(2024, 1, 2)
        row.retain_from = first
        long_prices.persist(s, target(row, first=first), response(first))
    created = requests.create_analysis(params(kind=kind, tickers=["SYNTH"], current_year=2026,
        start_mmdd="01-01", end_mmdd="03-31"))
    planner.plan_tick()
    finish_compute()
    assert requests.get_analysis(created["id"])["results"]
    with session() as s, s.begin():
        for result in s.scalars(select(AnalysisResult)):
            assert result.expires_at <= datetime.now(timezone.utc) + timedelta(hours=24)
            result.expires_at = STAMP - timedelta(seconds=1)
        for cache in s.scalars(select(PriceCache)):
            cache.expires_at = STAMP - timedelta(seconds=1)
    expire_price_cache()
    child = requests.refresh_analysis(created["id"])
    planner.plan_tick()
    finish_compute()
    assert requests.get_analysis(child["id"])["results"]
    with session() as s:
        assert s.scalar(select(func.count()).select_from(Job).where(Job.kind.in_(("market_history", "market_long_history")))) == 0
        observations = s.scalars(select(SourceObservation)).all()
        assert observations and all(item.provider == "local" for item in observations)
        assert sum(item.params.get("observation", {}).get("http_requests", 0) or 0 for item in observations) == 0
    assert calls == []


def test_automatic_market_switch_pauses_and_resumes_backfill(security_id):
    from iirp.jobs.preferences import update_strategy
    with session() as s, s.begin():
        batch, _ = _create(s, {"kind": "market_history", "request_id": "backfill", "tickers": ["SYNTH"],
            "long_prices": True, "start_date": str(FIRST), "end_date": str(LAST)}, trigger="automatic", policy_key="market")
        identifier = batch.id
    update_strategy("market", False)
    with session() as s:
        assert s.get(Batch, identifier).status == "PAUSED"
    update_strategy("market", True)
    with session() as s:
        assert s.get(Batch, identifier).status == "QUEUED"


@pytest.mark.parametrize("kind", ["earnings", "custom"])
def test_event_studies_use_retained_history_without_source_requests(security_id, monkeypatch, kind):
    import json

    import iirp.market.yahoo as yahoo
    from iirp.events import service
    from iirp.jobs import planner
    calls = []
    monkeypatch.setattr(yahoo, "fetch_market", lambda *args: calls.append(args))
    with session() as s, s.begin():
        row = series(s, security_id)
        first = date(2024, 1, 2)
        row.retain_from = first
        long_prices.persist(s, target(row, first=first), response(first))
    event = {"ticker": "SYNTH", "date": "2026-09-15", "session": "during", "name": "Synthetic event"}
    if kind == "earnings":
        event.update(fiscal_year=2026, fiscal_quarter=3)
    created = service.create_set({"kind": kind, "text": json.dumps({"events": [event]}), "title": None,
        "request_id": "retained-event", "analyze": True, "n": 3, "benchmark": None})
    planner.plan_tick()
    result = service.get_analysis(created["analysis"]["analysis_id"])
    assert result["status"] == "SUCCEEDED" and result["tickers"][0]["result"]["event_count"] == 1
    with session() as s:
        assert s.scalar(select(func.count()).select_from(SourceObservation)) == 0
        assert s.scalar(select(func.count()).select_from(Job)) == 0
    assert calls == []


def test_insider_windows_and_sector_reads_use_retained_bars(security_id):
    from iirp.analysis.insider_windows import request_trade_prices, trade_windows
    from iirp.analysis.sectors import _etf_views
    with session() as s, s.begin():
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        items = [{"id": "transaction", "ticker": "SYNTH", "date": "2026-09-15", "issuer_id": None}]
        windows = trade_windows(s, items, 3)
        assert windows["tickers"]["SYNTH"]["status"] == "ready"
        assert request_trade_prices(s, items, 3)["batch_ids"] == []
        assert windows["tickers"]["SYNTH"]["expires_at"] is None
        security = s.get(Security, security_id)
        security.symbol = row.symbol = "XLK"
        s.flush()
        views = _etf_views(s, ["XLK"], STAMP)
        assert views["XLK"]["periods"]["1m"]["value"] is not None
        assert views["XLK"]["price_expires_at"] is None
        assert s.scalar(select(func.count()).select_from(SourceObservation)) == 0
        assert s.scalar(select(func.count()).select_from(Job)) == 0


def test_inventory_routes_and_management_require_explicit_confirmation(security_id):
    from fastapi.testclient import TestClient
    from iirp.api.app import app
    from iirp.jobs.handlers import execute_business
    with session() as s, s.begin():
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
    client = TestClient(app, headers={"X-IIRP-Client": "web"})
    result = client.get("/api/v1/long-prices")
    assert result.status_code == 200 and result.json()["bars"] > 40
    assert client.post("/api/v1/long-prices/manage", json={"action": "all", "confirmed": False}).status_code == 422
    result = client.post("/api/v1/long-prices/manage", json={"action": "all", "confirmed": True})
    assert result.status_code == 202
    job = claim({"market_long_manage"})
    assert job.id == result.json()["job_id"]
    execute_business(job)
    assert client.get("/api/v1/long-prices").json()["bars"] == 0


def test_update_after_offline_period_includes_missed_sessions_and_overlap(security_id):
    with session() as s, s.begin():
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        row.complete_through = date(2026, 8, 31)
        batch, _ = _create(s, {"kind": "market_history", "request_id": "offline", "tickers": ["SYNTH"],
            "long_prices": True, "start_date": str(FIRST), "end_date": str(LAST)}, trigger="automatic", policy_key="market")
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        long_prices.plan_scope(s, scope, batch, [1])
        job = s.get(Job, scope.checkpoint["job_id"])
        assert not job.target["full"]
        assert date.fromisoformat(job.target["start_date"]) < row.complete_through
        assert job.target["end_date"] == str(LAST)


@pytest.mark.parametrize('bad_kind', ['missing', 'inconsistent', 'absent'])
def test_partial_source_retains_valid_facts_without_claiming_gap_coverage(security_id, bad_kind):
    from iirp.market.cache import covers
    with session() as s, s.begin():
        row = series(s, security_id)
        data = response()
        missing = date(2026, 9, 15)
        bad = next(item for item in data['records'] if item['date'] == str(missing))
        if bad_kind == 'missing':
            bad['open'] = None
        elif bad_kind == 'inconsistent':
            bad['low'] = '101'
        else:
            data['records'].remove(bad)
        result = long_prices.persist(s, target(row), data)
        assert not result['cached'] and result['records'] > 40
        assert row.needs_full
        assert row.details['missing_dates'] == [str(missing)]
        assert s.get(LongPriceBar, (row.id, missing)) is None
        assert not covers(row, FIRST, LAST)
        assert long_prices.local_series(s, security_id, FIRST, LAST) is None
        assert long_prices.local_series(s, security_id, date(2026, 10, 1), LAST) is row
        cache = long_prices.materialize(s, row)
        assert not covers(cache, FIRST, LAST)
        assert covers(cache, date(2026, 10, 1), LAST)
        batch, _ = _create(s, {'kind': 'market_history', 'request_id': 'source-gap',
            'tickers': ['SYNTH'], 'start_date': str(FIRST), 'end_date': str(LAST)}, trigger='manual')
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        ensured = ensure_prices(s, scope, s.get(Security, security_id), FIRST, LAST)
        assert ensured['job'].kind == 'market_history'
        assert long_prices.status(s)['ready_symbols'] == 0


def test_partial_source_retry_keeps_existing_backoff(security_id, monkeypatch):
    monkeypatch.setattr(long_prices, 'reconcile', lambda s: None)
    with session() as s, s.begin():
        s.add(CollectionStrategy(key='market', enabled=True))
        row = series(s, security_id)
        data = response()
        data['records'][10]['open'] = None
        long_prices.persist(s, target(row), data)
        assert row.needs_full and row.fetched_at is not None
        long_prices.schedule(s)
        assert s.scalar(select(func.count()).select_from(Batch)) == 0
    monkeypatch.setattr(long_prices, 'now', lambda: STAMP + timedelta(hours=6, seconds=1))
    with session() as s, s.begin():
        long_prices.schedule(s)
        assert s.scalar(select(func.count()).select_from(Batch)) == 1


@pytest.mark.parametrize('symbol', ['^GSPC', '^IXIC', '^NDX'])
def test_existing_quote_only_index_identity_is_reverified_for_daily_history(security_id, symbol):
    with session() as s, s.begin():
        security = s.get(Security, security_id)
        security.symbol, security.status = symbol, 'VERIFIED_MARKET'
        row = series(s, security_id)
        row.symbol = symbol
        batch, _ = _create(s, {'kind': 'market_history', 'request_id': 'index-daily',
            'tickers': [symbol], 'long_prices': True, 'start_date': str(FIRST), 'end_date': str(LAST)},
            trigger='automatic', policy_key='market')
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        scope.security_id = security_id
        long_prices.plan_scope(s, scope, batch, [1])
        job = s.get(Job, scope.checkpoint['job_id'])
        assert job.kind == 'market_identity'
        assert job.target['symbol'] == symbol
        assert scope.status == 'RUNNING'


def test_repeated_full_gap_is_ready_and_analysis_keeps_missing_day(security_id, monkeypatch):
    from iirp.analysis.research import compute_research
    from iirp.market.cache import coverage_for, covers
    monkeypatch.setattr(long_prices, 'reconcile', lambda s: None)
    with session() as s, s.begin():
        s.add(CollectionStrategy(key='market', enabled=True))
        row = series(s, security_id)
        data = response()
        data['records'][10]['open'] = None
        missing = data['records'][10]['date']
        assert not long_prices.persist(s, target(row), data)['cached']
        assert long_prices.persist(s, target(row), data)['cached']
        assert not row.needs_full
        assert row.details['accepted_missing_dates'] == [missing]
        assert covers(row, FIRST, LAST)
        cache = long_prices.materialize(s, row)
        assert covers(cache, FIRST, LAST)
        coverage = coverage_for(s, s.get(Security, security_id), FIRST, LAST, cache_id=cache.id)
        assert coverage['status'] == 'PARTIAL' and missing in coverage['missing_dates']
        bars, _ = price_bars(s, security_id, cache.id)
        result = compute_research({'kind': 'monthly', 'current_year': 2027, 'historical_years': 1}, bars, today=LAST)
        august = next(period for period in result['periods'] if period['month'] == 8)
        assert august['years'][0]['status'] == 'complete'
        assert missing in august['years'][0]['missing_dates']
        assert august['stats']['n'] == 1
        inventory = long_prices.status(s)
        assert inventory['status'] == 'ready' and inventory['ready_symbols'] == 1
        assert inventory['gap_symbols'] == inventory['gap_days'] == 1
        assert inventory['gaps'] == [{'symbol': 'SYNTH', 'dates': [missing], 'accepted': True}]
        row.attempted_at = STAMP - timedelta(hours=7)
        long_prices.schedule(s)
        assert s.scalar(select(func.count()).select_from(Batch)) == 0
        # The next ordinary daily response must retain the confirmed old gap.
        assert long_prices.persist(s, target(row, full=False, first=date(2026, 10, 1)),
            response(date(2026, 10, 1)))['cached']
        assert row.details['missing_dates'] == [missing] and not row.needs_full


@pytest.mark.parametrize('change', ['new', 'repaired'])
def test_changed_full_gap_requires_recheck_or_clears_gap(security_id, change):
    with session() as s, s.begin():
        row = series(s, security_id)
        data = response()
        data['records'][10]['open'] = None
        long_prices.persist(s, target(row), data)
        long_prices.persist(s, target(row), data)
        # On another price basis no saved bar stands in for a session left out.
        updated = response(close='90' if change == 'new' else '100')
        if change == 'new':
            updated['records'][10]['open'] = None
            updated['records'][11]['close'] = None
        result = long_prices.persist(s, target(row), updated)
        assert row.needs_full == (change == 'new')
        assert result['cached'] == (change == 'repaired')
        assert row.details['accepted_missing_dates'] == []
        if change == 'new':
            assert long_prices.persist(s, target(row), updated)['cached']
            assert len(row.details['accepted_missing_dates']) == 2
        else:
            assert long_prices.status(s)['gap_days'] == 0


@pytest.mark.parametrize('change', ['new', 'repaired'])
def test_recent_window_gap_change_requests_full_response(security_id, change):
    with session() as s, s.begin():
        row = series(s, security_id)
        data = response()
        missing = next(item for item in data['records'] if item['date'] == '2026-10-02')
        missing['open'] = None
        long_prices.persist(s, target(row), data)
        long_prices.persist(s, target(row), data)
        update = response(date(2026, 10, 1))
        if change == 'new':
            update['records'][1]['open'] = None
            update['records'][2]['open'] = None
            drop_bar(s, row, date(2026, 10, 5))
        generation = row.generation
        assert long_prices.persist(s, target(row, full=False, first=date(2026, 10, 1)), update)['correction']
        assert row.needs_full and row.generation == generation + 1


def drop_bar(s, row, day):
    """The series never had that session: nothing saved stands in for it."""
    s.execute(delete(LongPriceBar).where(LongPriceBar.cache_id == row.id, LongPriceBar.session_date == day))


LOST = date(2026, 10, 7)


def without(data, *days, null=False):
    """The answer without those sessions, or with their prices and actions empty."""
    names = {str(day) for day in days}
    empty = dict.fromkeys(("open", "high", "low", "close", "volume", "dividends", "splits"))
    data["records"] = [{**item, **empty} if item["date"] in names else item for item in data["records"]
                       if null or item["date"] not in names]
    return data


@pytest.mark.parametrize("null", [True, False])
@pytest.mark.parametrize("days", [(LOST,), (LAST,), (date(2026, 10, 6), LOST)])
def test_a_saved_session_the_source_lost_is_kept(security_id, null, days):
    # 2026-12-23: Yahoo answered 2026-12-22, saved the evening before, without prices for every
    # code; the recent window asked for the whole range and that erased the day.
    with session() as s, s.begin():
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        saved, generation = saved_bars(s, row), row.generation
        # The latest bar's usual correction beside it still needs no whole range.
        window = without(revised_response([str(LAST)]), *days, null=null)
        result = long_prices.persist(s, recent_window(row), window)
        assert result["cached"] and not result.get("correction")
        assert result["kept_sessions"] == [str(day) for day in days]
        assert result.get("revised_sessions") == (None if LAST in days else [str(LAST)])
        assert row.generation == generation and not row.needs_full and row.complete_through == LAST
        assert row.details["missing_dates"] == [] and row.details["invalid_dates"] == {}
        expected = {**saved, **({} if LAST in days else {LAST: Decimal("101")})}
        assert saved_bars(s, row) == expected
        assert long_prices.current(row, STAMP, LAST)
        # A whole range that lacks it too, asked for some other reason, replaces the others only.
        row.needs_full = True
        result = long_prices.persist(s, target(row), without(response(), *days, null=null))
        assert result["cached"] and result["kept_sessions"] == [str(day) for day in days]
        assert not row.needs_full and row.details["missing_dates"] == [] and saved_bars(s, row) == saved
        assert row.details["records"] == len(saved)


def test_a_lost_session_comes_back_is_kept_when_lost_again_and_follows_a_new_answer(security_id):
    recent = date(2026, 10, 1)
    with session() as s, s.begin():
        row = series(s, security_id)
        # Lost before it was saved: confirmed by two whole ranges and accepted, as a day the stock
        # did not trade on is.
        for _ in range(2):
            long_prices.persist(s, target(row), without(response(), LOST, null=True))
        assert row.details["accepted_missing_dates"] == [str(LOST)] and not row.needs_full
        assert long_prices.persist(s, recent_window(row), without(response(recent), LOST))["cached"]
        assert stored_close(s, row, LOST) is None and not row.needs_full
        # Back: the whole range is asked for and brings it.
        assert long_prices.persist(s, recent_window(row), response(recent))["correction"]
        assert long_prices.persist(s, target(row), response())["cached"]
        assert stored_close(s, row, LOST) == 100 and row.details["missing_dates"] == []
        # Lost again: kept.
        assert long_prices.persist(s, recent_window(row), without(response(recent), LOST))["cached"]
        assert long_prices.persist(s, target(row), without(response(), LOST))["kept_sessions"] == [str(LOST)]
        assert stored_close(s, row, LOST) == 100 and not row.needs_full
        # Back with another price: as answered.
        assert long_prices.persist(s, recent_window(row), revised_response([str(LOST)]))["correction"]
        answer = response()
        answer["records"] = [bar(str(LOST), close="101") if item["date"] == str(LOST) else item
                             for item in answer["records"]]
        assert long_prices.persist(s, target(row), answer)["cached"]
        assert stored_close(s, row, LOST) == 101


@pytest.mark.parametrize("change", ["split", "adjusted", "after", "new_split"])
def test_no_saved_price_of_another_basis_stands_in_for_a_lost_session(security_id, change):
    with session() as s, s.begin():
        row = series(s, security_id)
        first = target(row)
        if change == "new_split":
            first.target["end_date"] = "2026-10-08"
        long_prices.persist(s, first, response())
        answer = without(response(), LOST)
        for item in answer["records"]:
            # A split or a payout taken out of the prices before 10-08; other prices after the day;
            # a split on a session not saved yet, the bars before it not adjusted.
            if change == "split" and item["date"] < "2026-10-08":
                item.update(bar(item["date"], close="50"))
            elif change == "split" and item["date"] == "2026-10-08":
                item["splits"] = "2"
            elif change == "adjusted" and item["date"] < "2026-10-08":
                item.update(bar(item["date"], close="99.5"))
            elif change == "after" and item["date"] > str(LOST):
                item.update(bar(item["date"], close="90"))
            elif change == "new_split" and item["date"] == str(LAST):
                item["splits"] = "2"
        result = long_prices.persist(s, target(row), answer)
        assert "kept_sessions" not in result and row.needs_full
        assert row.details["missing_dates"] == [str(LOST)] and stored_close(s, row, LOST) is None


def test_the_daily_request_covers_the_accepted_gaps_of_the_last_weeks(security_id):
    with session() as s, s.begin():
        row = series(s, security_id)
        recent = long_prices.series_target(row, False, "round")["start_date"]
        for gap, start in (("2026-09-15", "2026-09-15"), ("2026-08-17", recent), ("2026-10-07", recent)):
            row.details = {"accepted_missing_dates": [gap]}
            assert long_prices.series_target(row, False, "round")["start_date"] == start
        assert long_prices.series_target(row, True, "round")["start_date"] == str(FIRST)


def test_an_answer_without_a_gap_reads_nothing_more():
    assert long_prices.keep_unanswered(None, None, {}, set()) == set()


def saved_bars(s, row):
    return {bar.session_date: bar.close for bar in s.scalars(
        select(LongPriceBar).where(LongPriceBar.cache_id == row.id))}


def message(result):
    from iirp.messages import decode
    return decode(result.get("reason")) or {}


def test_a_whole_range_answering_only_the_last_bar_keeps_a_current_members_history(
        security_id, monkeypatch):
    monkeypatch.setattr(long_prices, 'reconcile', lambda s: None)
    missing = date(2026, 9, 15)
    with session() as s, s.begin():
        s.add(CollectionStrategy(key='market', enabled=True))
        row = series(s, security_id)
        data = response()
        data['records'] = [item for item in data['records'] if item['date'] != str(missing)]
        long_prices.persist(s, target(row), data)
        long_prices.persist(s, target(row), data)
        saved, fetched = saved_bars(s, row), row.fetched_at
        assert not row.needs_full and not long_prices.held(row.details) and len(saved) > 40
        row.needs_full = True
    later = STAMP + timedelta(minutes=5)
    monkeypatch.setattr(long_prices, 'now', lambda: later)
    with session() as s, s.begin():
        row = s.get(LongPriceSeries, row.id)
        # The stock stopped trading: the whole range is answered with a missed session and
        # the last bar only, its close different from the saved one.
        answer = {'provider': 'synthetic', 'records': [bar(str(missing)), bar(str(LAST), close='90')]}
        result = long_prices.persist(s, target(row), answer)
        assert not result['cached'] and result['records'] == 1
        assert message(result) == {'code': 'long_prices.history_truncated', 'params': {
            'saved': len(saved), 'saved_first': str(FIRST), 'returned': 2,
            'returned_first': str(missing)}}
        assert saved_bars(s, row) == {**saved, missing: Decimal('100')}
        assert row.details['error'] == result['reason'] and row.details['records'] == len(saved) + 1
        assert row.needs_full and row.fetched_at == fetched and row.attempted_at == later
        assert row.start_date == FIRST and row.complete_through == LAST
        # It waits as after a failed attempt: the next ticks queue nothing.
        long_prices.schedule(s)
        assert s.scalar(select(func.count()).select_from(Batch)) == 0
    monkeypatch.setattr(long_prices, 'now', lambda: later + timedelta(seconds=1))
    with session() as s, s.begin():
        long_prices.schedule(s)
        assert s.scalar(select(func.count()).select_from(Batch)) == 0
    retry = timedelta(seconds=long_prices.config()['retry_seconds'])
    monkeypatch.setattr(long_prices, 'now', lambda: later + retry + timedelta(seconds=1))
    with session() as s, s.begin():
        long_prices.schedule(s)
        assert s.scalar(select(func.count()).select_from(Batch)) == 1


def test_the_truncated_answer_waits_through_its_planned_job(security_id):
    with session() as s, s.begin():
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        saved = saved_bars(s, row)
        row.needs_full = True
        batch, _ = _create(s, {'kind': 'market_history', 'request_id': 'truncated', 'tickers': ['SYNTH'],
            'long_prices': True, 'start_date': str(FIRST), 'end_date': str(LAST)},
            trigger='automatic', policy_key='market')
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        long_prices.plan_scope(s, scope, batch, [1])
        job = s.get(Job, scope.checkpoint['job_id'])
        assert job.target['full']
    with session() as s, s.begin():
        job, row = s.get(Job, job.id), s.get(LongPriceSeries, row.id)
        result = long_prices.persist(s, job, response(LAST))
        job.status, job.error, job.result = 'PARTIAL', result['reason'], result
        job.finished_at = STAMP + timedelta(minutes=1)
        scope = s.get(RequestScope, scope.id)
        long_prices.plan_scope(s, scope, s.get(Batch, batch.id), [1])
        assert scope.status == 'PARTIAL' and scope.wait_reason == result['reason']
        assert row.details['error'] == result['reason'] and row.attempted_at == job.finished_at
        assert long_prices.UNAVAILABLE not in row.details
        assert saved_bars(s, row) == saved


def test_a_whole_range_holding_under_the_share_of_saved_sessions_keeps_them(security_id):
    with session() as s, s.begin():
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        saved = saved_bars(s, row)
        # Starting on the first saved session, but every third session only.
        answer = response(close='90')
        answer['records'] = answer['records'][::3]
        result = long_prices.persist(s, target(row), answer)
        assert message(result)['code'] == 'long_prices.history_truncated'
        assert message(result)['params']['returned_first'] == str(FIRST)
        assert result['records'] == 0 and saved_bars(s, row) == saved


@pytest.mark.parametrize('kept,truncated', [(0, False), (-1, True)])
def test_the_share_of_saved_sessions_is_a_strict_bound(security_id, kept, truncated):
    with session() as s, s.begin():
        row = series(s, security_id)
        data = response()
        # A saved count the share divides exactly: the bound itself is not truncated.
        share = long_prices.config()['truncated_share']
        while (len(data['records']) * share) % 1:
            del data['records'][1]
        long_prices.persist(s, target(row), data)
        saved = saved_bars(s, row)
        answer = response(close='90')
        keep = int(len(saved) * share) + kept
        answer['records'] = answer['records'][:1] + answer['records'][-keep + 1:]
        result = long_prices.persist(s, target(row), answer)
        assert (message(result).get('code') == 'long_prices.history_truncated') == truncated
        assert len(saved_bars(s, row)) == (len(saved) if truncated else keep)


@pytest.mark.parametrize('first,truncated', [(date(2026, 9, 2), False), (date(2026, 9, 3), True)])
def test_a_first_bar_after_the_reuse_gap_keeps_any_series(security_id, first, truncated):
    with session() as s, s.begin():
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        saved = saved_bars(s, row)
        assert first - FIRST - timedelta(days=long_prices.config()['reused_gap_days']) \
            == timedelta(days=truncated)
        result = long_prices.persist(s, target(row), response(first, close='90'))
        assert (message(result).get('code') == 'long_prices.history_truncated') == truncated
        assert saved_bars(s, row) == (saved if truncated else {
            day: Decimal('90') for day in long_prices.sessions(first, LAST)})


# Sessions after LAST, for a stock that stopped trading on it.
AFTER = long_prices.sessions(LAST + timedelta(days=1), LAST + timedelta(days=30))


def later(monkeypatch, day, hour=22):
    """Move the clock to ``day`` at ``hour`` Eastern, after its daily time."""
    stamp = datetime.combine(day, datetime.min.time(), calendar.ET) + timedelta(hours=hour)
    monkeypatch.setattr(long_prices, "now", lambda: stamp)
    monkeypatch.setattr(long_prices, "last_completed_session", lambda **_: day)
    return stamp


def span(row, first, end, *, full):
    return SimpleNamespace(target={"series_id": row.id, "security_id": row.security_id,
        "generation": row.generation, "start_date": str(first), "end_date": str(end), "full": full})


def batches(s):
    return s.scalar(select(func.count()).select_from(Batch))


@pytest.mark.parametrize("gap", ["latest", "historical"])
def test_accepted_gaps_queue_nothing_over_scheduling_ticks(security_id, monkeypatch, gap):
    monkeypatch.setattr(long_prices, "reconcile", lambda s: None)
    with session() as s, s.begin():
        s.add(CollectionStrategy(key="market", enabled=True))
        row = series(s, security_id)
        data = response()
        # The latest two sessions missing, or one old session (a single-day gap).
        records = data["records"]
        data["records"] = records[:-2] if gap == "latest" else records[:10] + records[11:]
        long_prices.persist(s, target(row), data)
        assert long_prices.persist(s, target(row), data)["cached"]
        assert not row.needs_full and row.details["missing_dates"]
        assert row.details["accepted_missing_dates"] == row.details["missing_dates"]
        assert (str(LAST) in row.details["missing_dates"]) == (gap == "latest")
        assert not long_prices.halted(row, LAST)
    for tick in range(3):
        stamp = STAMP + timedelta(seconds=4 * tick)
        monkeypatch.setattr(long_prices, "now", lambda stamp=stamp: stamp)
        with session() as s, s.begin():
            long_prices.schedule(s)
            assert batches(s) == 0
    retry = timedelta(seconds=long_prices.config()["retry_seconds"])
    monkeypatch.setattr(long_prices, "now", lambda: STAMP + retry + timedelta(seconds=1))
    with session() as s, s.begin():
        long_prices.schedule(s)
        # The source may still publish the latest session: asked again after the retry delay.
        assert batches(s) == (gap == "latest")


def test_unaccepted_gaps_and_new_sessions_are_still_fetched(security_id, monkeypatch):
    monkeypatch.setattr(long_prices, "reconcile", lambda s: None)
    with session() as s, s.begin():
        s.add(CollectionStrategy(key="market", enabled=True))
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        data = response(close="90")
        del data["records"][10]
        # A new gap is checked again whole after the retry delay, as before.
        assert not long_prices.persist(s, target(row), data)["cached"] and row.needs_full
        assert long_prices.due(s, STAMP, LAST) == []
        retry = timedelta(seconds=long_prices.config()["retry_seconds"])
        assert long_prices.due(s, STAMP + retry, LAST) == ["SYNTH"]
        long_prices.persist(s, target(row), response())
        assert not row.needs_full and not row.details["missing_dates"]
    stamp = later(monkeypatch, AFTER[0])
    with session() as s, s.begin():
        # A new session is fetched at the daily time.
        assert long_prices.due(s, stamp, AFTER[0]) == ["SYNTH"]


@pytest.mark.parametrize("missed", [2, 3])
def test_a_listed_stock_answered_without_bars_for_three_sessions_is_halted(
        security_id, monkeypatch, missed):
    with session() as s, s.begin():
        s.add(CollectionStrategy(key="market", enabled=True))
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
    end = AFTER[missed - 1]
    stamp = later(monkeypatch, end)
    window = date(2026, 10, 1)
    with session() as s, s.begin():
        row = s.get(LongPriceSeries, row.id)
        # The recent window is answered up to LAST only.
        result = long_prices.persist(s, span(row, window, end, full=False), response(window))
        if missed == 2:
            # Two sessions: a gap change, checked whole as before.
            assert result["correction"] and row.needs_full and not long_prices.halted(row, end)
            return
        stretch = [str(day) for day in AFTER[:3]]
        assert result["cached"] and not row.needs_full and row.complete_through == end
        assert row.details["missing_dates"] == row.details["accepted_missing_dates"] == stretch
        assert long_prices.halted(row, end) and not long_prices.quiet(row, end)
        assert long_prices.status(s)["status"] == "ready"
        # Tried at most once a day.
        assert long_prices.due(s, stamp, end) == []
        assert long_prices.due(s, stamp + timedelta(hours=23), AFTER[3]) == []
        assert long_prices.due(s, stamp + timedelta(days=1), AFTER[3]) == ["SYNTH"]
    stamp = later(monkeypatch, AFTER[3])
    with session() as s, s.begin():
        row = s.get(LongPriceSeries, row.id)
        # The next day's window only lengthens the stretch: no whole-range fetch.
        result = long_prices.persist(s, span(row, window, AFTER[3], full=False), response(window))
        assert result["cached"] and not row.needs_full and row.complete_through == AFTER[3]
        assert row.details["accepted_missing_dates"] == [str(day) for day in AFTER[:4]]
        # Trading again: a bar inside the stretch is a gap change checked whole.
        answer = response(window)
        answer["records"].append(bar(str(AFTER[3])))
        result = long_prices.persist(s, span(row, window, AFTER[3], full=False), answer)
        assert result["correction"] and row.needs_full


def test_a_truncated_answer_accepts_the_sessions_after_the_last_bar_once_halted(
        security_id, monkeypatch):
    with session() as s, s.begin():
        s.add(CollectionStrategy(key="market", enabled=True))
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        saved = saved_bars(s, row)
        # A gap change asked for the whole range.
        row.needs_full = True
    for missed in (2, 3):
        end = AFTER[missed - 1]
        later(monkeypatch, end)
        with session() as s, s.begin():
            row = s.get(LongPriceSeries, row.id)
            result = long_prices.persist(s, span(row, FIRST, end, full=True),
                                         {"provider": "synthetic", "records": [bar(str(LAST))]})
            assert message(result)["code"] == "long_prices.history_truncated"
            assert saved_bars(s, row) == saved
            # Two missing sessions still wait for the whole range; three are accepted.
            assert row.needs_full == (missed == 2)
            assert row.complete_through == (LAST if missed == 2 else end)
    with session() as s, s.begin():
        row = s.get(LongPriceSeries, row.id)
        stretch = [str(day) for day in AFTER[:3]]
        assert row.details["missing_dates"] == row.details["accepted_missing_dates"] == stretch
        assert row.details["records"] == len(saved) and long_prices.halted(row, AFTER[2])
        # No longer shown as filling; read as complete with the stretch missing.
        assert long_prices.status(s)["status"] == "ready"
        from iirp.market.cache import covers
        assert covers(row, FIRST, AFTER[2])


@pytest.mark.parametrize("answer,status", [
    # The latest session not published yet: retried soon by the series itself.
    ("latest", "READY"),
    # A new missing session: checked whole after the retry delay by the series itself.
    ("gap", "READY"),
    # No prices: a failure the batch shows.
    ("empty", "PARTIAL"),
])
def test_a_daily_update_scope_is_partial_only_for_failures(security_id, monkeypatch, answer,
                                                            status):
    stamp = latest_retry_clock(monkeypatch)
    with session() as s, s.begin():
        row = seed_previous_session(s, security_id)
        batch, _ = _create(s, {"kind": "market_history", "request_id": "daily", "tickers": ["SYNTH"],
            "long_prices": True, "start_date": str(FIRST), "end_date": str(LAST)},
            trigger="automatic", policy_key="market")
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        long_prices.plan_scope(s, scope, batch, [1])
        job = s.get(Job, scope.checkpoint["job_id"])
        data = response(date.fromisoformat(job.target["start_date"]))
        if answer == "latest":
            data["records"].pop()
        elif answer == "gap":
            # The whole range, after the recent window found a new gap.
            data = response()
            data["records"][-3]["open"] = None
            drop_bar(s, row, date.fromisoformat(data["records"][-3]["date"]))
            row.needs_full = True
            job.target = {**job.target, "full": True, "start_date": str(FIRST)}
        else:
            data = {"provider": "synthetic"}
        result = long_prices.persist(s, job, data)
        # As the worker finishes it (``jobs.handlers``).
        assert not result["cached"]
        job.status, job.error, job.result = "PARTIAL", result["reason"], result
        job.finished_at = stamp + timedelta(seconds=1)
        long_prices.plan_scope(s, scope, batch, [1])
        assert scope.status == status
        assert scope.wait_reason == (None if status == "READY" else result["reason"])
        # Planned again, it stays as it is; the series keeps its own retry.
        long_prices.plan_scope(s, scope, batch, [1])
        assert scope.status == status and s.scalar(select(func.count()).select_from(Job)) == 1
        retry = "latest_retry_seconds" if answer == "latest" else "retry_seconds"
        wait = timedelta(seconds=long_prices.config()[retry])
        assert long_prices.due(s, stamp + wait - timedelta(seconds=2), LAST) == []
        assert long_prices.due(s, stamp + wait + timedelta(seconds=2), LAST) == ["SYNTH"]


def series_with_bars(s):
    """The series holding bars by probing ``long_price_bar``, as scheduling did before."""
    from sqlalchemy import exists
    return set(s.scalars(select(LongPriceSeries.id).where(
        exists().where(LongPriceBar.cache_id == LongPriceSeries.id))))


@pytest.mark.parametrize("path", ["created", "persisted", "empty", "rejected", "truncated",
                                  "trimmed", "trimmed_all", "deleted", "deleted_quarter",
                                  "refilled"])
def test_the_series_row_tells_which_series_hold_bars(security_id, monkeypatch, path):
    no_etfs(monkeypatch)
    with session() as s, s.begin():
        defaults(s)
        row = series(s, security_id)
        if path != "created":
            long_prices.persist(s, target(row), {"provider": "synthetic"} if path == "empty"
                                else response())
        if path == "rejected":
            # A former member answered from long after its first bar: a later holder's.
            long_prices.mark(row, long_prices.FORMER)
            result = long_prices.persist(s, target(row), response(date(2026, 9, 15)))
            assert message(result)["code"] == "long_prices.ticker_reused"
        elif path == "truncated":
            long_prices.persist(s, target(row), response(LAST))
        elif path.startswith("trimmed"):
            long_prices.trim(s, row, LAST + timedelta(days=1) if path == "trimmed_all"
                             else date(2026, 9, 1))
        elif path.startswith("deleted") or path == "refilled":
            long_prices.manage(s, {"deleted": "all", "deleted_quarter": "quarter",
                                   "refilled": "refill"}[path])
        s.flush()
        rows = s.scalars(select(LongPriceSeries)).all()
        assert {row.id for row in rows if long_prices.populated(row)} == series_with_bars(s)
        assert bool(series_with_bars(s)) == (path in ("persisted", "rejected", "truncated",
                                                      "trimmed", "deleted_quarter", "refilled"))
        # Scheduling and the status read the same as with the probe. The status's bytes are the
        # tables' size on disk, which the database's own maintenance may change between reads.
        def read():
            state = long_prices.status(s)
            return long_prices.due(s, STAMP, LAST), {**state, "bytes": None}

        found = read()
        monkeypatch.setattr(long_prices, "populated",
                            lambda row: row.id in series_with_bars(s))
        assert read() == found


@pytest.mark.parametrize('answer', ['longer', 'revised'])
def test_a_whole_range_as_long_or_longer_still_replaces_the_saved_bars(security_id, answer):
    with session() as s, s.begin():
        row = series(s, security_id)
        kept_from = FIRST if answer == 'revised' else date(2026, 9, 1)
        long_prices.persist(s, target(row), response(kept_from))
        result = long_prices.persist(s, target(row), response(close='90'))
        assert result['cached'] and 'error' not in row.details
        assert saved_bars(s, row) == {day: Decimal('90') for day in long_prices.sessions(FIRST, LAST)}
        assert row.details['records'] == len(long_prices.sessions(FIRST, LAST))


@pytest.mark.parametrize("stamp,start", [
    (STAMP, date(2016, 1, 1)),
    # 23:00 on December 31 in New York is still the old year.
    (datetime(2027, 1, 1, 4, tzinfo=timezone.utc), date(2016, 1, 1)),
    (datetime(2027, 1, 1, 5, tzinfo=timezone.utc), date(2017, 1, 1)),
])
def test_history_starts_on_january_first_of_the_tenth_complete_year(monkeypatch, stamp, start):
    monkeypatch.setattr(long_prices, "now", lambda: stamp)
    assert long_prices.history_start() == start


def reconcile_alone(s, monkeypatch):
    import iirp.analysis.sectors as sectors
    monkeypatch.setattr(sectors, "sector_etfs", lambda: [])
    monkeypatch.setattr(sectors, "group_etfs", lambda: [])
    long_prices.reconcile(s)


def test_series_saved_from_a_later_start_are_fetched_again_whole_once(security_id, monkeypatch):
    with session() as s, s.begin():
        defaults(s)
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        row.attempted_at = STAMP
        generation = row.generation
        reconcile_alone(s, monkeypatch)
        assert row.retain_from == date(2016, 1, 1) and row.needs_full and row.attempted_at is None
        assert row.generation == generation + 1
        # Existing bars stay readable until the whole range replaces them.
        assert s.scalar(select(func.count()).select_from(LongPriceBar)) == len(long_prices.sessions(FIRST, LAST))
        reconcile_alone(s, monkeypatch)
        assert row.generation == generation + 1
        long_prices.schedule(s)
        batch = s.scalar(select(Batch).where(Batch.params["long_prices"].astext == "true"))
        assert "SYNTH" in batch.params["tickers"] and batch.params["start_date"] == "2016-01-01"
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id,
            RequestScope.security_id == security_id))
        long_prices.plan_scope(s, scope, batch, [1])
        job = s.get(Job, scope.checkpoint["job_id"])
        assert job.kind == "market_long_history" and job.priority == 60
        assert job.target["full"] and job.target["start_date"] == "2016-01-01"


def test_new_year_moves_the_start_forward_and_drops_older_bars(security_id, monkeypatch):
    with session() as s, s.begin():
        row = series(s, security_id)
        row.retain_from = date(2016, 1, 1)
        job = SimpleNamespace(target={"series_id": row.id, "security_id": row.security_id,
            "generation": row.generation, "start_date": "2016-12-01", "end_date": "2017-01-31", "full": True})
        long_prices.persist(s, job, {"provider": "synthetic", "records": [bar(str(day))
            for day in long_prices.sessions(date(2016, 12, 1), date(2017, 1, 31))]})
        row.details = {**row.details, "missing_dates": ["2016-12-15", "2017-01-10"]}
        generation = row.generation
        monkeypatch.setattr(long_prices, "now", lambda: datetime(2027, 1, 2, 15, tzinfo=timezone.utc))
        reconcile_alone(s, monkeypatch)
        assert row.retain_from == date(2017, 1, 1) and row.start_date == date(2017, 1, 1)
        assert not row.needs_full and row.generation == generation
        assert row.details["missing_dates"] == ["2017-01-10"]
        days = s.scalars(select(LongPriceBar.session_date).where(LongPriceBar.cache_id == row.id)).all()
        assert days and min(days) >= date(2017, 1, 1)


@pytest.mark.parametrize("action,months", [("year", 12), ("quarter", 3)])
def test_deleted_history_is_not_downloaded_again_across_years(security_id, monkeypatch, action, months):
    with session() as s, s.begin():
        row = series(s, security_id)
        row.retain_from = long_prices.history_start()
        long_prices.persist(s, target(row), response())
        long_prices.manage(s, action)
        cutoff = STAMP.date() - relativedelta(months=months)
        generation = row.generation
        reconcile_alone(s, monkeypatch)
        monkeypatch.setattr(long_prices, "now", lambda: datetime(2027, 1, 2, 15, tzinfo=timezone.utc))
        reconcile_alone(s, monkeypatch)
        assert row.retain_from == cutoff and not row.needs_full and row.generation == generation
        # Refilling returns to the rolling start rather than pinning today's date.
        long_prices.manage(s, "refill")
        assert row.retain_from == date(2017, 1, 1) and row.needs_full
        assert "long_prices" not in s.get(long_prices.Preferences, 1).values


def test_series_one_session_behind_covers_until_its_closing_bar_is_final(security_id, monkeypatch):
    import iirp.market.cache as price_cache
    import iirp.market.yahoo as yahoo
    calls = []
    monkeypatch.setattr(yahoo, "fetch_market", lambda *args: calls.append(args))
    # Closed on LAST, before its daily bar is final.
    clock = [SETTLING]
    monkeypatch.setattr(price_cache, "now", lambda: clock[0])
    monkeypatch.setattr(calendar, "last_completed_session", lambda as_of=None, calendar="XNYS": LAST)
    previous = date(2026, 10, 8)
    with session() as s, s.begin():
        row = series(s, security_id)
        behind = SimpleNamespace(target={**target(row).target, "end_date": str(previous)})
        long_prices.persist(s, behind, {"provider": "synthetic", "records": [
            bar(str(day)) for day in long_prices.sessions(FIRST, previous)]})
        assert row.complete_through == previous and not row.needs_full
        security = s.get(Security, security_id)
        batch, _ = _create(s, {"kind": "market_history", "request_id": "behind", "tickers": ["SYNTH"],
            "start_date": str(FIRST), "end_date": str(LAST)})
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))

        assert price_cache.covers(row, FIRST, LAST)
        ensured = ensure_prices(s, scope, security, FIRST, LAST)
        # A copy of the series is complete only as far as the series is.
        assert ensured["job"] is None and ensured["cache"].complete_through == previous
        coverage = price_cache.coverage_for(s, security, FIRST, LAST, cache_id=ensured["cache"].id)
        assert coverage["status"] == "COMPLETE" and coverage["last_valid_date"] == str(previous)
        assert calls == []
        assert s.scalar(select(func.count()).select_from(Job).where(Job.kind == "market_history")) == 0

        # The bar is final: the series is behind, so the copy no longer answers. Only the
        # series' recent sessions are fetched, not a whole range into a 24-hour cache.
        clock[0] = SETTLED
        assert not price_cache.covers(row, FIRST, LAST)
        assert not price_cache.covers(ensured["cache"], FIRST, LAST)
        job = ensure_prices(s, scope, security, FIRST, LAST)["job"]
        assert job.kind == "market_long_history" and not job.target["full"]
        assert job.target["end_date"] == str(LAST) and job.target["round"] == f"close:{LAST}"
        assert ensure_prices(s, scope, security, FIRST, LAST)["job"].id == job.id
        # The source answered without the session (published late): answer through the one before.
        job.status = "SUCCEEDED"
        s.flush()
        ensured = ensure_prices(s, scope, security, FIRST, LAST)
        assert ensured["job"] is None and ensured["cache"].complete_through == previous
        assert s.scalar(select(func.count()).select_from(Job).where(Job.kind == "market_history")) == 0

        # Once the daily update has run, the series covers again.
        long_prices.persist(s, target(row), response())
        assert price_cache.covers(row, FIRST, LAST)


def test_other_caches_still_need_the_latest_completed_session(security_id, monkeypatch):
    import iirp.market.cache as price_cache
    monkeypatch.setattr(price_cache, "now", lambda: SETTLED)
    monkeypatch.setattr(calendar, "last_completed_session", lambda as_of=None, calendar="XNYS": LAST)
    behind = SimpleNamespace(start_date=FIRST, complete_through=date(2026, 10, 8), provider="yfinance", details={})
    assert not price_cache.covers(behind, FIRST, LAST)
    assert price_cache.covers(SimpleNamespace(**{**vars(behind), "complete_through": LAST}), FIRST, LAST)


@pytest.mark.parametrize("state", ["unplanned", "QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "PARTIAL", "CANCELLED", "PAUSED"])
def test_grace_after_daily_time_follows_this_series_task(security_id, monkeypatch, state):
    import iirp.market.cache as prices
    from iirp.models import now
    monkeypatch.setattr(prices, "now", lambda: datetime(2026, 10, 9, 22, tzinfo=timezone.utc))
    previous = date(2026, 10, 8)
    with session() as s, s.begin():
        row = series(s, security_id)
        job = SimpleNamespace(target={**target(row).target, "end_date": str(previous)})
        long_prices.persist(s, job, {"records": [bar(str(day)) for day in calendar.sessions(FIRST, previous)]})
        copy = long_prices.materialize(s, row)
        batch, _ = _create(s, {"kind": "market_history", "request_id": "daily-grace", "tickers": ["SYNTH"],
            "long_prices": True, "start_date": str(FIRST), "end_date": str(LAST)},
            trigger="automatic", policy_key="market")
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        if state != "unplanned":
            long_prices.plan_scope(s, scope, batch, [1])
            task = s.get(Job, scope.checkpoint["job_id"])
            task.status = state
            # Leave the scope RUNNING to prove a finished task ends grace immediately.
            task.finished_at = now() if state in {"SUCCEEDED", "FAILED", "PARTIAL", "CANCELLED"} else None
        s.flush()
        pending = state in {"unplanned", "QUEUED", "RUNNING"}
        assert prices.covers(row, FIRST, LAST) == pending
        assert prices.covers(copy, FIRST, LAST) == pending
        if pending:
            # Neither a different stock nor an older session can grant grace.
            scope.security_id = None
            s.flush()
            assert not prices.covers(row, FIRST, LAST)
            scope.security_id, scope.end_date = security_id, previous
            s.flush()
            assert not prices.covers(row, FIRST, LAST)


@pytest.mark.parametrize("kind", ["monthly", "interval", "earnings", "custom"])
def test_analysis_stops_at_the_session_before_until_its_bar_is_final(security_id, monkeypatch, kind):
    import json

    from iirp.analysis import freshness, requests
    from iirp.events import service
    from iirp.jobs import planner
    from iirp.market import cache as prices
    from iirp.models import AnalysisRequest

    from tests.analysis.test_performance_pipeline import finish_compute, params
    from tests.clock import set_clock
    stamp = SETTLING
    previous = date(2026, 10, 8)
    set_clock(monkeypatch, lambda: stamp)
    for module in (service, prices, freshness):
        monkeypatch.setattr(module, "now", lambda: stamp)
    with session() as s, s.begin():
        row = series(s, security_id)
        first = date(2024, 1, 1)
        row.retain_from = first
        job = SimpleNamespace(target={**target(row, first=first).target, "end_date": str(previous)})
        long_prices.persist(s, job, {"records": [bar(str(day)) for day in calendar.sessions(first, previous)]})
    if kind in {"monthly", "interval"}:
        created = requests.create_analysis(params(kind=kind, tickers=["SYNTH"], current_year=2026,
            start_mmdd="01-01", end_mmdd="12-31", benchmark=None, sector_benchmark=None))
        identifier = created["id"]
    else:
        event = {"ticker": "SYNTH", "date": str(LAST), "session": "before_open", "name": "Synthetic event"}
        created = service.create_set({"kind": kind, "text": json.dumps({"events": [event]}), "title": None,
            "request_id": "daily-grace-event", "analyze": True, "n": 3, "benchmark": None, "sector_benchmark": None})
        identifier = created["analysis"]["analysis_id"]
    planner.plan_tick()
    if kind in {"monthly", "interval"}:
        finish_compute()
    with session() as s:
        request = s.get(AnalysisRequest, identifier)
        assert request.params["cutoff_date"] == str(previous)
        assert request.params["daily_update_pending"] == str(LAST)
        assert "freshness.close_settling" in freshness.freshness(s, request)["note"]
        assert not freshness.freshness(s, request)["superseded"]
        assert s.scalar(select(func.count()).select_from(Job).where(Job.kind == "market_history")) == 0
    result = service.get_analysis(identifier) if kind in {"earnings", "custom"} else requests.get_analysis(identifier)
    if kind in {"earnings", "custom"}:
        assert result["cutoff_date"] == str(previous)
        assert result["tickers"][0]["result"]["cutoff_date"] == str(previous)
    else:
        assert result["results"][0]["data"]["metadata"]["params"]["cutoff_date"] == str(previous)


def test_a_research_waiting_for_the_closing_bar_fetches_only_that_session_once_it_is_final(
        security_id, monkeypatch):
    from iirp.analysis import freshness, requests
    from iirp.jobs import planner
    from iirp.market import cache as prices
    from iirp.models import AnalysisRequest

    from tests.analysis.test_performance_pipeline import finish_compute, params
    from tests.clock import set_clock
    clock = [SETTLING]
    set_clock(monkeypatch, lambda: clock[0])
    for module in (prices, freshness):
        monkeypatch.setattr(module, "now", lambda: clock[0])
    previous = date(2026, 10, 8)
    with session() as s, s.begin():
        row = series(s, security_id)
        first = date(2024, 1, 1)
        row.retain_from = first
        job = SimpleNamespace(target={**target(row, first=first).target, "end_date": str(previous)})
        long_prices.persist(s, job, {"records": [bar(str(day)) for day in calendar.sessions(first, previous)]})
    created = requests.create_analysis(params(kind="monthly", tickers=["SYNTH"], current_year=2026,
        start_mmdd="01-01", end_mmdd="12-31", benchmark=None, sector_benchmark=None))
    planner.plan_tick()
    finish_compute()
    clock[0] = SETTLED
    with session() as s:
        assert freshness.freshness(s, s.get(AnalysisRequest, created["id"]))["superseded"]
    # The page fetches again once: the same conditions, now through LAST.
    child = requests.refresh_analysis(created["id"])
    assert child["id"] != created["id"]
    planner.plan_tick()
    with session() as s:
        request = s.get(AnalysisRequest, child["id"])
        assert request.params["cutoff_date"] == str(LAST) and request.params["daily_update_pending"] is None
        jobs = s.scalars(select(Job).where(Job.kind.in_(("market_history", "market_long_history")))).all()
        # One fetch of the series' recent sessions, shared with "update now" and the daily update.
        assert [(job.kind, job.target["full"], job.target["end_date"]) for job in jobs] == [
            ("market_long_history", False, str(LAST))]
        assert not freshness.freshness(s, request)["superseded"]


def test_insider_windows_wait_for_the_final_bar_without_requesting_prices(security_id, monkeypatch):
    from iirp.analysis import insider_windows as windows
    from iirp.market import cache as prices
    stamp = SETTLING
    previous = date(2026, 10, 8)
    monkeypatch.setattr(prices, "now", lambda: stamp)
    monkeypatch.setattr(windows, "now", lambda: stamp)
    with session() as s, s.begin():
        row = series(s, security_id)
        job = SimpleNamespace(target={**target(row).target, "end_date": str(previous)})
        long_prices.persist(s, job, {"records": [bar(str(day)) for day in calendar.sessions(FIRST, previous)]})
        items = [{"ticker": "SYNTH", "date": str(LAST)}, {"ticker": "SYNTH", "date": str(previous)}]
        result = windows.trade_windows(s, items, 1, today=LAST)
        assert result["tickers"]["SYNTH"]["status"] == "ready"
        assert result["items"][0]["before"]["status"] == "daily_update_pending"
        assert result["items"][1]["after"]["status"] == "daily_update_pending"
        assert windows.request_trade_prices(s, items, 1) == {"requested": [], "batch_ids": []}


def test_analysis_cutoff_reads_the_series_behind_an_older_copy(security_id, monkeypatch):
    from iirp.analysis import freshness, requests
    from iirp.jobs import planner
    from iirp.market import cache as prices
    from iirp.models import AnalysisRequest

    from tests.analysis.test_performance_pipeline import finish_compute, params
    from tests.clock import set_clock
    stamp = SETTLING
    previous = date(2026, 10, 8)
    older = calendar.previous_session(previous)
    set_clock(monkeypatch, lambda: stamp)
    for module in (prices, freshness):
        monkeypatch.setattr(module, "now", lambda: stamp)
    with session() as s, s.begin():
        row = series(s, security_id)
        first = date(2024, 1, 1)
        row.retain_from = first
        for end in (older, previous):
            job = SimpleNamespace(target={**target(row, first=first).target, "end_date": str(end)})
            long_prices.persist(s, job, {"records": [bar(str(day)) for day in calendar.sessions(first, end)]})
            if end == older:
                # A copy made during yesterday's grace is still unexpired.
                long_prices.materialize(s, row)
    created = requests.create_analysis(params(kind="monthly", tickers=["SYNTH"], current_year=2026,
        start_mmdd="01-01", end_mmdd="12-31", benchmark=None, sector_benchmark=None))
    planner.plan_tick()
    finish_compute()
    with session() as s:
        request = s.get(AnalysisRequest, created["id"])
        assert request.params["cutoff_date"] == str(previous)
        assert request.params["daily_update_pending"] == str(LAST)
    result = requests.get_analysis(created["id"])
    assert result["results"][0]["data"]["metadata"]["params"]["cutoff_date"] == str(previous)


def latest_retry_clock(monkeypatch):
    stamp = datetime(2026, 10, 9, 17, 30, tzinfo=calendar.ET)
    monkeypatch.setattr(long_prices, "now", lambda: stamp)
    return stamp


def seed_previous_session(s, security_id):
    row = series(s, security_id)
    old = target(row)
    old.target["end_date"] = "2026-10-08"
    long_prices.persist(s, old, response())
    return row


@pytest.mark.parametrize("invalid", [False, True])
def test_latest_session_retries_recent_window_after_half_hour_and_publishes_late_bar(security_id, monkeypatch, invalid):
    stamp = latest_retry_clock(monkeypatch)
    recent = date(2026, 10, 1)
    with session() as s, s.begin():
        row = seed_previous_session(s, security_id)
        generation = row.generation
        data = response(recent)
        if invalid:
            data["records"][-1]["low"] = "101"
        else:
            data["records"].pop()
        result = long_prices.persist(s, target(row, full=False, first=recent), data)
        assert not result["cached"] and result.get("latest_session_pending")
        assert not row.needs_full and row.generation == generation
        assert row.complete_through == date(2026, 10, 8)
        assert row.details["accepted_missing_dates"] == []
        assert long_prices.due(s, stamp + timedelta(minutes=29), LAST) == []
        assert long_prices.due(s, stamp + timedelta(minutes=30), LAST) == ["SYNTH"]
        identifier = row.id
        inventory = long_prices.status(s)
        assert inventory["ready_symbols"] == 0 and not inventory["gaps"][0]["accepted"]
    # The retry state must survive a new database session / worker restart.
    monkeypatch.setattr(long_prices, "now", lambda: stamp + timedelta(minutes=30))
    with session() as s, s.begin():
        row = s.get(LongPriceSeries, identifier)
        next_target = long_prices.series_target(row, row.needs_full, "late-session")
        assert not next_target["full"] and next_target["start_date"] > str(FIRST)
        assert long_prices.persist(s, SimpleNamespace(target=next_target), response(recent))["cached"]
        assert row.complete_through == LAST and row.generation == generation
        assert "latest_session_retry" not in row.details
        assert long_prices.due(s, stamp + timedelta(hours=1), LAST) == []


def test_latest_session_retry_cap_and_cutoff_do_not_accept_a_missing_bar(security_id, monkeypatch):
    stamp = latest_retry_clock(monkeypatch)
    with session() as s, s.begin():
        row = seed_previous_session(s, security_id)
        data = response()
        data["records"].pop()
        for attempt in range(5):
            at = stamp + timedelta(minutes=30 * attempt)
            monkeypatch.setattr(long_prices, "now", lambda: at)
            assert not long_prices.persist(s, target(row), data)["cached"]
            assert row.complete_through == date(2026, 10, 8) and not row.needs_full
            assert row.details["accepted_missing_dates"] == []
        assert long_prices.due(s, at + timedelta(minutes=30), LAST) == []
        assert long_prices.due(s, at + timedelta(hours=6), LAST) == ["SYNTH"]
        # An otherwise eligible first attempt cannot get the short wait after 20:00,
        # or on the next (non-trading) date.
        row.details = {**row.details, "latest_session_retry": {"date": str(LAST), "attempts": 1}}
        row.attempted_at = row.fetched_at = stamp + timedelta(hours=2)
        assert long_prices.due(s, stamp + timedelta(hours=2, minutes=29), LAST) == []
        assert long_prices.due(s, stamp + timedelta(hours=2, minutes=30), LAST) == []
        row.attempted_at = row.fetched_at = stamp + timedelta(hours=6)
        assert long_prices.due(s, stamp + timedelta(hours=7), LAST) == []


@pytest.mark.parametrize(("asked", "again"), [
    ((9, 19, 30), (9, 21, 45)), ((9, 21, 45), (10, 1, 30)), ((9, 23, 30), (10, 1, 30)),
    ((10, 1, 30), (10, 7, 30)), ((10, 7, 30), (10, 13, 30)),
])
def test_a_missing_latest_session_is_asked_again_in_the_evening(security_id, monkeypatch, asked, again):
    """Only one missing alone: any other wait after an attempt keeps its six hours."""
    stamp = latest_retry_clock(monkeypatch)
    asked, again = (datetime(2026, 10, *at, tzinfo=calendar.ET) for at in (asked, again))
    with session() as s, s.begin():
        row = seed_previous_session(s, security_id)
        data = response()
        data["records"].pop()
        long_prices.persist(s, target(row), data)
        assert row.details["latest_session_retry"] == {"date": str(LAST), "attempts": 1}
        row.attempted_at = asked
        row.details = {**row.details, "latest_session_retry": {"date": str(LAST), "attempts": 5}}
        assert long_prices.due(s, again - timedelta(seconds=1), LAST) == []
        assert long_prices.due(s, again, LAST) == ["SYNTH"]
        row.fetched_at = stamp - timedelta(days=1)  # The last attempt failed.
        row.details = {key: value for key, value in row.details.items() if key != "latest_session_retry"}
        assert long_prices.due(s, asked + timedelta(hours=6, seconds=-1), LAST) == []
        assert long_prices.due(s, asked + timedelta(hours=6), LAST) == ["SYNTH"]


def test_a_late_session_beside_accepted_gaps_is_retried_without_the_whole_range(security_id,
                                                                                monkeypatch):
    # Foreign indexes keep the gaps of their own holidays; their latest session, late every
    # evening, asked for their whole range three times a day.
    stamp = latest_retry_clock(monkeypatch)
    hole, before = "2026-10-05", date(2026, 10, 8)

    def answer(first=FIRST, last=LAST):
        return {**response(first), "records": [item for item in response(first)["records"]
                                               if item["date"] != hole and item["date"] <= str(last)]}

    with session() as s, s.begin():
        row = series(s, security_id)
        initial = target(row)
        initial.target["end_date"] = str(before)
        for _ in range(2):  # the second whole range confirms the gap
            long_prices.persist(s, initial, answer(last=before))
        assert row.details["accepted_missing_dates"] == [hole] and not row.needs_full
        generation, untouched = row.generation, bar_location(s, row)
        late = long_prices.persist(s, recent_window(row), answer(date(2026, 10, 1), before))
        assert late["latest_session_pending"] and not late.get("correction")
        assert not row.needs_full and row.generation == generation
        assert row.complete_through == before and row.details["missing_dates"] == [hole, str(LAST)]
        assert row.details["accepted_missing_dates"] == [hole]
        assert long_prices.due(s, stamp + timedelta(minutes=30), LAST) == ["SYNTH"]
        come = long_prices.persist(s, recent_window(row), answer(date(2026, 10, 1)))
        assert come["cached"] and not row.needs_full and row.generation == generation
        assert row.complete_through == LAST and bar_location(s, row) == untouched
        assert row.details["missing_dates"] == row.details["accepted_missing_dates"] == [hole]
        assert "latest_session_retry" not in row.details
        assert long_prices.current(row, stamp + timedelta(minutes=30), LAST)


@pytest.mark.parametrize("kind", ["FAILED", "PARTIAL"])
def test_real_failure_clears_short_retry_and_keeps_terminal_time_anchor(security_id, monkeypatch, kind):
    stamp = latest_retry_clock(monkeypatch)
    with session() as s, s.begin():
        row = seed_previous_session(s, security_id)
        data = response()
        data["records"].pop()
        long_prices.persist(s, target(row), data)
        batch, _ = _create(s, {"kind": "market_history", "request_id": "failed-latest", "tickers": ["SYNTH"],
            "long_prices": True, "start_date": str(FIRST), "end_date": str(LAST)}, trigger="automatic", policy_key="market")
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        long_prices.plan_scope(s, scope, batch, [1])
        job = s.get(Job, scope.checkpoint["job_id"])
        job.status, job.finished_at = kind, stamp + timedelta(minutes=10)
        job.result = {}
        monkeypatch.setattr(long_prices, "now", lambda: stamp + timedelta(minutes=20))
        long_prices.plan_scope(s, scope, batch, [1])
        assert "latest_session_retry" not in row.details
        assert row.attempted_at == job.finished_at
        assert long_prices.due(s, stamp + timedelta(minutes=40), LAST) == []
        monkeypatch.setattr(long_prices, "now", lambda: stamp + timedelta(hours=1))
        long_prices.plan_scope(s, scope, batch, [1])
        assert row.attempted_at == job.finished_at
        assert long_prices.due(s, job.finished_at + timedelta(hours=6), LAST) == ["SYNTH"]


def test_planning_expected_latest_partial_preserves_retry_and_stale_fence(security_id, monkeypatch):
    stamp = latest_retry_clock(monkeypatch)
    with session() as s, s.begin():
        row = seed_previous_session(s, security_id)
        batch, _ = _create(s, {"kind": "market_history", "request_id": "pending-latest", "tickers": ["SYNTH"],
            "long_prices": True, "start_date": str(FIRST), "end_date": str(LAST)}, trigger="automatic", policy_key="market")
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        long_prices.plan_scope(s, scope, batch, [1])
        job = s.get(Job, scope.checkpoint["job_id"])
        data = response(date.fromisoformat(job.target["start_date"]))
        data["records"].pop()
        job.result = long_prices.persist(s, job, data)
        job.status, job.finished_at = "PARTIAL", stamp + timedelta(seconds=1)
        long_prices.plan_scope(s, scope, batch, [1])
        assert row.attempted_at == stamp
        assert long_prices.due(s, stamp + timedelta(minutes=30), LAST) == ["SYNTH"]
        old_details = dict(row.details)
        row.generation += 1
        assert long_prices.persist(s, job, response())["superseded"]
        assert row.details == old_details


def test_previously_accepted_latest_gap_is_not_current(security_id, monkeypatch):
    stamp = latest_retry_clock(monkeypatch)
    with session() as s, s.begin():
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        # State left by the previous acceptance rule must still be eligible for repair.
        row.details = {**row.details, "missing_dates": [str(LAST)],
                       "accepted_missing_dates": [str(LAST)]}
        assert not long_prices.current(row, stamp, LAST)
        # It waits the retry delay after its last attempt, like a failed one.
        assert long_prices.due(s, stamp, LAST) == []
        retry = timedelta(seconds=long_prices.config()["retry_seconds"])
        assert long_prices.due(s, row.attempted_at + retry, LAST) == ["SYNTH"]


def stored_close(s, row, day):
    return s.scalar(select(LongPriceBar.close).where(LongPriceBar.cache_id == row.id,
                                                     LongPriceBar.session_date == day))


def bar_location(s, row):
    """The physical tuple of the first bar; an unchanged row keeps it."""
    from sqlalchemy import text
    return s.scalar(text("SELECT ctid::text FROM long_price_bar"
                         " WHERE cache_id=:id AND session_date='2026-10-01'"), {"id": row.id})


def recent_window(row):
    return target(row, full=False, first=date(2026, 10, 1))


def revised_response(days, *, first=date(2026, 10, 1)):
    data = response(first)
    data["actions_complete"] = True
    data["records"] = [bar(item["date"], close="101") if item["date"] in days else item
                       for item in data["records"]]
    return data


@pytest.mark.parametrize("initial_end,changed", [
    ("2026-10-09", ["2026-10-08", "2026-10-09"]),
    ("2026-10-08", ["2026-10-07", "2026-10-08"]),
    ("2026-10-07", ["2026-10-07"]),
])
def test_recent_price_revisions_update_only_changed_bars_without_full_fetch(security_id,
                                                                           initial_end, changed):
    with session() as s, s.begin():
        row = series(s, security_id)
        initial = target(row)
        initial.target["end_date"] = initial_end
        long_prices.persist(s, initial, response())
        generation = row.generation
        untouched = bar_location(s, row)
        result = long_prices.persist(s, recent_window(row), revised_response(changed))
        assert result["cached"] and not result.get("correction")
        assert result["revised_sessions"] == changed
        assert row.generation == generation and not row.needs_full and row.complete_through == LAST
        assert stored_close(s, row, date.fromisoformat(changed[0])) == 101
        assert bar_location(s, row) == untouched
        bars = select(func.count()).select_from(LongPriceBar).where(LongPriceBar.cache_id == row.id)
        assert s.scalar(bars) == len(calendar.sessions(FIRST, LAST))


def test_a_revision_beside_a_saved_dividend_updates_only_the_changed_bar(security_id):
    # Each of the ten sessions after an ex-date, the last bar's usual correction asked for the
    # whole range again.
    paid = {"2026-10-05": "0.4650000035762787"}
    with session() as s, s.begin():
        row = series(s, security_id)
        initial = target(row)
        initial.target["end_date"] = "2026-10-08"
        long_prices.persist(s, initial, with_dividends(response(), paid))
        generation, untouched = row.generation, bar_location(s, row)
        answer = with_dividends(revised_response(["2026-10-08"]), paid)
        result = long_prices.persist(s, recent_window(row), answer)
        assert result["revised_sessions"] == ["2026-10-08"] and not result.get("correction")
        assert row.generation == generation and not row.needs_full and row.complete_through == LAST
        assert stored_close(s, row, date(2026, 10, 8)) == 101
        assert stored_dividend(s, row, date(2026, 10, 5)) == Decimal("0.465000003576")
        assert bar_location(s, row) == untouched


@pytest.mark.parametrize("reason", [
    "older", "offline", "new_dividend", "known_dividend", "changed_dividend", "new_split",
    "known_split", "unknown_actions", "unknown_dividend", "invalid_action", "invalid_known_action", "gap",
])
def test_older_or_action_affected_price_revisions_still_require_full_history(security_id, reason):
    with session() as s, s.begin():
        row = series(s, security_id)
        initial = target(row)
        if reason == "offline":
            initial.target["end_date"] = "2026-10-02"
        data = response()
        if reason.startswith("known_"):
            data["records"][-1]["dividends" if reason.endswith("dividend") else "splits"] = "1"
        if reason == "invalid_known_action":
            data["records"][-1]["dividends"] = "1"
        if reason == "changed_dividend":
            with_dividends(data, {"2026-10-05": "1"})
        long_prices.persist(s, initial, data)
        changed = [{"older": "2026-10-07", "offline": "2026-10-02"}.get(reason, "2026-10-09")]
        update = revised_response(changed)
        if reason == "changed_dividend":
            with_dividends(update, {"2026-10-05": "1.1"})
        if reason.startswith("new_"):
            update["records"][-1]["dividends" if reason.endswith("dividend") else "splits"] = "1"
        if reason == "unknown_actions":
            update.pop("actions_complete")
        if reason == "unknown_dividend":
            update["records"][-1]["dividends"] = None
        if reason in {"invalid_action", "invalid_known_action"}:
            update = revised_response(["2026-10-08"])
            changed = ["2026-10-08"]
            update["records"][-1]["open"] = None
            if reason == "invalid_action":
                update["records"][-1]["dividends"] = "1"
        if reason == "gap":
            update["records"][0]["open"] = None
            drop_bar(s, row, date(2026, 10, 1))
        generation = row.generation
        result = long_prices.persist(s, recent_window(row), update)
        assert result.get("correction") and row.needs_full and row.generation == generation + 1
        assert stored_close(s, row, date.fromisoformat(changed[0])) == 100


def stored_dividend(s, row, day):
    return s.scalar(select(LongPriceBar.dividends).where(LongPriceBar.cache_id == row.id,
                                                         LongPriceBar.session_date == day))


def with_dividends(data, amounts):
    for item in data["records"]:
        if item["date"] in amounts:
            item["dividends"] = amounts[item["date"]]
    return data


@pytest.mark.parametrize("full", [True, False])
def test_a_later_response_without_a_saved_dividend_keeps_it_on_unchanged_bars(security_id, full):
    with session() as s, s.begin():
        row = series(s, security_id)
        saved = {"2026-10-02": "0.5", "2026-10-05": "0.5", "2026-10-06": "0.5", "2026-10-07": "0.5"}
        long_prices.persist(s, target(row), with_dividends(response(), saved))
        generation = row.generation
        first = FIRST if full else date(2026, 10, 1)
        later = with_dividends(response(first), {"2026-10-05": "0.6", "2026-10-07": None})
        if full:
            # A split or other adjustment changes the bar's prices: its answer is taken as it is.
            later["records"] = [bar(item["date"], close="100.01") if item["date"] == "2026-10-06"
                                else item for item in later["records"]]
        else:
            # An older price revision in a recent window asks for the whole range instead.
            with_dividends(later, {"2026-10-06": "0.5"})
        result = long_prices.persist(s, target(row, full=full, first=first), later)
        assert result["cached"] and not result.get("correction") and row.generation == generation
        # Left out (zero) or unknown on unchanged bars: kept; a new amount replaces the old.
        assert result["kept_dividends"] == ["2026-10-02", "2026-10-07"]
        assert stored_dividend(s, row, date(2026, 10, 2)) == Decimal("0.5")
        assert stored_dividend(s, row, date(2026, 10, 7)) == Decimal("0.5")
        assert stored_dividend(s, row, date(2026, 10, 5)) == Decimal("0.6")
        assert stored_dividend(s, row, date(2026, 10, 6)) == (0 if full else Decimal("0.5"))
        again = long_prices.persist(s, target(row, full=full, first=first), later)
        assert again["kept_dividends"] == ["2026-10-02", "2026-10-07"]


def test_recent_revision_preserves_volume_changes_and_latest_session_retry(security_id):
    with session() as s, s.begin():
        row = seed_previous_session(s, security_id)
        data = revised_response(["2026-10-08"])
        data["records"].pop()
        data["records"][0]["volume"] = "20"
        generation = row.generation
        result = long_prices.persist(s, recent_window(row), data)
        assert result["latest_session_pending"] and not result["cached"] and not row.needs_full
        assert row.generation == generation and row.complete_through == date(2026, 10, 8)
        volume = select(LongPriceBar.volume).where(LongPriceBar.cache_id == row.id,
                                                   LongPriceBar.session_date == date(2026, 10, 1))
        assert s.scalar(volume) == 20
        repaired = revised_response(["2026-10-08"])
        assert long_prices.persist(s, recent_window(row), repaired)["cached"]
        assert row.generation == generation and "latest_session_retry" not in row.details


def test_recent_revision_finishes_the_shared_job_under_its_lease(security_id):
    from iirp.jobs.queue import fenced
    with session() as s, s.begin():
        defaults(s)
        row = seed_previous_session(s, security_id)
        request = {"kind": "market_history", "request_id": "recent-revision", "tickers": ["SYNTH"],
                   "long_prices": True, "start_date": str(FIRST), "end_date": str(LAST)}
        batch, _ = _create(s, request, trigger="automatic", policy_key="market")
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        long_prices.plan_scope(s, scope, batch, [1])
        batch_id, scope_id, generation = batch.id, scope.id, row.generation
    job = claim({"market_long_history"})
    assert job is not None and not job.target["full"]
    def write(s, current):
        first = date.fromisoformat(current.target["start_date"])
        revised = revised_response(["2026-10-08"], first=first)
        current.result = long_prices.persist(s, current, revised)
    assert fenced(job, business_write=write, status="SUCCEEDED", done=1)
    with session() as s, s.begin():
        scope, batch = s.get(RequestScope, scope_id), s.get(Batch, batch_id)
        long_prices.plan_scope(s, scope, batch, [1])
        assert scope.status == "READY"
        row = s.scalar(select(LongPriceSeries).where(LongPriceSeries.security_id == security_id))
        assert row.generation == generation and not row.needs_full
        jobs = select(func.count()).select_from(Job).where(Job.kind == "market_long_history")
        assert s.scalar(jobs) == 1



def test_invalid_latest_response_does_not_move_the_recent_revision_window_back(security_id):
    with session() as s, s.begin():
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        data = revised_response(["2026-10-07"])
        data["records"][-1]["open"] = None
        generation = row.generation
        result = long_prices.persist(s, recent_window(row), data)
        assert result.get("correction") and row.needs_full and row.generation == generation + 1


@pytest.mark.parametrize("kind", ["monthly", "interval", "earnings", "custom", "insider"])
def test_latest_retry_grace_follows_a_saved_copy_until_evening_cutoff(
        security_id, monkeypatch, kind):
    import json

    from iirp.analysis import freshness, requests
    from iirp.analysis import insider_windows as windows
    from iirp.events import service
    from iirp.jobs import planner
    from iirp.market import cache as prices
    from iirp.models import AnalysisRequest

    from tests.analysis.test_performance_pipeline import finish_compute, params
    from tests.clock import set_clock

    stamp = [datetime(2026, 10, 9, 18, 30, tzinfo=calendar.ET)]
    set_clock(monkeypatch, lambda: stamp[0])
    for module in (prices, windows, freshness, service, long_prices):
        monkeypatch.setattr(module, "now", lambda: stamp[0])
    with session() as s, s.begin():
        row = series(s, security_id)
        first, previous = date(2024, 1, 1), date(2026, 10, 8)
        row.retain_from = first
        old = SimpleNamespace(target={**target(row, first=first).target,
                                      "end_date": str(previous)})
        long_prices.persist(s, old, {"records": [
            bar(str(day)) for day in calendar.sessions(first, previous)]})
        row.details = {**row.details, "latest_session_retry": {
            "date": str(LAST), "attempts": 2}}
        copy_id = long_prices.materialize(s, row).id
    # Reopen the session: retry evidence belongs to the series, not the copy.
    with session() as s:
        copy = s.get(PriceCache, copy_id)
        assert "latest_session_retry" not in copy.details
        assert prices.covers(copy, first, LAST)

    def analyze():
        if kind in {"monthly", "interval"}:
            return requests.create_analysis(params(kind=kind, tickers=["SYNTH"],
                current_year=2026, benchmark=None, sector_benchmark=None))["id"]
        event = {"ticker": "SYNTH", "date": str(LAST), "session": "before_open",
                 "name": "Synthetic event"}
        created = service.create_set({"kind": kind, "text": json.dumps({"events": [event]}),
            "request_id": f"retry-{kind}-{stamp[0].hour}", "analyze": True, "n": 1,
            "benchmark": None, "sector_benchmark": None})
        return created["analysis"]["analysis_id"]

    items = [{"ticker": "SYNTH", "date": str(LAST)}]
    if kind == "insider":
        with session() as s, s.begin():
            view = windows.trade_windows(s, items, 1, today=LAST)
            assert view["items"][0]["before"]["status"] == "daily_update_pending"
            assert windows.request_trade_prices(s, items, 1)["requested"] == []
    else:
        identifier = analyze()
        planner.plan_tick()
        if kind in {"monthly", "interval"}:
            finish_compute()
        with session() as s:
            request = s.get(AnalysisRequest, identifier)
            assert request.params["cutoff_date"] == str(previous)
    with session() as s:
        assert not s.scalar(select(Job.id).where(Job.kind == "market_history"))
        assert s.get(PriceCache, copy_id) is not None
    stamp[0] = stamp[0].replace(hour=20, minute=5)
    with session() as s:
        assert not prices.covers(s.get(PriceCache, copy_id), first, LAST)
    if kind == "insider":
        with session() as s, s.begin():
            assert windows.request_trade_prices(s, items, 1)["requested"] == ["SYNTH"]
    else:
        analyze()
    planner.plan_tick()
    with session() as s:
        assert s.scalar(select(Job.id).where(Job.kind == "market_history"))


@pytest.mark.parametrize("through", [date(2026, 10, 8), LAST])
def test_materialize_replaces_only_a_cache_missing_the_local_span(security_id, through):
    from iirp.market.cache import persist_prices

    with session() as s, s.begin():
        row = series(s, security_id)
        long_prices.persist(s, target(row), response())
        buffered = SimpleNamespace(target={"security_id": security_id,
            "start_date": "2026-07-01", "end_date": str(through)})
        persist_prices(s, buffered, {"records": [
            bar(str(day)) for day in calendar.sessions(date(2026, 7, 1), through)]})
        cached = s.scalar(select(PriceCache).where(PriceCache.security_id == security_id))
        # Saved when its last session was the latest completed one.
        cached.complete_through = through
        original_id = cached.id
        copy = long_prices.materialize(s, row)
        if through == LAST:
            # The wider cache covers every local session; keep its extra history.
            assert copy.id == original_id and copy.provider == "yfinance"
        else:
            assert copy.id != original_id and copy.provider == "local_long_prices"
            assert copy.complete_through == LAST


def test_a_copy_keeps_a_large_move_of_the_series(security_id):
    """Advance Auto Parts rose 57% on its 2025-05-22 report: that day is the reaction."""
    from iirp.analysis.event_windows import analyze_events
    from iirp.market.cache import price_bars

    days = calendar.sessions(date(2026, 9, 1), LAST)
    report = days[-5]
    with session() as s, s.begin():
        s.get(Security, security_id).instrument = "EQUITY"
        row = series(s, security_id)
        long_prices.persist(s, target(row), {"provider": "synthetic", "records": [
            bar(str(day), "157" if day >= report else "100") for day in days]})
        copy = long_prices.materialize(s, row)
        saved = price_bars(s, security_id, row.id)[0]
        bars = price_bars(s, security_id, copy.id)[0]
        assert copy.details["invalid_dates"] == []
    assert [(item["date"], item["close"], item["status"]) for item in bars] == [
        (item["date"], item["close"], "VALID") for item in saved if item["date"] >= bars[0]["date"]]
    study = analyze_events([{"ticker": "SYNTH", "date": str(report), "session": "during", "name": "report"}],
                           bars, n=2, cutoff=LAST)
    assert abs(float(study["rows"][0]["windows"]["reaction"]["value"]) - 0.57) < 1e-9


def saved_range_matches_the_bars(s):
    """The status and the sector first sessions equal what reading every bar gives."""
    from iirp.analysis.sectors import _first_dates

    every = s.execute(select(func.count(), func.min(LongPriceBar.session_date),
                             func.max(LongPriceBar.session_date))).one()
    state = long_prices.status(s)
    assert (state["bars"], state["start_date"], state["end_date"]) == tuple(every)
    ids = list(s.scalars(select(LongPriceSeries.id)))
    firsts = dict(s.execute(select(LongPriceBar.cache_id, func.min(LongPriceBar.session_date))
        .where(LongPriceBar.cache_id.in_(ids), LongPriceBar.status == "VALID")
        .group_by(LongPriceBar.cache_id)).all())
    assert _first_dates(s, ids) == firsts


def test_saved_bar_range_follows_every_write_of_the_bars(security_id):
    with session() as s, s.begin():
        row = series(s, security_id)
        fund = Security(symbol="OTHER", name="Other fixture security", instrument="ETF",
                        currency="USD", exchange="NYQ", calendar="XNYS", status="VERIFIED",
                        metadata_json={"sector": None})
        s.add(fund)
        s.flush()
        other = LongPriceSeries(symbol="OTHER", security_id=fund.id, retain_from=FIRST)
        saved_range_matches_the_bars(s)  # nothing saved yet
        long_prices.persist(s, target(row, first=date(2026, 9, 1)), response(date(2026, 9, 1)))
        assert row.details["first_bar"] == "2026-09-01" and row.details["last_bar"] == str(LAST)
        saved_range_matches_the_bars(s)
        # A whole-range answer reaching further back, then a recent window.
        long_prices.persist(s, target(row), response())
        long_prices.persist(s, target(row, full=False, first=date(2026, 10, 1)),
                            response(date(2026, 10, 1)))
        saved_range_matches_the_bars(s)
        long_prices.trim(s, row, date(2026, 9, 15))
        assert row.details["first_bar"] == "2026-09-15"
        saved_range_matches_the_bars(s)
        # A series saved before the range was kept is read from its bars.
        s.add(other)
        s.flush()
        long_prices.persist(s, target(other), response())
        other.details = {key: value for key, value in other.details.items()
                         if key not in ("first_bar", "last_bar")}
        saved_range_matches_the_bars(s)
        long_prices.manage(s, "quarter")
        saved_range_matches_the_bars(s)
        long_prices.manage(s, "all")
        assert row.details["records"] == 0 and row.details["first_bar"] is None
        saved_range_matches_the_bars(s)


def several(s, count=5, first=date(2025, 12, 1)):
    """``count`` index members' series with bars from ``first`` on; their ids in id order."""
    rows = []
    for index in range(count):
        security = Security(symbol=f"M{index}", name="Member", instrument="EQUITY", currency="USD",
                            exchange="NYQ", calendar="XNYS", status="VERIFIED", metadata_json={})
        s.add(security)
        s.flush()
        row = LongPriceSeries(symbol=security.symbol, security_id=security.id, retain_from=first)
        s.add(row)
        s.flush()
        long_prices.persist(s, target(row, first=first), response(first))
        rows.append(row.id)
    return sorted(rows)


def before(s, day):
    """The series still holding a bar before ``day``."""
    return set(s.scalars(select(LongPriceBar.cache_id).where(LongPriceBar.session_date < day)
                         .distinct()))


def test_a_new_year_trims_a_few_series_a_round(monkeypatch):
    monkeypatch.setattr(long_prices, "TURN_SECONDS", 0.0)
    first = date(2026, 1, 1)
    with session() as s, s.begin():
        defaults(s)
        listed(s, STAMP, sp500=[f"M{index}" for index in range(5)])
        ids = several(s)
    monkeypatch.setattr(long_prices, "history_start", lambda at=None: first)
    left = []
    for _ in range(6):
        with session() as s, s.begin():
            reconcile_alone(s, monkeypatch)
        with session() as s:
            left.append(len(before(s, first)))
            rows = s.scalars(select(LongPriceSeries).where(LongPriceSeries.id.in_(ids))).all()
            # A series keeps its old start with its old bars until its own turn.
            assert {row.id for row in rows if row.retain_from < first} == before(s, first)
            assert not any(row.needs_full for row in rows)
    assert left == [4, 3, 2, 1, 0, 0]


@pytest.mark.parametrize("action", ["quarter", "refill"])
def test_a_deletion_goes_on_from_where_it_stopped(monkeypatch, action):
    from iirp.jobs.handlers import execute_business

    monkeypatch.setattr(long_prices, "TURN_SECONDS", 0.0)
    cutoff = STAMP.date() - relativedelta(months=3)
    with session() as s, s.begin():
        defaults(s)
        ids = several(s)
        generations = dict(s.execute(select(LongPriceSeries.id, LongPriceSeries.generation)).all())
        job_id = long_prices.enqueue_manage(s, action)
    done = []
    execute_business(claim({"market_long_manage"}), stopping=lambda: len(done) == 3 or done.append(1))
    with session() as s, s.begin():
        job = s.get(Job, job_id)
        assert job.status == "RUNNING" and job.checkpoint["manage"]["after"] == ids[1]
        assert before(s, cutoff) == (set(ids[2:]) if action == "quarter" else set(ids))
        job.status, job.lease_token, job.lease_until = "QUEUED", None, None  # The worker restarted.
    execute_business(claim({"market_long_manage"}))
    with session() as s:
        job = s.get(Job, job_id)
        assert job.status == "SUCCEEDED" and job.result["series"] == 5
        rows = s.scalars(select(LongPriceSeries)).all()
        # Each series was changed once.
        assert {row.id: row.generation - 1 for row in rows} == generations
        assert before(s, cutoff) == (set() if action == "quarter" else set(ids))
        assert {row.needs_full for row in rows} == {action == "refill"}


def test_a_cancelled_deletion_is_finished_by_the_schedule(monkeypatch):
    monkeypatch.setattr(long_prices, "TURN_SECONDS", 0.0)
    with session() as s, s.begin():
        defaults(s)
        listed(s, STAMP, sp500=[f"M{index}" for index in range(5)])
        several(s)
        assert not long_prices.manage(s, "quarter", seconds=0.0).get("done")
    cutoff = STAMP.date() - relativedelta(months=3)
    for expected in (3, 2, 1, 0):
        with session() as s, s.begin():
            reconcile_alone(s, monkeypatch)
        with session() as s:
            assert len(before(s, cutoff)) == expected
