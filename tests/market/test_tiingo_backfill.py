"""Former-member eligibility, durable scheduling and replacing publication."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from iirp import models
from iirp.db import session
from iirp.jobs import handlers, idle, operations
from iirp.jobs.batches import defaults
from iirp.jobs.queue import claim
from iirp.market import long_prices, tiingo, tiingo_backfill
from sqlalchemy import select

from tests.market.test_market_lifecycle import clean_market, market_database  # noqa: F401
from tests.market.test_tiingo import END, PRICES, STAMP, START, entry, mapped
from tests.market.test_tiingo import source as source  # noqa: F401


@pytest.fixture
def former(monkeypatch, source):
    requests = source()
    monkeypatch.setattr(long_prices, "history_start", lambda *_: START)
    monkeypatch.setattr(long_prices, "_idle_asked", [0, False])
    monkeypatch.setattr(long_prices, "now", lambda: STAMP)
    monkeypatch.setattr(tiingo_backfill, "now", lambda: STAMP)
    monkeypatch.setattr(idle, "now", lambda: STAMP)
    monkeypatch.setattr(idle, "rules", lambda *_: None)
    with session() as s, s.begin():
        defaults(s)
    return add_former("OLD"), requests


def add_former(symbol, removed_on=END + timedelta(days=1)):
    """A past member Yahoo has no history for, removed from the index on ``removed_on``."""
    with session() as s, s.begin():
        security = models.Security(symbol=symbol)
        s.add(security)
        s.flush()
        row = models.LongPriceSeries(symbol=symbol, security_id=security.id, retain_from=START,
                              attempted_at=STAMP, details={
                                  long_prices.FORMER: True, long_prices.UNAVAILABLE: str(START)})
        s.add_all([row, models.IndexMembership(index_name="sp500", ticker=symbol,
                                       joined_on=START, removed_on=removed_on)])
        s.flush()
        return row.id


def plan():
    with session() as s, s.begin():
        long_prices.schedule(s)
        batch = s.scalar(select(models.Batch))
        scope = s.scalar(select(models.RequestScope).where(models.RequestScope.symbol == "OLD"))
        long_prices.plan_scope(s, scope, batch, [1])
        return scope.checkpoint["job_id"]


class RecordedOperation:
    def run(self, kind, target, checkpoint):
        assert checkpoint()
        return operations.run_request({"kind": kind, "target": target})


def _saved_yahoo_bar(row_id, close, day=START):
    with session() as s, s.begin():
        row = s.get(models.LongPriceSeries, row_id)
        row.start_date = row.end_date = row.complete_through = day
        row.fetched_at = STAMP - timedelta(days=1)
        row.details = {**row.details, "provider": "yfinance"}
        s.add(models.LongPriceBar(cache_id=row_id, session_date=day, open=close, high=close,
                                  low=close, close=close, volume=4, dividends=3, splits=0,
                                  status="VALID"))
        s.flush()
        long_prices.recount(s, row)


def sources(row_id):
    with session() as s:
        return dict(s.execute(select(models.LongPriceBar.session_date,
                                     models.LongPriceBar.provider)
                              .where(models.LongPriceBar.cache_id == row_id)).all())


def test_idle_backfill_replaces_agreeing_bars_and_records_provenance(former):
    """Tiingo's split-adjusted close on START is 50; a saved close within 0.5% agrees, so the
    answer replaces the series: every bar one source's, each naming it."""
    row_id, requests = former
    _saved_yahoo_bar(row_id, 50.2)
    job_id = plan()
    with session() as s:
        assert long_prices.shared_job(s, s.get(models.LongPriceSeries, row_id), True) is None
    job = claim({"market_long_history"})
    handlers.execute_business(job, runner=RecordedOperation())
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert row.details["provider"] == "tiingo"
        assert row.details["tiingo"]["records_added"] == 5
        assert row.details[long_prices.UNAVAILABLE]
        assert (row.start_date, row.complete_through) == (START, END)
        assert s.get(models.LongPriceBar, (row_id, START)).dividends == 1
        assert s.get(models.LongPriceBar, (row_id, END)).close == 51
        assert long_prices.local_series(s, row.security_id, START, END).id == row.id
        assert s.scalar(select(models.SourceObservation.provider).where(
            models.SourceObservation.job_id == job_id)) == "tiingo"
        assert s.get(models.Job, job_id).result["outcome"] == "saved"
        assert tiingo_backfill.due(s, STAMP, END) == []
        state = tiingo_backfill.status(s, STAMP)
    assert set(sources(row_id).values()) == {"tiingo"} and len(sources(row_id)) == 5
    assert len(requests) == 2
    assert state == {"enabled": True, "symbols": 1, "symbols_limit": 500, "requests_today": 1,
                     "requests_day_limit": 1000, "requests_hour": 1, "requests_hour_limit": 50,
                     "retry_at": None, "saved": 1, "records": 5, "covered": 0, "unavailable": 0,
                     "unchecked": 0}


