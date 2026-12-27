"""A feature's kept series with index spans of its own, filled from Tiingo within those spans."""

from datetime import date, timedelta

import pytest
from iirp import extensions, models
from iirp.db import session
from iirp.extensions import KeptSeries
from iirp.jobs import handlers, idle
from iirp.jobs.batches import defaults
from iirp.jobs.queue import claim
from iirp.market import long_prices, tiingo, tiingo_backfill
from iirp.messages import msg
from sqlalchemy import select

from tests.market import test_tiingo
from tests.market.test_market_lifecycle import clean_market, market_database  # noqa: F401
from tests.market.test_tiingo import END, STAMP, START
from tests.market.test_tiingo import source as source  # noqa: F401
from tests.market.test_tiingo_backfill import (
    SESSIONS,
    RecordedOperation,
    _yahoo_series,
    plan,
    run_round,
    sources,
)
from tests.market.test_tiingo_backfill import former as former  # noqa: F401

pytestmark = pytest.mark.kept_series


def provide(monkeypatch, kept=(), listed=None):
    installed = extensions.provided

    def provided(name):
        if name == "RETAINED_SERIES":
            return (lambda s: list(kept),)
        if name == "LISTED_SPANS":
            return (lambda s: listed or {},)
        return installed(name)

    monkeypatch.setattr(extensions, "provided", provided)


@pytest.fixture
def listed(monkeypatch, source):
    """OLD: a company delisted before the product's lists began, kept by a feature from 2025
    (after START, so its retained start stays START) with one index span."""
    requests = source()
    provide(monkeypatch, [KeptSeries("OLD", 2025)], {"OLD": [[str(START), str(END)]]})
    monkeypatch.setattr(long_prices, "history_start", lambda *_: START)
    monkeypatch.setattr(long_prices, "_idle_asked", [0, False])
    monkeypatch.setattr(long_prices, "now", lambda: STAMP)
    monkeypatch.setattr(tiingo_backfill, "now", lambda: STAMP)
    monkeypatch.setattr(idle, "now", lambda: STAMP)
    monkeypatch.setattr(idle, "rules", lambda *_: None)
    with session() as s, s.begin():
        defaults(s)
        security = models.Security(symbol="OLD")
        s.add(security)
        s.flush()
        row = models.LongPriceSeries(symbol="OLD", security_id=security.id, retain_from=START,
                                     attempted_at=STAMP, details={
                                         long_prices.WATCHED: True, long_prices.LISTED: True,
                                         long_prices.UNAVAILABLE: str(START)})
        s.add(row)
        s.flush()
        row_id = row.id
    return row_id, requests


def test_a_listed_kept_series_is_filled_within_its_own_spans(listed):
    row_id, requests = listed
    with session() as s:
        assert tiingo_backfill.due(s, STAMP, END) == ["OLD"]
    plan()
    job = claim({"market_long_history"})
    handlers.execute_business(job, runner=RecordedOperation())
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert row.details[long_prices.WATCHED] and row.details[long_prices.LISTED]
        assert row.details["tiingo"]["outcome"] == "saved"
        assert s.get(models.SourcePoll, tiingo.PROVIDER).catchup["feature_symbols"] == ["OLD"]
        assert row.details["tiingo"]["from"] == str(START)
        assert row.complete_through == END
        assert tiingo_backfill.due(s, STAMP, END) == []
    assert len(requests) == 2


def test_spans_still_open_or_absent_give_no_listing(listed, monkeypatch):
    with session() as s:
        row = s.scalar(select(models.LongPriceSeries))
        provide(monkeypatch, [KeptSeries("OLD", 2025)], {"OLD": [[str(START), None]]})
        assert tiingo_backfill._membership(s, row, START, END) == []
        provide(monkeypatch, [KeptSeries("OLD", 2025)], {})
        assert tiingo_backfill._membership(s, row, START, END) == []


def test_a_start_moved_earlier_asks_again_for_the_earlier_sessions(listed):
    row_id, _ = listed
    with session() as s, s.begin():
        row = s.get(models.LongPriceSeries, row_id)
        row.details = {**row.details, "tiingo": {"outcome": "saved", "from": str(START)}}
    with session() as s, s.begin():
        assert tiingo_backfill.due(s, STAMP, END) == []
        s.get(models.LongPriceSeries, row_id).retain_from = START - timedelta(days=365)
    with session() as s:
        assert tiingo_backfill.due(s, STAMP, END) == ["OLD"]


