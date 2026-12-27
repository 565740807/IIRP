"""Past index membership from the public dataset, and the idle first download of past members."""
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

import pytest
from iirp.db import session
from iirp.jobs.batches import defaults
from iirp.market import long_prices, membership, membership_history
from iirp.messages import UserError, msg
from iirp.models import CollectionStrategy, Job, LongPriceBar, LongPriceSeries, Security
from sqlalchemy import func, select, update

from tests.market.test_long_prices import listed, no_etfs
from tests.market.test_market_lifecycle import (  # noqa: F401
    clean_market,
    market_database,
)

SAVED = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
# A trading day at noon and at 21:00 US Eastern.
BUSY = datetime(2026, 10, 27, 16, tzinfo=timezone.utc)
IDLE = datetime(2026, 10, 28, 1, tzinfo=timezone.utc)


def span(ticker, joined, removed=None):
    return {"ticker": ticker, "joined_on": joined, "removed_on": removed}


SPANS = [
    span("AAA", "2010-01-04"),                  # a member throughout
    span("OLD", "2012-01-03", "2020-03-02"),    # left before recording began
    span("GONE", "2017-01-03"),                 # gone by the first saved list
    span("LATE", "2026-10-26"),                 # joined after recording began
]


def test_spans_before_recording_join_the_observed_intervals():
    with session() as s, s.begin():
        listed(s, SAVED, sp500=["AAA", "NEW"])
        result = membership_history.persist(s, "sp500", SPANS)
        assert result == {"imported": 2, "extended": 1, "unmatched": ["NEW"]}
        assert membership.known_from(s, "sp500") == membership_history.START
        assert membership.members(s, "sp500", date(2015, 12, 31)) is None
        assert membership.members(s, "sp500", date(2019, 1, 2)) == {"AAA", "OLD", "GONE"}
        assert membership.members(s, "sp500", date(2026, 10, 23)) == {"AAA", "GONE"}
        assert membership.members(s, "sp500", SAVED.date()) == {"AAA", "NEW"}
        spans = [(row["joined_on"], row["removed_on"], row["source"])
                 for row in membership.intervals(s, ticker="AAA")]
        assert spans == [(date(2010, 1, 4), None, "imported")]
        assert membership.left(s) == {"OLD": date(2020, 3, 2), "GONE": SAVED.date()}
        # Imported once: membership is known from the start now.
        assert membership_history.needed(s) == []
        assert membership_history.persist(s, "sp500", SPANS) == {"imported": 0}


def test_past_members_get_series_kept_as_former_members(monkeypatch):
    no_etfs(monkeypatch)
    with session() as s, s.begin():
        defaults(s)
        listed(s, SAVED, sp500=["AAA"], nasdaq100=["NDX"])
        membership_history.persist(s, "sp500", SPANS)
        long_prices.reconcile(s)
        rows = {row.symbol: row for row in s.scalars(select(LongPriceSeries))}
        assert {symbol for symbol, row in rows.items() if row.details.get(long_prices.FORMER)} \
            == {"OLD", "GONE"}
        assert all(rows[symbol].active and rows[symbol].needs_full for symbol in ("OLD", "GONE"))


def rows_csv(count, extra=""):
    lines = ["﻿symbol,name,opt-in,opt-out"]
    lines += [f"T{number},Name,2010-01-04," for number in range(count)]
    return "\n".join(lines) + extra


def test_parse_keeps_spans_ending_after_the_start_and_rejects_bad_rows():
    spans = membership_history.parse("sp500", rows_csv(100, "\nBRK.B,B,2000-01-03,2015-06-01"
                                                            "\nGAS,G,2017-12-12,2017-12-12"
                                                            "\nX.Y,Y,2000-01-03,2016-06-01"))
    assert len(spans) == 101 and spans[-1] == span("X-Y", "2000-01-03", "2016-06-01")
    for bad in (rows_csv(99), rows_csv(100, "\nBAD,B,2020-01-02,2019-01-02"),
                rows_csv(100, "\nBAD,B,soon,"), "symbol,start\nA,2010-01-04"):
        with pytest.raises(UserError):
            membership_history.parse("sp500", bad)


