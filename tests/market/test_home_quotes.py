"""Home strip freshness (live / closed / delayed) is judged at read time; no database or Yahoo."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from iirp.config import refresh
from iirp.market.reads import _quote_freshness
from iirp.messages import decode

SESSION = {"start": "2026-10-07T13:30:00+00:00", "end": "2026-10-07T20:00:00+00:00"}


def quote(fetched, status="DELAYED", session=SESSION):
    return {"fetched_at": fetched, "status": status, "session": session}


def at(text):
    return datetime.fromisoformat(text)


@pytest.mark.parametrize(("fetched", "current", "status", "state", "code"), [
    ("2026-10-07T15:00:00+00:00", "2026-10-07T15:01:00+00:00", "DELAYED", "live", None),
    ("2026-10-07T15:00:00+00:00", "2026-10-07T15:04:00+00:00", "DELAYED", "delayed", "home.quote.overdue"),
    ("2026-10-07T15:00:00+00:00", "2026-10-07T15:01:00+00:00", "STALE", "delayed", "quote.delay.stale"),
    ("2026-10-07T19:50:00+00:00", "2026-10-07T21:00:00+00:00", "DELAYED", "delayed", "home.quote.close_pending"),
    ("2026-10-07T20:40:00+00:00", "2026-10-08T01:00:00+00:00", "CLOSED", "closed", None),
    ("2026-10-07T08:00:00+00:00", "2026-10-07T08:01:00+00:00", "CLOSED", "closed", None),
])
def test_freshness_states(fetched, current, status, state, code):
    result, reason = _quote_freshness(quote(fetched, status), None, at(current))
    assert result == state
    assert (decode(reason)["code"] if reason else None) == code


def test_a_failed_refresh_after_the_last_fetch_explains_the_delay():
    failure = SimpleNamespace(updated_at=at("2026-10-07T15:00:30+00:00"), error="Yahoo cooling down")
    assert _quote_freshness(quote("2026-10-07T15:00:00+00:00"), failure, at("2026-10-07T15:01:00+00:00")) == (
        "delayed", "Yahoo cooling down")
    older = SimpleNamespace(updated_at=at("2026-10-07T14:00:00+00:00"), error="old")
    assert _quote_freshness(quote("2026-10-07T15:00:00+00:00"), older, at("2026-10-07T15:01:00+00:00"))[0] == "live"


def test_overdue_threshold_and_browser_intervals_come_from_the_config_file():
    cadence = refresh()
    assert cadence["quotes"]["overdue_seconds"] == 180
    assert cadence["sec"]["session_seconds"] == 60 and cadence["quotes"]["extended_seconds"] == 300
    assert set(cadence["browser"]) == {"home_poll_seconds", "feed_poll_seconds", "ensure_seconds",
                                       "overview_poll_seconds"}
    assert cadence["browser"]["overview_poll_seconds"] >= cadence["sec"]["session_seconds"]
    fetched = datetime(2026, 10, 7, 15, tzinfo=timezone.utc)
    reason = _quote_freshness(quote(fetched.isoformat()), None, fetched + timedelta(seconds=181))[1]
    assert decode(reason) == {"code": "home.quote.overdue", "params": {"minutes": 3}}


def test_the_delay_threshold_follows_the_scheduled_refresh_interval():
    # Gold futures after the US close refresh every 5 minutes: 6 minutes is on time,
    # more than twice the interval is late.
    fetched = datetime(2026, 10, 7, 21, tzinfo=timezone.utc)
    session = {"start": "2026-10-06T22:00:00+00:00", "end": "2026-10-07T21:00:00+00:00"}
    gold = {**quote(fetched.isoformat(), session={**session, "end": "2026-10-07T22:00:00+00:00"}),
            "next_refresh_at": (fetched + timedelta(minutes=5)).isoformat()}
    assert _quote_freshness(gold, None, fetched + timedelta(minutes=6)) == ("live", None)
    state, reason = _quote_freshness(gold, None, fetched + timedelta(minutes=11))
    assert state == "delayed" and decode(reason) == {"code": "home.quote.overdue", "params": {"minutes": 10}}
    # A one-minute cadence keeps the 3-minute floor.
    index = {**quote("2026-10-07T15:00:00+00:00"), "next_refresh_at": "2026-10-07T15:01:00+00:00"}
    assert _quote_freshness(index, None, at("2026-10-07T15:02:30+00:00"))[0] == "live"
    assert _quote_freshness(index, None, at("2026-10-07T15:03:30+00:00"))[0] == "delayed"


FRIDAY = {"start": "2026-12-11T14:30:00+00:00", "end": "2026-12-11T21:00:00+00:00"}


@pytest.mark.parametrize(("current", "state"), [
    # The same evening, the weekend and Monday before the close: Friday is the last closed session.
    ("2026-12-11T22:00:00+00:00", "closed"),
    ("2026-12-12T16:00:00+00:00", "closed"),
    ("2026-12-14T13:00:00+00:00", "closed"),
    # Monday's close and the next Saturday: later sessions have closed since.
    ("2026-12-14T21:30:00+00:00", "delayed"),
    ("2026-12-19T16:00:00+00:00", "delayed"),
])
def test_a_quote_of_an_older_session_than_the_last_closed_one_is_delayed(current, state):
    result, reason = _quote_freshness(quote("2026-12-11T21:43:00+00:00", "CLOSED", FRIDAY), None, at(current))
    assert result == state
    if state == "delayed":
        assert decode(reason) == {"code": "home.quote.old_session", "params": {"day": "2026-12-11"}}
    else:
        assert reason is None


def test_a_futures_quote_of_the_last_closed_session_stays_closed_after_the_stock_close():
    # Gold's session ends at 18:00 ET, after the exchange's 16:00 close the same day.
    gold = quote("2026-12-18T23:05:00+00:00", "CLOSED",
                 {"start": "2026-12-17T23:00:00+00:00", "end": "2026-12-18T23:00:00+00:00"})
    assert _quote_freshness(gold, None, at("2026-12-19T16:00:00+00:00")) == ("closed", None)
    state, reason = _quote_freshness(gold, None, at("2026-12-21T21:30:00+00:00"))
    assert state == "delayed" and decode(reason)["code"] == "home.quote.old_session"