def test_a_listed_series_never_downloaded_is_marked_unavailable():
    row = models.LongPriceSeries(symbol="GONE", retain_from=START, details={
        long_prices.WATCHED: True, long_prices.LISTED: True})
    long_prices.mark_unavailable(row, msg("market.no_data"))
    assert row.details[long_prices.UNAVAILABLE]
    watched = models.LongPriceSeries(symbol="NEW", retain_from=START,
                                     details={long_prices.WATCHED: True})
    long_prices.mark_unavailable(watched, msg("market.no_data"))
    assert long_prices.UNAVAILABLE not in watched.details


def test_a_past_member_a_feature_keeps_stays_a_past_member(monkeypatch):
    """KEPT left the S&P 500 after the history start and a feature keeps it from 2010; WATCHED
    left too and is on the watchlist; SPANNED never was a product member and has spans."""
    monkeypatch.setattr(long_prices, "history_start", lambda *_: date(2016, 1, 1))
    provide(monkeypatch, [KeptSeries(code, 2010) for code in ("KEPT", "WATCHED", "SPANNED",
                                                              "PLAIN")],
            {"SPANNED": [["2009-01-02", "2012-06-29"]]})
    with session() as s, s.begin():
        defaults(s)
        for ticker in ("KEPT", "WATCHED"):
            s.add(models.IndexMembership(index_name="sp500", ticker=ticker,
                                         joined_on=date(2001, 1, 2), removed_on=date(2018, 1, 2)))
        s.add(models.WatchlistItem(ticker="WATCHED"))
        s.flush()
        long_prices.reconcile(s)
    with session() as s:
        rows = {row.symbol: row for row in s.scalars(select(models.LongPriceSeries))}
    assert rows["KEPT"].details.get(long_prices.FORMER)
    assert not rows["KEPT"].details.get(long_prices.WATCHED)
    assert rows["KEPT"].retain_from == date(2010, 1, 1)
    assert rows["WATCHED"].details.get(long_prices.WATCHED)
    assert rows["SPANNED"].details.get(long_prices.LISTED)
    assert rows["SPANNED"].details.get(long_prices.WATCHED)
    assert not rows["PLAIN"].details.get(long_prices.LISTED)
    with session() as s:
        assert long_prices.listed_spans(s) == {"SPANNED": [(date(2009, 1, 2),
                                                            date(2012, 6, 29))]}


def test_prices_of_a_later_holder_of_a_listed_code_are_not_its_own(monkeypatch):
    """WB left in January 2009; Yahoo's first bar for the code is from 2014 (another company)."""
    provide(monkeypatch, [], {"WB": [["2001-01-02", "2009-01-02"]]})
    row = models.LongPriceSeries(symbol="WB", retain_from=date(2008, 1, 1), details={
        long_prices.WATCHED: True, long_prices.LISTED: True})
    with session() as s:
        assert long_prices.reused(s, row, date(2008, 1, 1), date(2014, 4, 17), True)
        assert not long_prices.reused(s, row, date(2008, 1, 1), date(2008, 1, 2), True)
        provide(monkeypatch, [], {"WB": [["2001-01-02", None]]})
        assert not long_prices.reused(s, row, date(2008, 1, 1), date(2014, 4, 17), True)


def test_regular_members_go_first_even_when_their_code_sorts_last(listed):
    with session() as s, s.begin():
        security = models.Security(symbol="ZZZ")
        s.add(security)
        s.flush()
        s.add(models.LongPriceSeries(symbol="ZZZ", security_id=security.id, retain_from=START,
                                     details={long_prices.FORMER: True,
                                              long_prices.UNAVAILABLE: str(START)}))
        s.flush()
        assert tiingo_backfill.due(s, STAMP, END) == ["ZZZ"]


def test_feature_codes_take_at_most_half_the_monthly_places_left_by_members(monkeypatch):
    caps = {**tiingo.refresh()["tiingo"], "symbols_per_month": 5}
    monkeypatch.setattr(tiingo, "refresh", lambda: {"tiingo": caps})
    tiingo.reserve("REGULAR", STAMP)
    for symbol in ("A", "B", "A", "REGULAR"):
        tiingo.reserve(symbol, STAMP, feature=True)
    with pytest.raises(tiingo.Unavailable) as exc:
        tiingo.reserve("C", STAMP, feature=True)
    assert exc.value.retry_at == STAMP + timedelta(hours=4)
    tiingo.reserve("D", STAMP)
    tiingo.reserve("E", STAMP)
    tiingo.reserve("C", exc.value.retry_at, feature=True)
    with session() as s:
        state = s.get(models.SourcePoll, tiingo.PROVIDER).catchup
        assert state["feature_symbols"] == state["symbols"] == ["C"]