def test_fetch_keeps_both_files_as_sources(monkeypatch):
    import iirp.source_requests as source_requests

    @contextmanager
    def client(*args, **kwargs):
        yield None

    monkeypatch.setattr(source_requests, "client", client)
    files = {membership_history.FILES["nasdaq100"]: rows_csv(100).encode(),
             membership_history.EVENTS: b"event_date,event_type\n"}
    monkeypatch.setattr(membership_history, "_download", lambda _client, path: files[path])
    result = membership_history.fetch("nasdaq100")
    assert len(result["spans"]) == 100 and result["commit"] == membership_history.COMMIT
    assert [item["url"] for item in result["source_documents"]] == [
        membership_history.BASE + path for path in files]
    monkeypatch.setattr(membership_history, "_download", lambda _client, path: b"nope")
    assert membership_history.fetch("nasdaq100")["error"]


def test_the_import_is_queued_once_per_index():
    with session() as s, s.begin():
        listed(s, SAVED, sp500=["AAA"], nasdaq100=["NDX"])
        membership_history.enqueue(s)
        membership_history.enqueue(s)
        jobs = s.scalars(select(Job).where(Job.kind == "index_constituents")).all()
        assert sorted(job.target["index_name"] for job in jobs) == ["nasdaq100", "sp500"]
        assert all(job.target["history"] for job in jobs)


def former(s, symbol):
    security = Security(symbol=symbol, name=symbol, instrument="EQUITY", currency="USD",
                        exchange="NYQ", calendar="XNYS", status="VERIFIED")
    s.add(security)
    s.flush()
    row = LongPriceSeries(symbol=symbol, security_id=security.id, retain_from=date(2016, 1, 1),
                          details={long_prices.FORMER: True})
    s.add(row)
    s.flush()
    return row


def test_a_past_member_is_first_downloaded_while_idle_and_paced_when_gone(monkeypatch):
    settings = {**long_prices.config(), "former_backfill_per_round": 1}
    monkeypatch.setattr(long_prices, "config", lambda: settings)
    last = date(2026, 10, 27)
    with session() as s, s.begin():
        defaults(s)
        s.get(CollectionStrategy, "market").enabled = True
        first, second = former(s, "OLD"), former(s, "GONE")
        assert long_prices.idle(IDLE) and not long_prices.idle(BUSY)
        assert long_prices.idle(datetime(2026, 10, 31, 16, tzinfo=timezone.utc))
        assert long_prices.due(s, BUSY, last) == []
        assert long_prices.due(s, IDLE, last) == ["GONE"]
        assert long_prices.due(s, BUSY, last, daily=False) == []
        # Yahoo has no prices: no request for the configured days.
        second.attempted_at = IDLE
        long_prices.mark_unavailable(second, msg("market.empty_response"))
        assert second.details[long_prices.UNAVAILABLE] and long_prices.due(s, IDLE, last) == ["OLD"]
        later = IDLE + timedelta(days=settings["unavailable_retry_days"])
        assert long_prices.due(s, later, last) == ["GONE"]
        # A failure that is not the source's answer is retried as usual.
        long_prices.mark_unavailable(first, msg("source.no_result"))
        assert long_prices.UNAVAILABLE not in first.details
        # Waiting on the source is not counted as backfilling; OLD still is.
        assert long_prices.status(s)["status"] == "backfilling"
        long_prices.mark_unavailable(first, msg("market.identity_fields_missing"))
        assert long_prices.status(s)["status"] == "ready"


def test_a_past_members_first_download_takes_its_turn_on_the_idle_window_lease(monkeypatch):
    from iirp.jobs import idle as window
    from iirp.models import Batch

    found = {spec.key: spec for spec in (window.IdleParticipant("other", 10),
                                         window.IdleParticipant(long_prices.IDLE_KEY, 80))}
    monkeypatch.setattr(window, "participants", lambda: found)
    monkeypatch.setattr(window, "pressured", lambda s: None)
    monkeypatch.setattr(long_prices, "idle", lambda stamp: True)
    monkeypatch.setattr(long_prices, "_idle_asked", [0.0, False])
    with session() as s, s.begin():
        defaults(s)
        s.get(CollectionStrategy, "market").enabled = True
        former(s, "OLD")
        assert window.claim(s, "other").token
    with session() as s, s.begin():
        long_prices.schedule(s)
        # The other daily series still go ahead; the first download waits for the lease.
        assert all("OLD" not in tickers for tickers in s.scalars(select(Batch.params["tickers"])))
        assert window.reason(s, long_prices.IDLE_KEY) == "lease_held"
        s.execute(update(Batch).values(status="SUCCEEDED"))
        window.release(s, "other")
    monkeypatch.setattr(long_prices, "_idle_asked", [0.0, False])
    with session() as s, s.begin():
        long_prices.schedule(s)
        assert "OLD" in long_prices.active_batch(s).params["tickers"]
        assert window.status(s)["holder"] == long_prices.IDLE_KEY