def test_the_data_page_reads_the_source_state(former):
    from fastapi.testclient import TestClient
    from iirp.api.app import app

    response = TestClient(app, headers={"X-IIRP-Client": "web"}).get("/api/v1/long-prices/tiingo")
    assert response.status_code == 200, response.text
    assert response.json()["enabled"] is True
    assert response.json()["unchecked"] == 1


@pytest.mark.parametrize(("close", "day", "outcome"), [
    # A saved close twice Tiingo's: a 2:1 split after Yahoo's last whole download.
    (100, START, "basis_mismatch"),
    # A saved bar Tiingo's answer does not hold: no shared session tells their bases apart.
    (50, date(2024, 7, 9), "mixed_sources"),
])
def test_saved_bars_without_evidence_of_one_basis_are_kept_alone(former, close, day, outcome):
    row_id, requests = former
    _saved_yahoo_bar(row_id, close, day)
    job_id = plan()
    job = claim({"market_long_history"})
    handlers.execute_business(job, runner=RecordedOperation())
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert row.details["tiingo"]["outcome"] == outcome
        assert s.get(models.Job, job_id).result["outcome"] == outcome
        assert row.complete_through == day
        assert tiingo_backfill.due(s, STAMP, END) == []
        state = tiingo_backfill.status(s, STAMP)
    assert (state["saved"], state["records"], state["unavailable"]) == (0, 0, 1)
    assert sources(row_id) == {day: None}
    assert len(requests) == 2


@pytest.mark.parametrize("change", ["generation", "lease", "new_membership", "entry",
                                    "missing_session", "invalid_session"])
def test_changed_series_or_lease_cannot_publish(former, change, monkeypatch):
    row_id, requests = former
    job_id = plan()
    with session() as s, s.begin():
        job = s.get(models.Job, job_id)
        response = operations.operation(job.kind, tiingo_backfill.prepare(s, job.target))
        if change == "entry":
            # The member's code is taken from a hand-kept entry since the request.
            mapped(monkeypatch, {"OLD": entry("BANKQ")})
        elif change == "missing_session":
            del response["records"][2]
        elif change == "invalid_session":
            response["records"][2]["high"] = "1"  # Below its low: the bar fails validation.
        elif change == "generation":
            s.get(models.LongPriceSeries, row_id).generation += 1
        elif change == "lease":
            s.get(models.SourcePoll, idle.KEY).lease_token = None
        else:
            s.add(models.IndexMembership(index_name="nasdaq100", ticker="OLD", joined_on=END))
        s.flush()
        result = tiingo_backfill.persist(s, job, response)
        assert result["records"] == 0
        # A current membership leaves no closed span to check the answer against.
        assert result.get("outcome") == {"entry": "mapping_changed",
                                         "new_membership": "incomplete_history",
                                         "missing_session": "incomplete_history",
                                         "invalid_session": "incomplete_history"}.get(change)
        assert not long_prices.has_bars(s, s.get(models.LongPriceSeries, row_id))
    assert len(requests) == 2