def test_earlier_history_does_not_bypass_a_provider_retry(listed):
    row_id, _ = listed
    retry = STAMP + timedelta(hours=1)
    with session() as s, s.begin():
        row = s.get(models.LongPriceSeries, row_id)
        row.details = {**row.details, "tiingo": {"outcome": "deferred", "from": str(END),
                                                "retry_at": retry.isoformat()}}
        s.flush()
        assert tiingo_backfill.due(s, STAMP, END) == []
        assert tiingo_backfill.due(s, retry, END) == ["OLD"]


def test_populated_series_extend_only_on_an_idle_turn_and_within_the_round_limit(monkeypatch):
    codes = ["AAA", "BBB"]
    provide(monkeypatch, [KeptSeries(code, 2008) for code in codes],
            {code: [["2008-01-02", None]] for code in codes})
    monkeypatch.setattr(long_prices, "funds", lambda: set(codes))
    monkeypatch.setattr(long_prices, "now", lambda: STAMP)
    monkeypatch.setattr(long_prices, "final_session", lambda **kw: END)
    rules = {**long_prices.config(), "former_backfill_per_round": 1}
    monkeypatch.setattr(long_prices, "config", lambda: rules)
    with session() as s, s.begin():
        defaults(s)
        rows = []
        for code in codes:
            security = models.Security(symbol=code)
            s.add(security)
            s.flush()
            row = models.LongPriceSeries(symbol=code, security_id=security.id, retain_from=START,
                                         start_date=START, complete_through=END, fetched_at=STAMP,
                                         needs_full=False, details={"records": 5})
            rows.append(row)
            s.add(row)
        s.flush()
        monkeypatch.setattr(long_prices, "_idle_turn", lambda *_: False)
        long_prices.schedule(s)
        assert [r.retain_from for r in rows] == [START, START]
        assert s.scalar(select(models.Batch)) is None
        monkeypatch.setattr(long_prices, "_idle_turn", lambda *_: True)
        long_prices.schedule(s)
        assert [r.retain_from for r in rows] == [date(2008, 1, 1), START]
        assert rows[0].needs_full and not rows[1].needs_full
        assert s.scalar(select(models.Batch)).params["tickers"] == ["AAA"]


def test_a_legacy_tiingo_receipt_remembers_the_old_start_on_extension():
    row = models.LongPriceSeries(symbol="OLD", retain_from=START, generation=1,
                                 attempted_at=STAMP,
                                 details={long_prices.UNAVAILABLE: str(STAMP.date()),
                                          "tiingo": {"outcome": "saved", "records_added": 5}})
    targets = long_prices.extend_history({"OLD": (row, date(2008, 1, 1))}, ["OLD"], STAMP)
    assert targets == []
    assert tiingo_backfill.earlier(row, row.details["tiingo"])
    assert row.details["tiingo"]["records_added"] == 5


def test_refilling_an_extended_former_member_updates_the_frontier(listed):
    row_id, _ = listed
    with session() as s, s.begin():
        row = s.get(models.LongPriceSeries, row_id)
        row.details = {long_prices.FORMER: True, long_prices.UNAVAILABLE: str(START),
                       "tiingo": {"outcome": "saved", "from": str(END), "records_added": 2}}
        assert tiingo_backfill.earlier(row, row.details["tiingo"])
        bar = {"cache_id": row.id, "session_date": START, "open": 1, "high": 1, "low": 1,
               "close": 1, "volume": 1, "dividends": 0, "splits": 0, "status": "VALID",
               "reason": None, "provider": None}
        tiingo_backfill._publish(s, row, {START: bar}, {}, "XNYS", START)
        assert row.details["tiingo"]["from"] == str(START)
        assert not tiingo_backfill.earlier(row, row.details["tiingo"])