END = date(2026, 10, 23)


def fetch(s, row, start, first, end=END, full=True, halted=None):
    """One fetch of ``row`` asked from ``start`` that Yahoo answers from ``first``
    (without bars from the ``halted`` first to last day)."""
    from types import SimpleNamespace

    from tests.market.test_market_lifecycle import bar
    target = {"series_id": row.id, "security_id": row.security_id, "generation": row.generation,
              "start_date": str(start), "end_date": str(end), "full": full}
    records = [bar(str(day)) for day in long_prices.sessions(first, end)
               if not (halted and halted[0] <= day <= halted[1])]
    return long_prices.persist(s, SimpleNamespace(target=target),
                               {"provider": "synthetic", "records": records})


def imported(s, monkeypatch, watched=()):
    """The SPANS past members with series, their securities verified."""
    from iirp.models import WatchlistItem
    no_etfs(monkeypatch)
    listed(s, SAVED, sp500=["AAA"], nasdaq100=["NDX"])
    membership_history.persist(s, "sp500", SPANS)
    s.add_all(WatchlistItem(ticker=ticker) for ticker in watched)
    s.flush()
    long_prices.reconcile(s)
    rows = {row.symbol: row for row in s.scalars(select(LongPriceSeries))}
    for row in rows.values():
        security = s.get(Security, row.security_id)
        security.status, security.calendar, security.currency = "VERIFIED", "XNYS", "USD"
    return rows


def reason(result):
    from iirp.messages import decode
    return (decode(result.get("reason")) or {}).get("code")


def test_a_reused_ticker_is_not_saved_for_the_past_member(monkeypatch):
    from iirp.market.classification import classify
    with session() as s, s.begin():
        rows = imported(s, monkeypatch)
        old, gone = rows["OLD"], rows["GONE"]
        # OLD left on 2020-03-02; a code whose prices start after that is someone else.
        result = fetch(s, old, date(2016, 1, 4), date(2021, 1, 4))
        assert reason(result) == "long_prices.ticker_reused"
        assert result["records"] == 0 and old.complete_through is None
        long_prices.mark_unavailable(old, result["reason"])
        assert old.details[long_prices.UNAVAILABLE] and old.details[long_prices.REUSED]
        # Prices from before the last removal are the past member's own.
        assert fetch(s, gone, date(2016, 1, 4), date(2020, 2, 3))["records"] > 0
        assert gone.complete_through == END and long_prices.REUSED not in gone.details
        # The later company never left an index.
        assert classify(s, "OLD")["removed_on"] is None
        assert classify(s, "GONE")["removed_on"] == SAVED.date()
        assert [item["symbol"] for item in long_prices.status(s)["removed"]] == ["GONE"]


def test_a_past_member_asked_from_after_its_removal_is_saved(monkeypatch):
    from iirp.models import Preferences
    with session() as s, s.begin():
        # Older prices were deleted: the kept range starts after OLD left (2020-03-02).
        s.merge(Preferences(id=1, values={"long_prices": {"retain_from": "2021-01-04"}}))
        old = imported(s, monkeypatch)["OLD"]
        assert old.retain_from == date(2021, 1, 4)
        result = fetch(s, old, old.retain_from, old.retain_from)
        assert result["records"] > 0 and old.complete_through == END
        long_prices.mark_unavailable(old, result.get("reason"))
        assert not {long_prices.UNAVAILABLE, long_prices.REUSED} & old.details.keys()