def test_a_check_by_other_rules_or_another_entry_is_made_again_at_once(former, source,
                                                                       monkeypatch):
    """A code without usable history waits a month, unless the rules or its hand-kept entry
    changed since; a receipt from before they were recorded counts as changed."""
    row_id, _ = former
    lines = PRICES.splitlines()
    source(prices="\n".join(lines[:3] + lines[4:]))
    run_round(1)

    def receipt(**change):
        with session() as s, s.begin():
            row = s.get(models.LongPriceSeries, row_id)
            kept = {**row.details["tiingo"], **change}
            row.details = {**row.details, "tiingo": {
                key: value for key, value in kept.items() if value is not None}}
            s.flush()
            return kept, tiingo_backfill.due(s, STAMP, END)

    kept, due = receipt()
    assert kept["outcome"] == "incomplete_history" and due == []
    assert (kept["missing"], kept["missing_count"]) == (["2024-07-03"], 1)
    assert receipt(rules=None)[1] == ["OLD"]
    assert receipt(rules=kept["rules"])[1] == []
    # A checked halt explains the missing session: asked again and saved.
    mapped(monkeypatch, halts={"OLD": ["2024-07-03"]})
    assert receipt()[1] == ["OLD"]
    with session() as s, s.begin():
        first = s.scalar(select(models.Batch))
        first.status = "SUCCEEDED"
        s.flush()
        long_prices.schedule(s)
        batch = s.scalar(select(models.Batch).where(models.Batch.id != first.id))
        assert batch.params["tiingo"] == ["OLD"]
        scope = s.scalar(select(models.RequestScope).where(
            models.RequestScope.batch_id == batch.id, models.RequestScope.symbol == "OLD"))
        long_prices.plan_scope(s, scope, batch, [1])
        job_id = scope.checkpoint["job_id"]
    with session() as s, s.begin():
        job = s.get(models.Job, job_id)
        answer = operations.operation(job.kind, tiingo_backfill.prepare(s, job.target))
        assert answer.get("outcome") is None, answer
        assert tiingo_backfill.persist(s, job, answer) == {
            "cached": True, "records": 4, "outcome": "saved"}
    kept, due = receipt()
    assert kept["outcome"] == "saved" and "missing" not in kept and due == []


def test_the_hand_kept_table_reads_as_the_matching_uses_it():
    table = tiingo.refresh()["tiingo"]["tickers"]
    for symbol, kept in table.items():
        assert tiingo.TICKER.fullmatch(kept["ticker"]), symbol
        assert kept["listed"] < kept["through"], symbol
        for day, price in kept.get("closes", {}).items():
            assert kept["listed"] <= date.fromisoformat(day) <= kept["through"], symbol
            assert Decimal(str(price)) > 0, symbol
    # A member downloaded from its new code by Yahoo needs no entry here.
    assert not set(table) & set(long_prices.config()["renamed"])


def test_disabled_or_outside_window_schedules_no_fallback(former, monkeypatch):
    _, requests = former
    with monkeypatch.context() as context, session() as s:
        context.setattr(tiingo.settings(), "tiingo_api_key", "")
        assert tiingo_backfill.due(s, STAMP, END) == []
    morning = STAMP.replace(hour=9)
    monkeypatch.setattr(long_prices, "now", lambda: morning)
    with session() as s, s.begin():
        long_prices.schedule(s)
        assert "tiingo" not in s.scalar(select(models.Batch)).params
    assert requests == []


def run_round(capacity):
    with session() as s, s.begin():
        long_prices.schedule(s)
        batch = s.scalar(select(models.Batch))
        for scope in s.scalars(select(models.RequestScope).order_by(models.RequestScope.symbol)):
            long_prices.plan_scope(s, scope, batch, [capacity])
    while job := claim({"market_long_history"}):
        handlers.execute_business(job, runner=RecordedOperation())


def test_removal_days_after_the_last_trade_still_fills_the_series(former):
    """The index dropped the code six days after its last trade on END."""
    row_id, requests = former
    with session() as s, s.begin():
        membership = s.scalar(select(models.IndexMembership))
        membership.removed_on = END + timedelta(days=6)
    run_round(1)
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert row.details["tiingo"] == {
            "listing": {"ticker": "OLD", "exchange": "NASDAQ", "start": str(START),
                        "end": str(END)},
            "records_added": 5, "outcome": "saved"}
        assert row.complete_through == END
    assert len(requests) == 2


def test_a_failed_code_waits_while_the_others_are_filled(former, source, monkeypatch):
    """OLD answers 503; BANK's history (under BANKQ) is still saved in the same round."""
    old_id, _ = former
    bank_id = add_former("BANK")
    requests = source(status=503, answers={"BANKQ": (200, PRICES)})
    mapped(monkeypatch, {"BANK": entry("BANKQ")})
    run_round(2)
    with session() as s:
        old, bank = s.get(models.LongPriceSeries, old_id), s.get(models.LongPriceSeries, bank_id)
        assert old.details["tiingo"]["outcome"] == "http_error"
        assert not long_prices.has_bars(s, old)
        assert bank.details["tiingo"]["outcome"] == "saved"
        assert bank.details["tiingo"]["listing"]["ticker"] == "BANKQ"
        assert tiingo_backfill.due(s, STAMP, END) == []
        retry = STAMP + timedelta(seconds=long_prices.config()["retry_seconds"])
        assert tiingo_backfill.due(s, retry, END) == ["OLD"]
    assert sorted(str(request.url).split("/")[-2] for request in requests[1:]) == [
        "BANKQ", "OLD"]


