"""The latest session's bar from Tiingo while Yahoo has none, and Yahoo's own bar replacing it."""

import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from iirp import models, source_requests
from iirp.analysis import calendar
from iirp.db import session
from iirp.jobs import handlers, operations
from iirp.jobs.batches import defaults
from iirp.jobs.queue import claim
from iirp.market import long_prices, tiingo, tiingo_backfill, tiingo_latest
from sqlalchemy import select

from tests.market.test_market_lifecycle import bar, clean_market, market_database  # noqa: F401

LAST, FIRST = date(2026, 10, 9), date(2026, 9, 1)
DAYS = calendar.sessions(FIRST, LAST)
# When Yahoo was last asked, and the first moment Tiingo is.
ASKED = datetime(2026, 10, 9, 19, 30, tzinfo=calendar.ET)
EVENING = datetime(2026, 10, 9, 20, 20, tzinfo=calendar.ET)


class Clock:
    at = EVENING


@pytest.fixture
def clock(monkeypatch):
    current = Clock()
    for module in (long_prices, tiingo, tiingo_latest, tiingo_backfill):
        monkeypatch.setattr(module, "now", lambda: current.at)
    completed = calendar.last_completed_session
    pinned = lambda as_of=None, calendar="XNYS": completed(as_of or current.at, calendar)  # noqa: E731
    monkeypatch.setattr(long_prices, "last_completed_session", pinned)
    monkeypatch.setattr(calendar, "last_completed_session", pinned)
    monkeypatch.setattr(long_prices, "history_start", lambda *_: FIRST)
    monkeypatch.setattr(long_prices, "funds", set)
    return current


@pytest.fixture
def source(monkeypatch, clock):
    """Tiingo's answers by code: (status, rows); a code without one gets ``rows()``."""
    answers, requests = {}, []

    def request(req):
        code = req.url.path.split("/")[-2]
        assert str(req.url).startswith(f"{tiingo.DAILY}/{code}/prices?")
        requests.append((code, req.url.params["startDate"], req.url.params["endDate"]))
        status, body = answers.get(code, (200, rows()))
        return httpx.Response(status, text=body)

    monkeypatch.setattr(source_requests, "transport", lambda: httpx.MockTransport(request))
    monkeypatch.setattr(tiingo.settings(), "tiingo_api_key", "example")
    with session() as s, s.begin():
        defaults(s)
    return SimpleNamespace(answers=answers, requests=requests)


def rows(changes=(), *, drop=()):
    """Tiingo's rows from two weeks before LAST: 100 a day and 101 on LAST, ``changes`` applied
    (day → column values)."""
    lines = ["date,open,high,low,close,volume,divCash,splitFactor"]
    for day in DAYS[-11:]:
        price = 101 if day == LAST else 100
        values = {"open": price, "high": price, "low": price, "close": price, "volume": 1000,
                  "divCash": 0, "splitFactor": 1, **dict(changes).get(day, {})}
        if day not in drop:
            lines.append(",".join([str(day), *map(str, values.values())]))
    return "\n".join(lines) + "\n"


def yahoo(first=FIRST, last=LAST, *, close="100", without=()):
    return {"provider": "synthetic", "actions_complete": True, "records": [
        bar(str(day), close=close if day != LAST else "101.05", volume="1000")
        for day in calendar.sessions(first, last) if day not in without]}


def add(symbol, *, member=True, instrument="EQUITY", late=True, cap=None):
    """A series Yahoo last answered at ASKED, without LAST's bar when ``late``."""
    with session() as s, s.begin():
        security = models.Security(symbol=symbol, instrument=instrument, currency="USD",
                                   calendar="XNYS", status="VERIFIED")
        s.add(security)
        s.flush()
        row = models.LongPriceSeries(symbol=symbol, security_id=security.id, retain_from=FIRST)
        s.add(row)
        if member:
            s.add(models.IndexConstituent(index_name="sp500", ticker=symbol, name=symbol,
                                          updated_at=ASKED))
        if cap:
            s.add(models.StockSize(symbol=symbol, close=100, close_on=DAYS[-2], market_cap=cap))
        s.flush()
        before = SimpleNamespace(target={
            "series_id": row.id, "generation": 1, "start_date": str(FIRST), "end_date": str(LAST),
            "full": True})
        long_prices.persist(s, before, yahoo(without=(LAST,) if late else ()))
        row.attempted_at = row.fetched_at = ASKED
        return row.id