def test_a_watched_reused_code_is_saved_at_first_download(monkeypatch):
    from iirp.market.classification import classify
    from iirp.models import WatchlistItem
    with session() as s, s.begin():
        old = imported(s, monkeypatch, watched=["OLD"])["OLD"]
        assert long_prices.held(old.details) == {long_prices.WATCHED: True}
        # The watchlist wants the code's company, whoever held it before.
        assert fetch(s, old, date(2016, 1, 4), date(2021, 1, 4))["records"] > 0
        assert old.complete_through == END and old.details[long_prices.REUSED]
        assert classify(s, "OLD")["removed_on"] is None
        # Its whole range is still the later company's.
        assert fetch(s, old, date(2016, 1, 4), date(2021, 1, 4))["records"] > 0
        assert old.details[long_prices.REUSED]
        # Off the watchlist it is a past member again, its prices and mark kept.
        s.delete(s.scalar(select(WatchlistItem).where(WatchlistItem.ticker == "OLD")))
        s.flush()
        long_prices.reconcile(s)
        assert old.active and old.details[long_prices.FORMER] and old.details[long_prices.REUSED]


def test_a_past_member_watched_during_the_day_is_queued_at_once(monkeypatch):
    from iirp.models import WatchlistItem
    last = date(2026, 10, 27)
    with session() as s, s.begin():
        defaults(s)
        s.get(CollectionStrategy, "market").enabled = True
        rows = imported(s, monkeypatch)
        old = rows["OLD"]
        old.attempted_at = BUSY - timedelta(days=1)
        long_prices.mark_unavailable(old, msg("market.empty_response"))
        due = long_prices.due(s, BUSY, last)
        assert "OLD" not in due and "GONE" not in due
        s.add(WatchlistItem(ticker="OLD"))
        s.flush()
        long_prices.reconcile(s)
        assert long_prices.held(old.details) == {long_prices.WATCHED: True}
        assert long_prices.UNAVAILABLE not in old.details
        due = long_prices.due(s, BUSY, last)
        assert "OLD" in due and "GONE" not in due


def test_saved_prices_are_not_replaced_by_a_later_company():
    with session() as s, s.begin():
        row = former(s, "KEPT")
        kept = date(2022, 12, 30)
        assert fetch(s, row, date(2016, 1, 4), date(2016, 1, 4), end=kept)["records"] > 0
        bars = row.details["records"]

        def unchanged():
            return s.execute(select(func.count(), func.max(LongPriceBar.session_date))
                             .where(LongPriceBar.cache_id == row.id)).one() == (bars, kept)

        # The code answers only from 2025 on. Asked for the sessions since the last bar,
        # the whole range is asked for next; that answer is refused.
        generation = row.generation
        result = fetch(s, row, date(2022, 11, 1), date(2025, 1, 2), full=False)
        assert result == {"cached": True, "records": 0, "correction": True}
        assert row.needs_full and row.generation == generation + 1
        assert unchanged() and long_prices.REUSED not in row.details
        result = fetch(s, row, date(2016, 1, 4), date(2025, 1, 2))
        assert reason(result) == "long_prices.ticker_reused" and result["records"] == 0
        assert unchanged() and row.complete_through == kept and row.details[long_prices.REUSED]
        long_prices.mark_unavailable(row, result["reason"])
        assert row.details[long_prices.UNAVAILABLE]
        # The same company answering from about its first saved bar replaces them.
        assert fetch(s, row, date(2016, 1, 4), date(2016, 1, 5))["records"] > 0
        assert row.complete_through == END
        assert not {long_prices.UNAVAILABLE, long_prices.REUSED} & row.details.keys()


def answer(s, row, days, end=END):
    """A whole-range fetch of ``row`` that Yahoo answers with bars on ``days`` only."""
    from types import SimpleNamespace

    from tests.market.test_market_lifecycle import bar
    target = {"series_id": row.id, "security_id": row.security_id, "generation": row.generation,
              "start_date": str(row.retain_from), "end_date": str(end), "full": True}
    return long_prices.persist(s, SimpleNamespace(target=target), {
        "provider": "synthetic", "records": [bar(str(day)) for day in days]})


# GONE's last bar, a week before it left its index (SAVED).
STOPPED = date(2026, 10, 16)