SESSIONS = (START, date(2024, 7, 2), date(2024, 7, 3), date(2024, 7, 5), END)


def _yahoo_series(row_id, days=SESSIONS, close=50):
    """A series Yahoo filled before it dropped the code: a bar on each of ``days``."""
    with session() as s, s.begin():
        row = s.get(models.LongPriceSeries, row_id)
        row.start_date, row.end_date = days[0], days[-1]
        row.complete_through = days[-1]
        row.fetched_at = STAMP - timedelta(days=1)
        row.details = {**row.details, "provider": "yfinance"}
        s.add_all(models.LongPriceBar(cache_id=row_id, session_date=day, open=close, high=close,
                                      low=close, close=close, volume=4, dividends=0, splits=0,
                                      status="VALID") for day in days)
        s.flush()
        long_prices.recount(s, row)


def test_a_complete_yahoo_series_gets_no_request_and_stays_readable(former, monkeypatch):
    """Saved bars holding every membership session: nothing to add, so no catalogue, no price
    request, no write; the series stays Yahoo's and a guest still reads it."""
    row_id, requests = former
    _yahoo_series(row_id)
    run_round(1)
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert row.details["tiingo"] == {"outcome": "covered"}
        assert tiingo_backfill.due(s, STAMP, END) == []
    assert requests == []
    assert sources(row_id) == dict.fromkeys(SESSIONS)
    monkeypatch.setattr(tiingo.settings(), "guest", True)
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert long_prices.local_series(s, row.security_id) is not None


@pytest.mark.parametrize(("days", "empty", "filled"), [
    ((END,), 5, True),
    ((END,), 4, False),      # not silent yet: Yahoo is still asked
    (SESSIONS[1:], 5, False),  # most of the history held: Yahoo's bars stay
])
def test_a_silent_series_left_with_its_last_bar_is_filled(former, days, empty, filled):
    """Yahoo answered OLD, just delisted, with its last bar alone, then without any: the
    series holds that bar, so it was never marked unavailable."""
    row_id, requests = former
    _yahoo_series(row_id, days, close=51)
    with session() as s, s.begin():
        row = s.get(models.LongPriceSeries, row_id)
        kept = {key: value for key, value in row.details.items()
                if key != long_prices.UNAVAILABLE}
        row.details = {**kept, long_prices.EMPTY_ANSWERS: empty}
        s.flush()
        assert tiingo_backfill.due(s, STAMP, END) == (["OLD"] if filled else [])
        assert tiingo_backfill.status(s, STAMP)["unchecked"] == (1 if filled else 0)
    if filled:
        run_round(1)
        with session() as s:
            assert tiingo_backfill.due(s, STAMP, END) == []
            assert tiingo_backfill.status(s, STAMP)["saved"] == 1
        assert set(sources(row_id)) == set(SESSIONS)
        assert set(sources(row_id).values()) == {"tiingo"}
    else:
        assert requests == []


@pytest.mark.parametrize("filled", [False, True])
def test_nested_memberships_are_covered_from_the_earliest_to_the_latest_day(former, filled):
    """An S&P 500 span from START to END and a Nasdaq-100 span inside it (07-02 to 07-03): the
    saved bars must hold every session from START to END. Missing the last two, the series
    is asked for and filled; holding them all, nothing is asked."""
    row_id, requests = former
    with session() as s, s.begin():
        s.add(models.IndexMembership(index_name="nasdaq100", ticker="OLD",
                                     joined_on=date(2024, 7, 2), removed_on=date(2024, 7, 4)))
    _yahoo_series(row_id, SESSIONS if filled else SESSIONS[:3])
    run_round(1)
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert row.details["tiingo"]["outcome"] == ("covered" if filled else "saved")
    assert len(requests) == (0 if filled else 2)
    assert len(sources(row_id)) == 5
    assert set(sources(row_id).values()) == ({None} if filled else {"tiingo"})