class RecordedOperation:
    def run(self, kind, target, checkpoint):
        assert checkpoint()
        return operations.run_request({"kind": kind, "target": target})


def run_round():
    """One scheduling round: its jobs' targets and results."""
    with session() as s, s.begin():
        long_prices.schedule(s)
        batch = s.scalar(select(models.Batch).where(models.Batch.status.in_(models.ACTIVE)))
        if batch is None:
            return []
        for scope in s.scalars(select(models.RequestScope).where(models.RequestScope.batch_id == batch.id)):
            long_prices.plan_scope(s, scope, batch, [100])
    done = []
    while job := claim({"market_long_history"}):
        handlers.execute_business(job, runner=RecordedOperation())
        with session() as s:
            saved = s.get(models.Job, job.id)
            done.append((saved.target, saved.result, saved.status))
    with session() as s, s.begin():
        for batch in s.scalars(select(models.Batch)):
            batch.status = "SUCCEEDED"
    return done


def ask_yahoo(row_id, answer, *, full=False):
    with session() as s, s.begin():
        row = s.get(models.LongPriceSeries, row_id)
        return long_prices.persist(
            s, SimpleNamespace(target=long_prices.series_target(row, full, "yahoo")), answer)


def saved_bar(s, row_id, day=LAST):
    return s.get(models.LongPriceBar, (row_id, day))


def due(at):
    with session() as s:
        return tiingo_latest.due(s, at, LAST)


def test_a_late_bar_is_stood_in_for_and_yahoos_replaces_it(source, clock, monkeypatch):
    row_id = add("LATE")
    clock.at = EVENING - timedelta(minutes=1)
    assert run_round() == [] and source.requests == []
    clock.at = EVENING
    [(target, result, status)] = run_round()
    assert (status, result["outcome"], result["records"]) == ("SUCCEEDED", "saved", 1)
    assert target["latest"] and target["provider"] == "tiingo"
    assert source.requests == [("LATE", str(DAYS[-11]), str(LAST))]
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert (saved_bar(s, row_id).close, saved_bar(s, row_id).provider) == (101, "tiingo")
        assert long_prices.current(row, last=LAST) and row.complete_through == LAST
        assert row.details["missing_dates"] == [] and "latest_session_retry" not in row.details
        assert row.details["last_bar"] == str(LAST) and row.fetched_at == EVENING
        assert long_prices.licensed(s, ["LATE"]) == {"LATE"}
        with monkeypatch.context() as guest:
            guest.setattr(long_prices, "for_guest", lambda: True)
            assert long_prices.local_series(s, row.security_id) is None
        assert tiingo_backfill.status(s, EVENING)["saved"] == 0
        # Yahoo's next try keeps the time it had without the bar.
        again = datetime(2026, 10, 9, 21, 45, tzinfo=calendar.ET)
        assert long_prices.due(s, again - timedelta(seconds=1), LAST) == []
        assert long_prices.due(s, again, LAST) == ["LATE"]
    assert run_round() == [] and len(source.requests) == 1
    clock.at = again
    result = ask_yahoo(row_id, yahoo())
    assert result["cached"] and result["stand_ins_replaced"][str(LAST)]["close"] == "-0.000495"
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert (float(saved_bar(s, row_id).close), saved_bar(s, row_id).provider) == (101.05, None)
        assert long_prices.STAND_INS not in row.details
        assert long_prices.licensed(s, ["LATE"]) == set()
        assert long_prices.due(s, again + timedelta(hours=7), LAST) == []


@pytest.mark.parametrize("full", [False, True])
def test_yahoo_is_asked_again_while_it_still_lacks_the_session(source, clock, full):
    """The saved stand-in is not taken for Yahoo's answer (a session it lost is kept)."""
    row_id = add("LATE")
    run_round()
    clock.at = ASKED + timedelta(hours=6)
    result = ask_yahoo(row_id, yahoo(without=(LAST,)), full=full)
    assert result["cached"] and result["kept_sessions"] == [str(LAST)]
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert saved_bar(s, row_id).provider == "tiingo" and row.complete_through == LAST
        assert row.details[long_prices.STAND_INS] == [str(LAST)]
        assert long_prices.due(s, clock.at + timedelta(hours=5), LAST) == []
        assert long_prices.due(s, clock.at + timedelta(hours=6), LAST) == ["LATE"]
        # A month of daily updates still asks for that day.
        clock.at = datetime(2026, 10, 30, 18, tzinfo=calendar.ET)
        row.complete_through = date(2026, 10, 29)
        assert long_prices.series_target(row, False, "daily")["start_date"] == str(LAST)
        s.expunge(row)