def saved_through(s, row, last):
    assert fetch(s, row, date(2016, 1, 4), date(2016, 1, 4), end=last)["records"] > 0
    return s.execute(select(func.count(), func.max(LongPriceBar.session_date))
                     .where(LongPriceBar.cache_id == row.id)).one()


@pytest.mark.parametrize("marked", [False, True])
def test_a_past_members_own_last_bar_is_not_a_reused_code(monkeypatch, marked):
    from iirp.market.classification import classify
    with session() as s, s.begin():
        gone = imported(s, monkeypatch)["GONE"]
        bars = saved_through(s, gone, STOPPED)
        if marked:
            # Marked by an earlier answer of the same kind.
            gone.details = {**gone.details, long_prices.REUSED: "2026-10-23"}
        # Delisted, Yahoo answers the whole range with the last bar only: the member's own,
        # as it is not after the day GONE left its index.
        result = answer(s, gone, [STOPPED])
        assert reason(result) == "long_prices.history_truncated"
        assert not {long_prices.REUSED, long_prices.REUSED_LAST} & gone.details.keys()
        assert s.execute(select(func.count(), func.max(LongPriceBar.session_date))
                         .where(LongPriceBar.cache_id == gone.id)).one() == bars
        # It waits as a past member Yahoo has no prices for, and is shown as having left.
        assert gone.details[long_prices.UNAVAILABLE]
        assert long_prices.unavailable(gone, gone.attempted_at + timedelta(days=1))
        assert classify(s, "GONE")["removed_on"] == SAVED.date()
        assert "GONE" in [item["symbol"] for item in long_prices.status(s)["removed"]]


@pytest.mark.parametrize("days", [[date(2025, 1, 2)], long_prices.sessions(date(2025, 1, 2), END)])
def test_a_later_company_answering_a_past_members_code_is_still_reused(monkeypatch, days):
    with session() as s, s.begin():
        old = imported(s, monkeypatch)["OLD"]
        bars = saved_through(s, old, date(2020, 2, 28))
        # OLD left on 2020-03-02: bars after that are a later holder's, one bar or many.
        result = answer(s, old, days)
        assert reason(result) == "long_prices.ticker_reused" and result["records"] == 0
        assert old.details[long_prices.REUSED] and old.details[long_prices.REUSED_LAST] == str(
            days[-1])
        assert s.execute(select(func.count(), func.max(LongPriceBar.session_date))
                         .where(LongPriceBar.cache_id == old.id)).one() == bars
        # Its answer is known: the saved bars ending before the removal do not clear the mark.
        long_prices.reconcile(s)
        assert old.details[long_prices.REUSED]
        assert "OLD" not in [item["symbol"] for item in long_prices.status(s)["removed"]]


def test_an_older_reused_mark_on_a_past_members_own_bars_is_dropped_once(monkeypatch):
    with session() as s, s.begin():
        rows = imported(s, monkeypatch)
        gone, old = rows["GONE"], rows["OLD"]
        saved_through(s, gone, STOPPED)
        # OLD holds bars after it left (2020-03-02); the mark may be right.
        saved_through(s, old, date(2021, 1, 4))
        kept = former(s, "KEPT")
        saved_through(s, kept, STOPPED)
        marks = {long_prices.REUSED: "2026-10-23", long_prices.UNAVAILABLE: "2026-10-23"}
        for row in (gone, old, kept):
            row.details = {**row.details, **marks}
        long_prices.reconcile(s)
        generations = {row.symbol: row.generation for row in (gone, old, kept)}
        # Only GONE's bars all end by the day it left; its other waits stay.
        assert long_prices.REUSED not in gone.details
        assert gone.details[long_prices.UNAVAILABLE] == "2026-10-23"
        # OLD's bars run past its removal; KEPT never was in an index.
        assert old.details[long_prices.REUSED] and kept.details[long_prices.REUSED]
        details = {row.symbol: dict(row.details) for row in (gone, old, kept)}
        # Checked again, nothing changes.
        long_prices.reconcile(s)
        assert long_prices.recheck_reused(s, [gone, old, kept]) == []
        assert {row.symbol: dict(row.details) for row in (gone, old, kept)} == details
        assert {row.symbol: row.generation for row in (gone, old, kept)} == generations
        assert "GONE" in [item["symbol"] for item in long_prices.status(s)["removed"]]