@pytest.mark.parametrize(("halted", "missing", "saved"), [
    # Only the checked halt missing, on the first or the last session: accepted.
    (START, (START,), True),
    (END, (END,), True),
    # An unchecked session missing beside it: refused; the saved bar and a guest's read stay.
    (START, (START, date(2024, 7, 3)), False),
    # But the last ones, within removal_grace_days: the last trade was before them.
    (END, (date(2024, 7, 5), END), True),
])
def test_a_checked_halt_excuses_only_itself_at_either_end(former, monkeypatch, source, halted,
                                                          missing, saved):
    row_id, _ = former
    lines = [line for line in PRICES.splitlines()
             if not any(line.startswith(str(day)) for day in missing)]
    requests = source(prices="\n".join(lines))
    mapped(monkeypatch, halts={"OLD": [str(halted)]})
    _yahoo_series(row_id, (date(2024, 7, 2),))
    run_round(1)
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert row.details["tiingo"]["outcome"] == ("saved" if saved else "incomplete_history")
    kept = sources(row_id)
    if saved:
        assert len(kept) == 5 - len(missing) and set(kept.values()) == {"tiingo"}
    else:
        assert kept == {date(2024, 7, 2): None}
        monkeypatch.setattr(tiingo.settings(), "guest", True)
        with session() as s:
            row = s.get(models.LongPriceSeries, row_id)
            assert long_prices.local_series(s, row.security_id) is not None
    assert len(requests) == 2


def test_an_answer_adding_no_session_replaces_nothing(former):
    """Removed six days after the last trade, the membership runs past the saved bars, so
    Tiingo is asked; its answer ends at the last trade and adds no session: the saved bars
    stay."""
    row_id, requests = former
    with session() as s, s.begin():
        s.scalar(select(models.IndexMembership)).removed_on = END + timedelta(days=6)
    _yahoo_series(row_id)
    run_round(1)
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert row.details["tiingo"]["outcome"] == "covered"
        assert "retry_at" not in row.details["tiingo"]
        assert s.get(models.LongPriceBar, (row_id, END)).close == 50
    assert sources(row_id) == dict.fromkeys(SESSIONS)
    assert len(requests) == 2


@pytest.mark.parametrize(("symbol", "outcome"), [
    ("BOTH", "ambiguous_listing"),   # two lasting listings over the membership
    ("SAME", "ambiguous_listing"),   # the same dates on two exchanges
    ("LIVE", "listing_active"),      # still trading: another company's, or a filled history
    ("BANK", "no_listing"),          # no listing of its own; BANKQ is another code
])
def test_a_member_without_evidence_of_its_listing_gets_no_bar(former, symbol, outcome):
    """The whole round: no price request, no bar, and the reason kept for a month."""
    old_id, requests = former
    with session() as s, s.begin():
        s.delete(s.get(models.LongPriceSeries, old_id))
    row_id = add_former(symbol)
    run_round(1)
    with session() as s:
        row = s.get(models.LongPriceSeries, row_id)
        assert row.details["tiingo"]["outcome"] == outcome
        assert not long_prices.has_bars(s, row)
        assert tiingo_backfill.due(s, STAMP, END) == []
    assert [str(request.url) for request in requests] == [tiingo.CATALOG]


def test_a_truncated_yahoo_answer_adds_sessions_only_on_the_saved_basis(former):
    """Yahoo answering a whole range with a few bars (``keep_saved``) adds the sessions the
    saved bars lack only where it shows the same basis on at least join_min_shared shared
    sessions; to bars Tiingo wrote, with fewer shared, it adds nothing."""
    row_id, _ = former
    run_round(1)
    later = date(2024, 7, 9)

    def answer(*closes):
        return {day: {"cache_id": row_id, "session_date": day, "open": close, "high": close,
                      "low": close, "close": close, "volume": Decimal(1), "dividends": 0,
                      "splits": 0, "status": "VALID", "reason": None, "provider": None}
                for day, close in closes}

    saved = [(day, Decimal(50)) for day in (START, date(2024, 7, 2), date(2024, 7, 3),
                                            date(2024, 7, 5))] + [(END, Decimal(51))]
    doubled = [(day, close * 2) for day, close in saved]
    with session() as s, s.begin():
        row = s.get(models.LongPriceSeries, row_id)
        assert long_prices.unjoinable(s, row, answer((later, Decimal(52))))
        assert long_prices.unjoinable(s, row, answer(*doubled, (later, Decimal(104))))
        # One shared close can agree by chance: at least join_min_shared are compared.
        assert long_prices.unjoinable(s, row, answer((END, Decimal(51)), (later, Decimal(52))))
        assert not long_prices.unjoinable(s, row, answer(*saved, (later, Decimal(52))))
        long_prices.keep_saved(s, row, answer((END, Decimal(51)), (later, Decimal(52))),
                               {END, later}, (5, START), later, "XNYS")
    assert later not in sources(row_id)
    with session() as s, s.begin():
        row = s.get(models.LongPriceSeries, row_id)
        long_prices.keep_saved(s, row, answer(*saved, (later, Decimal(52))),
                               {day for day, _ in saved} | {later}, (5, START), later, "XNYS")
    assert sources(row_id)[later] is None and sources(row_id)[END] == "tiingo"