@pytest.mark.parametrize(("body", "outcome"), [
    (rows({DAYS[-4]: {"close": 100.2, "high": 100.2}}), "differs"),
    (rows({DAYS[-4]: {"volume": 1200}}), "differs"),
    (rows(drop=[DAYS[-5]]), "differs"),
    (rows({LAST: {"divCash": 0.5}}), "action"),
    (rows({LAST: {"splitFactor": 2}}), "action"),
    (rows({DAYS[-3]: {"splitFactor": 2}}), "action"),
    (rows({LAST: dict.fromkeys(("open", "high", "low", "close"), 50)}), "large_move"),
    (rows({LAST: {"volume": 0}}), "invalid_bar"),
    (rows({LAST: {"high": 90}}), "invalid_bar"),
])
def test_an_answer_that_proves_nothing_changes_nothing(source, clock, body, outcome):
    row_id = add("LATE")
    source.answers["LATE"] = (200, body)
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        before = {**row.details}, row.fetched_at, row.attempted_at, row.complete_through
    [(_, result, _)] = run_round()
    assert (result["outcome"], result["records"]) == (outcome, 0)
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        asked = row.details.pop(long_prices.STAND_IN_ASKED)
        assert (row.details, row.fetched_at, row.attempted_at, row.complete_through) == before
        assert asked["outcome"] == outcome and saved_bar(s, row_id) is None
        assert long_prices.due(s, ASKED + timedelta(hours=6), LAST) == ["LATE"]
    # The same answer would come again: not asked for the session a second time.
    assert due(EVENING + timedelta(hours=8)) == {} and len(source.requests) == 1


@pytest.mark.parametrize(("answer", "outcome"), [
    ((200, rows(drop=[LAST])), "no_bar"), ((404, ""), "http_error"), ((200, "x\n1\n"), "invalid_response"),
])
def test_an_answer_that_can_change_is_asked_for_a_few_times(source, clock, answer, outcome):
    row_id = add("LATE")
    source.answers["LATE"] = answer
    for attempt in range(tiingo_latest.config()["attempts"]):
        clock.at = EVENING + timedelta(hours=attempt)
        with session() as s, s.begin():  # Yahoo was asked meanwhile, without the bar.
            s.get(models.LongPriceSeries, row_id).attempted_at = clock.at - timedelta(minutes=5)
        assert [result["outcome"] for _, result, _ in run_round()] == [outcome]
        assert due(clock.at + timedelta(minutes=59)) == {}
    assert due(EVENING + timedelta(hours=8)) == {}


def test_too_few_of_yahoos_own_bars_prove_nothing(source, clock):
    """Sessions Tiingo itself stood in for are no evidence, nor is a gap before the session."""
    row_id = add("LATE")
    with session() as s, s.begin():
        saved_bar(s, row_id, DAYS[-2]).provider = "tiingo"
    assert run_round()[0][1]["outcome"] == "unproven"


def test_the_most_needed_codes_come_first_and_only_those_in_scope(source, clock, monkeypatch):
    limits = {**tiingo.refresh()["tiingo"]["latest"], "largest": 1}
    config = {**tiingo.refresh(), "tiingo": {**tiingo.refresh()["tiingo"], "latest": limits}}
    for module in (tiingo, tiingo_latest):
        monkeypatch.setattr(module, "refresh", lambda: config)
    add("ASMALL", cap=1)
    add("BIG", cap=10**12)
    add("SPY", member=False, instrument="ETF")
    add("ZWATCH", member=False)
    add("PAST", member=False)               # No evening page reads it.
    add("^GSPC", instrument="INDEX")        # Tiingo has no such code.
    add("ONTIME", late=False)
    with session() as s, s.begin():
        s.add(models.WatchlistItem(ticker="ZWATCH"))
    others, first = limits["others_per_month"], limits["symbols_per_month"]
    found = due(EVENING)
    assert list(found.items()) == [("BIG", first), ("SPY", first), ("ZWATCH", first), ("ASMALL", others)]
    monkeypatch.setitem(limits, "requests_per_session", 2)
    assert list(due(EVENING)) == ["BIG", "SPY"]
    assert due(EVENING - timedelta(minutes=1)) == {}
    assert due(datetime(2026, 10, 12, 9, 30, tzinfo=calendar.ET)) == {}
    monkeypatch.setitem(limits, "enabled", False)
    assert due(EVENING) == {}