@pytest.mark.kept_series
@pytest.mark.parametrize("case", ["before_membership", "listing_starts_later", "new_dates"])
def test_an_earlier_kept_start_is_checked_once_and_filled_when_tiingo_has_it(former, monkeypatch,
                                                                             case):
    """The product kept a former member from its membership; a feature now keeps it from an
    earlier day. The earlier sessions are asked for even when the membership is covered, and a
    start that brings nothing new (the listing begins later) is recorded and not asked again."""
    row_id, requests = former
    original = START + timedelta(days=1)
    joined = START if case == "new_dates" else original
    saved = SESSIONS if case == "listing_starts_later" else SESSIONS[1:]
    first = START
    if case == "listing_starts_later":
        original, first = START, date(2024, 6, 28)
        monkeypatch.setattr(test_tiingo, "CATALOGUE", test_tiingo.CATALOGUE.replace(
            "OLD,NASDAQ,Stock,USD,2009-12-01", "OLD,NASDAQ,Stock,USD,2024-07-01"))
    provide(monkeypatch, [KeptSeries("OLD", 2024)], {"OLD": [[str(first), str(END)]]})
    monkeypatch.setattr(long_prices, "history_start", lambda *_: first)
    _yahoo_series(row_id, saved)
    with session() as s, s.begin():
        member = s.scalar(select(models.IndexMembership))
        member.joined_on = joined
        if case == "listing_starts_later":
            member.removed_on = END + timedelta(days=6)
        row = s.get(models.LongPriceSeries, row_id)
        row.retain_from = original
        row.details = {**row.details, "tiingo": {"outcome": "covered"}}
        assert long_prices.extend_history({"OLD": (row, first)}, ["OLD"], STAMP) == []
    with session() as s:
        assert tiingo_backfill.due(s, STAMP, END) == ["OLD"]
    run_round(1)
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert row.details["tiingo"]["outcome"] in ("covered", "saved")
        assert row.details["tiingo"]["from"] == str(first)
        assert tiingo_backfill.due(s, STAMP, END) == []
    assert START in sources(row_id)
    if case == "new_dates":
        assert set(sources(row_id).values()) == {"tiingo"}
    if case == "listing_starts_later":
        # Asked once (the catalogue and the prices); the Yahoo bars stay as they were.
        assert len(requests) == 2 and set(sources(row_id).values()) == {None}


@pytest.mark.kept_series
def test_an_earlier_start_tiingo_cannot_fill_leaves_the_round_to_the_others(former, source,
                                                                           monkeypatch):
    monkeypatch.setattr(long_prices, "funds", set)
    monkeypatch.setattr(long_prices, "retained", lambda s: set())
    row_id, _ = former
    # Asked from January, Tiingo answers with July only.
    requests = source(answers={"OLD": (200, test_tiingo.PRICES)})
    _yahoo_series(row_id)
    with session() as s, s.begin():
        row = s.get(models.LongPriceSeries, row_id)
        row.details = {**row.details, "tiingo": {"outcome": "covered"}}
    provide(monkeypatch, [KeptSeries("OLD", 2024), KeptSeries("WAIT", 2024)],
            {"OLD": [["2024-01-02", str(END)]], "WAIT": [["2024-01-02", str(END)]]})
    with session() as s, s.begin():
        security = models.Security(symbol="WAIT")
        s.add(security)
        s.flush()
        s.add(models.LongPriceSeries(
            symbol="WAIT", security_id=security.id, retain_from=date(2024, 1, 1),
            attempted_at=STAMP, details={
                long_prices.WATCHED: True, long_prices.LISTED: True,
                long_prices.UNAVAILABLE: str(START),
                "tiingo": {"retry_at": (STAMP + timedelta(minutes=1)).isoformat(),
                           "outcome": "deferred"}}))
        s.flush()
        long_prices.schedule(s)
        assert s.get(models.LongPriceSeries, row_id).retain_from == date(2024, 1, 1)
    run_round(1)
    with session() as s:
        # OLD's source lacks the first half of 2024: it waits, and WAIT is next.
        assert s.get(models.LongPriceSeries, row_id).details["tiingo"]["outcome"] == (
            "incomplete_history")
        assert tiingo_backfill.due(s, STAMP + timedelta(minutes=5), END) == ["WAIT"]
    assert len(requests) == 2