def test_a_past_member_trading_again_after_a_long_halt_is_kept(monkeypatch):
    halted = (date(2022, 6, 2), date(2022, 8, 31))
    with session() as s, s.begin():
        gone = imported(s, monkeypatch)["GONE"]
        assert fetch(s, gone, date(2016, 1, 4), date(2016, 1, 4), end=date(2022, 6, 1))["records"]
        # Accepted through 10 sessions into the halt, so the next window starts inside it.
        gone.complete_through = date(2022, 6, 17)
        result = fetch(s, gone, date(2022, 6, 6), date(2022, 9, 1), full=False)
        assert result == {"cached": True, "records": 0, "correction": True} and gone.needs_full
        assert not {long_prices.UNAVAILABLE, long_prices.REUSED} & gone.details.keys()
        # The whole range is the same company's, from before the halt.
        assert fetch(s, gone, date(2016, 1, 4), date(2016, 1, 4), halted=halted)["records"] > 0
        assert gone.complete_through == END and long_prices.REUSED not in gone.details
        # Saved from the first session of the kept years, which move forward each January.
        assert s.scalar(select(func.min(LongPriceBar.session_date))
                        .where(LongPriceBar.cache_id == gone.id)) == long_prices.sessions(
            gone.retain_from, END)[0]


def test_a_renamed_past_member_is_downloaded_from_its_new_code(monkeypatch):
    from iirp.jobs.operations import provider_target
    from iirp.market.yahoo import price_identity_conflicts, resolve_metadata
    settings = long_prices.config()
    renamed = {}
    monkeypatch.setattr(long_prices, "config", lambda: {**settings, "renamed": renamed})
    with session() as s, s.begin():
        rows = imported(s, monkeypatch)
        old, member = rows["OLD"], rows["AAA"]
        # The old code answered nothing: the past member waits as unavailable.
        old.attempted_at = IDLE
        long_prices.mark_unavailable(old, msg("market.identity_fields_missing"))
        generation = old.generation
        renamed.update({"OLD": "NEWCO", "AAA": "OTHER"})
        long_prices.reconcile(s)
        assert old.details[long_prices.SOURCE] == "NEWCO"
        assert long_prices.UNAVAILABLE not in old.details and old.attempted_at is None
        assert old.needs_full and old.generation == generation + 1
        security = s.get(Security, old.security_id)
        assert security.status == "PENDING"
        # Only a past member's series is downloaded from another code.
        assert long_prices.SOURCE not in member.details
        target = long_prices.series_target(old, True, "round")
        assert target["symbol"] == "OLD" and provider_target(target)["symbol"] == "NEWCO"
        assert provider_target({"symbol": "AAA"}) == {"symbol": "AAA"}
        # The identity is read from the new code; its prices are then the series' own.
        resolve_metadata(s, security, {"metadata": {
            "symbol": "NEWCO", "quoteType": "EQUITY", "currency": "USD", "exchange": "NYQ"}})
        assert security.status == "VERIFIED"
        assert price_identity_conflicts(s, security, {"symbol": "NEWCO"}, "yfinance") == []
        # The new code holds prices from before OLD left (2020-03-02): saved, and kept so.
        assert fetch(s, old, date(2016, 1, 4), date(2016, 1, 4))["records"] > 0
        assert old.complete_through == END and old.details[long_prices.SOURCE] == "NEWCO"
        long_prices.reconcile(s)
        assert old.generation == generation + 1 and not old.needs_full
        # Taken out of the table, the series is downloaded from its own code again.
        renamed.clear()
        long_prices.reconcile(s)
        assert long_prices.SOURCE not in old.details and old.generation == generation + 2
        assert "source_symbol" not in long_prices.series_target(old, True, "round")


def test_renamed_codes_name_another_code():
    from iirp.aliases import CODE
    table = long_prices.refresh()["long_prices"]["renamed"]
    assert table and all(CODE.match(old) and CODE.match(new) and old != new
                         for old, new in table.items())
    assert not set(table) & set(table.values())