def test_scope_is_read_again_after_a_minute_when_only_other_codes_are_late(source, clock, monkeypatch):
    seconds, reads = [1000.0], []
    group = tiingo_latest.first_group
    monkeypatch.setattr(tiingo_latest, "monotonic", lambda: seconds[0])
    monkeypatch.setattr(tiingo_latest, "first_group", lambda s: reads.append(1) or group(s))
    add("PAST", member=False)
    assert due(EVENING) == {} and due(EVENING) == {} and len(reads) == 1
    add("LATE")
    seconds[0] += tiingo_latest.IDLE_SECONDS
    assert list(due(EVENING)) == ["LATE"] and len(reads) == 2


@pytest.mark.parametrize("state", ["not_asked", "whole", "two_behind", "no_token"])
def test_a_series_yahoo_still_has_to_answer_is_left_to_it(source, clock, monkeypatch, state):
    row_id = add("LATE")
    with session() as s, s.begin():
        row = s.get(models.LongPriceSeries, row_id)
        if state == "not_asked":
            row.attempted_at = long_prices.daily_slot(LAST) - timedelta(seconds=1)
        elif state == "whole":
            row.needs_full = True
        elif state == "two_behind":
            row.complete_through = DAYS[-3]
    if state == "no_token":
        monkeypatch.setattr(tiingo.settings(), "tiingo_api_key", "")
    assert due(EVENING) == {}


def test_a_bar_from_yahoo_meanwhile_is_not_touched(source, clock):
    row_id = add("LATE")
    with session() as s, s.begin():
        row = s.get(models.LongPriceSeries, row_id)
        asked = {**long_prices.series_target(row, False, "x"), **tiingo_latest.target(row, LAST, 300)}
    answer = json.loads(json.dumps(tiingo_latest.fetch(asked)))
    ask_yahoo(row_id, yahoo())
    with session() as s, s.begin():
        assert tiingo_latest.prepare(s, asked)["tiingo_outcome"] == "superseded"
        assert tiingo_latest.persist(s, SimpleNamespace(target=asked), answer)["superseded"]
        assert saved_bar(s, row_id).provider is None


def test_requests_for_late_bars_are_counted_apart(source, clock, monkeypatch):
    """Per session and by the codes only they use; on a trading day history leaves them part of
    each hour."""
    caps = tiingo.refresh()["tiingo"]
    monkeypatch.setitem(caps["latest"], "requests_per_session", 3)

    def outcome(code, **options):
        try:
            tiingo.reserve(code, clock.at, **options)
        except tiingo.Unavailable as exc:
            return exc.retry_at
        return None

    with session() as s:
        assert tiingo.latest_room(s, EVENING, LAST) == 3
    assert outcome("OLD") is None
    assert outcome("ONE", latest=(LAST, 1), size=10) is None
    assert outcome("OLD", latest=(LAST, 1), size=10) is None  # History's code: no new place.
    assert outcome("TWO", latest=(LAST, 1), size=10) == datetime(2026, 11, 1, tzinfo=tiingo.EST)
    assert outcome("TWO", latest=(LAST, 2), size=10) is None
    assert outcome("ONE", latest=(LAST, 2), size=10) == datetime(2026, 10, 10, tzinfo=tiingo.EST)
    with session() as s:
        state = s.get(models.SourcePoll, tiingo.PROVIDER).catchup
        assert tiingo.latest_room(s, EVENING, LAST) == 0
        assert (state["latest_symbols"], state["daily"]) == (["ONE", "TWO"], 4)
        assert state["bytes"] == tiingo.PRICE_RESERVATION + 30
    room = caps["requests_per_hour"] - caps["latest"]["reserved_per_hour"]
    for _ in range(room - 4):
        assert outcome("OLD") is None
    assert outcome("OLD") == clock.at + timedelta(hours=1)
    clock.at = EVENING + timedelta(days=1)  # A Saturday: nothing to keep room for.
    for _ in range(caps["requests_per_hour"]):
        assert outcome("OLD") is None
    assert outcome("OLD") is not None