def test_the_web_process_shows_the_workers_source_and_the_bars_kept(former, monkeypatch):
    """The web process is given whether the worker has a token, never the token: the row is
    the same in both processes before any request, once bars are saved, and after the token is
    removed and both restart. Counts are of the bars kept now: a deletion empties them, a
    refill or another failed check does not add to them or move the series."""
    from fastapi.testclient import TestClient
    from iirp.api.app import app

    row_id, _ = former
    client = TestClient(app, headers={"X-IIRP-Client": "web"})

    def page(token, flag):
        monkeypatch.setattr(tiingo.settings(), "tiingo_api_key", token)
        monkeypatch.setattr(tiingo.settings(), "tiingo_enabled", flag)
        body = client.get("/api/v1/long-prices/tiingo").json()
        assert "example" not in str(body)
        return {key: body[key] for key in ("enabled", "saved", "records", "unavailable",
                                           "unchecked")}

    web, worker = ("", True), ("example", False)
    first = {"enabled": True, "saved": 0, "records": 0, "unavailable": 0, "unchecked": 1}
    assert page(*web) == page(*worker) == first
    monkeypatch.setattr(tiingo.settings(), "tiingo_api_key", "example")
    run_round(1)
    filled = {"enabled": True, "saved": 1, "records": 5, "unavailable": 0, "unchecked": 0}
    assert page(*web) == page(*worker) == filled
    assert page("", False) == {**filled, "enabled": False}
    # Filled again: the same bars replaced, counted once.
    with session() as s, s.begin():
        row = s.get(models.LongPriceSeries, row_id)
        row.details = {**row.details, "tiingo": {**row.details["tiingo"], "retry_at": str(STAMP)}}
    monkeypatch.setattr(tiingo.settings(), "tiingo_api_key", "example")
    run_round(1)
    assert page(*worker) == filled
    # Checked again and found without a listing: its bars are still kept and counted.
    with session() as s, s.begin():
        tiingo_backfill._defer(s.get(models.LongPriceSeries, row_id), "no_listing")
    assert page(*worker) == filled
    with session() as s, s.begin():
        long_prices.manage(s, "all")
    assert page(*worker) == {**filled, "saved": 0, "records": 0, "unavailable": 1}


def test_settings_read_an_unset_flag_as_off(monkeypatch):
    from iirp.config import Settings

    for value, expected in (("", False), ("true", True)):
        monkeypatch.setenv("IIRP_TIINGO_ENABLED", value)
        assert Settings().tiingo_enabled is expected


def test_a_complete_series_is_counted_as_needing_nothing_while_it_holds_bars(former):
    """A series whose saved bars hold its membership: neither filled nor without history. Once
    the bars are deleted it is no longer complete; the deletion asks for nothing either."""
    from fastapi.testclient import TestClient
    from iirp.api.app import app

    row_id, requests = former
    client = TestClient(app, headers={"X-IIRP-Client": "web"})

    def page():
        body = client.get("/api/v1/long-prices/tiingo").json()
        return {key: body[key] for key in ("saved", "records", "covered", "unavailable",
                                           "unchecked")}

    _yahoo_series(row_id)
    run_round(1)
    assert requests == []
    assert page() == {"saved": 0, "records": 0, "covered": 1, "unavailable": 0, "unchecked": 0}
    with session() as s, s.begin():
        long_prices.manage(s, "all")
    assert page() == {"saved": 0, "records": 0, "covered": 0, "unavailable": 0, "unchecked": 0}
    run_round(1)
    assert requests == []