@pytest.mark.kept_series
@pytest.mark.parametrize("receipt", [True, False])
def test_a_start_moved_during_a_tiingo_wait_is_checked_from_there_after(former, monkeypatch,
                                                                        receipt):
    """Tiingo is in its shared wait when the idle turn moves OLD's start to January, before
    any Tiingo check (no receipt) or after one: once the wait ends, the earlier session the
    listing has (July 1) is filled, and the same start is not asked for again."""
    row_id, requests = former
    monkeypatch.setattr(long_prices, "funds", set)
    monkeypatch.setattr(long_prices, "retained", lambda s: set())
    monkeypatch.setattr(long_prices, "history_start", lambda *_: SESSIONS[1])
    provide(monkeypatch, [KeptSeries("OLD", 2024)], {"OLD": [[str(START), str(END)]]})
    monkeypatch.setattr(test_tiingo, "CATALOGUE", test_tiingo.CATALOGUE.replace(
        "OLD,NASDAQ,Stock,USD,2009-12-01", "OLD,NASDAQ,Stock,USD,2024-07-01"))
    _yahoo_series(row_id, SESSIONS[1:])
    with session() as s, s.begin():
        s.scalar(select(models.IndexMembership)).joined_on = SESSIONS[1]
        row = s.get(models.LongPriceSeries, row_id)
        row.retain_from = SESSIONS[1]
        if receipt:
            row.details = {**row.details, "tiingo": {"outcome": "covered"}}
        s.add(models.SourcePoll(source=tiingo.PROVIDER, next_poll_at=STAMP + timedelta(minutes=1)))
        s.flush()
        assert tiingo.enabled() and not tiingo_backfill.due(s, STAMP, END)
        long_prices.schedule(s)
        assert row.retain_from == date(2024, 1, 1) and not requests
        assert row.details["tiingo"]["from"] == str(SESSIONS[1])
    later = STAMP + timedelta(minutes=2)
    for module in (long_prices, tiingo, tiingo_backfill, idle):
        monkeypatch.setattr(module, "now", lambda: later)
    with session() as s:
        assert tiingo_backfill.due(s, later, END) == ["OLD"]
        assert tiingo_backfill.status(s, later)["unchecked"] == (0 if receipt else 1)
    run_round(1)
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert START in sources(row_id) and set(sources(row_id).values()) == {"tiingo"}
        assert row.details["tiingo"]["from"] == "2024-01-01"
        assert tiingo_backfill.due(s, later, END) == []
        assert tiingo_backfill.due(s, later + timedelta(days=1), END) == []


@pytest.mark.kept_series
@pytest.mark.parametrize("back", [None, "not_kept", "deletion_frontier"])
def test_a_start_moved_back_before_the_first_check_is_still_checked(former, monkeypatch, back):
    """Tiingo is in its shared wait and Yahoo's series misses July 3 inside the membership.
    The idle turn moves OLD's start to January (recording July 1 as ``from``), then the start
    moves back to July 1 before any Tiingo check: the feature no longer keeps OLD, or the user
    deletes bars before a frontier. Like a series never moved, OLD is due once the wait ends,
    July 3 is filled, and the same start is not queued again."""
    row_id, requests = former
    monkeypatch.setattr(long_prices, "funds", set)
    monkeypatch.setattr(long_prices, "retained", lambda s: set())
    gap = SESSIONS[2]
    _yahoo_series(row_id, [day for day in SESSIONS if day != gap])
    with session() as s, s.begin():
        s.add(models.SourcePoll(source=tiingo.PROVIDER, next_poll_at=STAMP + timedelta(minutes=1)))
    if back:
        provide(monkeypatch, [KeptSeries("OLD", 2024)], {"OLD": [[str(START), str(END)]]})
        with session() as s, s.begin():
            long_prices.schedule(s)
            row = s.get(models.LongPriceSeries, row_id)
            assert row.retain_from == date(2024, 1, 1) and not requests
            assert row.details["tiingo"] == {"from": str(START)}
    if back == "deletion_frontier":
        # A year before 2025-07-01: the frontier falls on July 1, OLD's first session.
        monkeypatch.setattr(long_prices, "now", lambda: STAMP + timedelta(days=151))
        with session() as s, s.begin():
            long_prices.manage(s, "year")
        monkeypatch.setattr(long_prices, "now", lambda: STAMP)
        with session() as s, s.begin():
            # A deletion gives Yahoo a new attempt first; it fails again.
            s.get(models.LongPriceSeries, row_id).attempted_at = STAMP
    provide(monkeypatch, [], {})  # The feature no longer keeps OLD (or never did).
    with session() as s, s.begin():
        long_prices.schedule(s)
        row = s.get(models.LongPriceSeries, row_id)
        assert row.retain_from == START and not requests
        assert row.details.get("tiingo") == ({"from": str(START)} if back else None)
    later = STAMP + timedelta(minutes=2)
    for module in (long_prices, tiingo, tiingo_backfill, idle):
        monkeypatch.setattr(module, "now", lambda: later)
    with session() as s:
        assert tiingo_backfill.due(s, later, END) == ["OLD"]
        assert tiingo_backfill.status(s, later)["unchecked"] == 1
    monkeypatch.setattr(long_prices, "_idle_asked", [0, False])
    run_round(1)
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert gap in sources(row_id) and row.details["tiingo"]["outcome"] == "saved"
        assert tiingo_backfill.status(s, later)["unchecked"] == 0
        assert tiingo_backfill.due(s, later, END) == []
        assert tiingo_backfill.due(s, later + timedelta(days=90), END) == []
    assert len(requests) == 2


def test_a_former_member_never_extended_and_covered_sends_no_request(former):
    row_id, requests = former
    _yahoo_series(row_id)
    run_round(1)
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert "from" not in row.details.get("tiingo", {})
    assert requests == []
