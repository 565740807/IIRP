"""The idle-window lease: one holder, its turn by priority and share, giving way, expiry, fencing.

Uses a disposable iirp_v1_test_* database.
"""

from datetime import datetime, timedelta

import pytest
from iirp.analysis.calendar import ET
from iirp.db import session
from iirp.jobs import idle
from iirp.messages import UserError
from iirp.models import CollectionStrategy, SourcePoll

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

LEASE = idle.config()["lease"]
# A Wednesday night in the middle of the window: every test's lease times stay within one night
# whatever the wall clock reads (tonight's lease time resets at idle_morning, 04:00).
MIDNIGHT = datetime(2026, 10, 28, 23, 30, tzinfo=ET)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """The lease's own clock (``fence``, ``status``) reads the moment the test set."""
    current = {"at": MIDNIGHT}
    monkeypatch.setattr(idle, "now", lambda: current["at"])
    return current


def now():
    return idle.now()


@pytest.fixture
def specs(monkeypatch):
    found = {spec.key: spec for spec in (
        idle.IdleParticipant("first", 10, 0.5), idle.IdleParticipant("second", 20, 0.3),
        idle.IdleParticipant("third", 30))}
    monkeypatch.setattr(idle, "participants", lambda: found)
    return found


def ask(key, at, blocked=None):
    with session() as s, s.begin():
        return idle.claim(s, key, blocked=blocked, at=at)


def holder():
    with session() as s:
        return idle.status(s)["holder"]


def test_one_holder_at_a_time_and_a_higher_priority_takes_the_next_turn(specs):
    at = now()
    held = ask("third", at)
    assert held.token and holder() == "third"
    assert ask("second", at) == idle.Claim(None, "lease_held", idle.LEASE_WAIT)
    # Between rounds the holder sees a higher priority waiting and gives way at once.
    assert ask("third", at + timedelta(seconds=5)) == idle.Claim(None, "lease_queued", idle.LEASE_WAIT)
    assert holder() is None
    # The lower priority does not take the free lease ahead of the one waiting.
    assert ask("third", at + timedelta(seconds=6)).reason == "lease_queued"
    second = ask("second", at + timedelta(seconds=7))
    assert second.token and second.token != held.token and holder() == "second"


def test_a_waiter_that_stops_asking_no_longer_holds_the_others_back(specs):
    at = now()
    ask("third", at)
    ask("second", at)
    later = at + timedelta(seconds=LEASE["waiting_seconds"] + 1)
    assert ask("third", later).token


def test_a_holder_over_its_share_gives_way_after_its_turn(specs):
    at = now()
    assert ask("first", at).token
    turn = LEASE["turn_seconds"]
    # Renewed halfway through each lease, so its time counts.
    for step in range(1, turn // 250 + 1):
        assert ask("first", at + timedelta(seconds=250 * step)).token
    assert ask("second", at + timedelta(seconds=turn - 10)).reason == "lease_held"
    # Over its share (all of tonight's lease time) but within its turn: it keeps the lease.
    assert ask("first", at + timedelta(seconds=turn - 5)).token
    assert ask("first", at + timedelta(seconds=turn + 1)) == idle.Claim(None, "lease_share",
                                                                        idle.LEASE_WAIT)
    assert ask("second", at + timedelta(seconds=turn + 2)).token
    with session() as s:
        used = {row["key"]: row["used_seconds"] for row in idle.status(s)["participants"]}
    assert used["first"] == turn + 1 and used["second"] == 0


def test_the_holders_time_counts_toward_its_share_before_it_renews(specs, monkeypatch):
    at = now()
    turn = LEASE["turn_seconds"]
    for step in range(0, turn // 250 + 1):
        assert ask("first", at + timedelta(seconds=250 * step)).token
    ask("second", at + timedelta(seconds=turn - 10))
    assert ask("first", at + timedelta(seconds=turn + 1)).reason == "lease_share"
    taken = at + timedelta(seconds=turn + 2)
    assert ask("second", taken).token
    assert ask("first", taken + timedelta(seconds=390)).reason == "lease_held"
    monkeypatch.setattr(idle, "now", lambda: taken + timedelta(seconds=390))
    with session() as s:
        used = {row["key"]: row["used_seconds"] for row in idle.status(s)["participants"]}
    assert used["second"] == 390
    # 400 of 1,301 seconds is over its 0.3 share; both are over, so priority decides at once.
    assert ask("second", taken + timedelta(seconds=400)) == idle.Claim(None, "lease_queued",
                                                                       idle.LEASE_WAIT)


def test_outside_the_window_nobody_waits_and_the_holder_lets_go(specs):
    at = now()
    assert ask("second", at).token
    evening = datetime(2026, 10, 28, 11, 0, tzinfo=ET)
    with session() as s, s.begin():
        blocked = idle.rules(s, evening)
        assert blocked[0] == "outside_window"
        assert idle.claim(s, "second", blocked=blocked, at=at).token is None
        assert idle.claim(s, "first", blocked=blocked, at=at).reason == "outside_window"
    with session() as s:
        state = idle.status(s)
    assert state["holder"] is None
    assert not any(row["waiting"] for row in state["participants"])
    # A lower priority takes the free lease: no one outside the window holds it back.
    assert ask("third", at).token


@pytest.mark.parametrize("reason", ["io_pressure", "disk_low"])
def test_io_pressure_and_short_disk_make_the_holder_give_way(specs, monkeypatch, reason):
    at = now()
    assert ask("first", at).token
    monkeypatch.setattr(idle, "in_window", lambda at: True)
    pressure = 50.0 if reason == "io_pressure" else 1.0
    monkeypatch.setattr(idle, "io_pressure", lambda s: pressure)
    monkeypatch.setattr(idle, "disk_low", lambda s: reason == "disk_low")
    with session() as s, s.begin():
        blocked = idle.rules(s, at)
        assert blocked[0] == reason
        assert idle.claim(s, "first", blocked=blocked, at=at).reason == reason
    assert holder() is None


def test_a_busy_participant_still_counts_as_waiting(specs):
    at = now()
    assert ask("third", at).token
    assert ask("first", at, blocked=("sec_busy", idle.SEC_WAIT)).reason == "sec_busy"
    assert ask("third", at + timedelta(seconds=1)).reason == "lease_queued"


@pytest.mark.parametrize(("taken_at", "counted"), [
    (MIDNIGHT, LEASE["seconds"]),
    # Taken over just after the night closes: the crashed holder's time belongs to the night
    # before, and the new night starts from nothing.
    (datetime(2026, 10, 29, 4, 5, tzinfo=ET), 0),
    (datetime(2026, 10, 29, 4, 15, tzinfo=ET), LEASE["seconds"]),
    (datetime(2026, 10, 29, 3, 59, tzinfo=ET), LEASE["seconds"]),
])
def test_an_expired_lease_is_taken_over_and_the_old_token_is_fenced_out(specs, clock, taken_at,
                                                                         counted):
    clock["at"] = taken_at
    start = now() - timedelta(seconds=LEASE["seconds"] + 1)
    stale = ask("first", start).token
    taken = ask("third", now()).token
    assert taken and taken != stale
    with session() as s:
        with pytest.raises(idle.LeaseLost):
            idle.fence(s, stale)
        with pytest.raises(idle.LeaseLost):
            idle.fence(s, None)
        idle.fence(s, taken)
        # The holder that crashed counted its time only up to its lease's end.
        used = {row["key"]: row["used_seconds"] for row in idle.status(s)["participants"]}
    assert used["first"] == counted


def test_a_lease_about_to_end_refuses_writes_until_renewed(specs):
    at = now() - timedelta(seconds=LEASE["seconds"] - LEASE["fence_margin_seconds"] + 5)
    token = ask("first", at).token
    with session() as s:
        with pytest.raises(idle.LeaseLost):
            idle.fence(s, token)
    with session() as s, s.begin():
        assert idle.hold(s, "first") == token
    with session() as s:
        idle.fence(s, token)


def test_the_backup_holds_the_window_from_before_it_is_due(specs, monkeypatch):
    found = {**specs, "backup": idle.IdleParticipant("backup", 1, active=idle._backup_active)}
    monkeypatch.setattr(idle, "participants", lambda: found)
    at = now()
    assert ask("first", at).token
    prepare = idle.config()["participants"]["backup"]["prepare_seconds"]
    with session() as s, s.begin():
        s.merge(CollectionStrategy(key="backup", enabled=True, options={},
                                   next_run_at=at + timedelta(seconds=prepare + 60)))
    assert ask("first", at + timedelta(seconds=1)).token
    with session() as s, s.begin():
        s.get(CollectionStrategy, "backup").next_run_at = at + timedelta(seconds=prepare - 60)
    assert ask("first", at + timedelta(seconds=2)).reason == "lease_queued"
    assert ask("third", at + timedelta(seconds=3)).reason == "lease_queued"
    assert holder() is None
    # Due longer ago than that with no backup job: the schedule stopped, the window is not held.
    with session() as s, s.begin():
        s.get(CollectionStrategy, "backup").next_run_at = at - timedelta(seconds=prepare + 60)
    assert ask("third", at + timedelta(seconds=4)).token


def test_the_status_gives_each_reason_with_when_it_began(specs):
    at = now()
    ask("third", at)
    ask("second", at + timedelta(seconds=1))
    ask("first", at + timedelta(seconds=2), blocked=("outside_window", 60))
    with session() as s, s.begin():
        idle.release(s, "third", at=at + timedelta(seconds=3))
        state = idle.status(s)
        row = s.get(SourcePoll, idle.KEY)
    reasons = {item["key"]: (item["reason"], item["reason_at"]) for item in state["participants"]}
    assert reasons["second"] == ("lease_held", (at + timedelta(seconds=1)).isoformat())
    assert reasons["first"] == ("outside_window", (at + timedelta(seconds=2)).isoformat())
    assert reasons["third"][0] is None and state["holder"] is None
    assert row.lease_token is None
    assert [item["key"] for item in state["participants"]] == ["first", "second", "third"]


def test_participants_register_once():
    with pytest.raises(UserError):
        idle.IdleParticipant("share", 1, share=1.5)
    keys = list(idle.participants())
    assert {"backup", "long_prices"} <= set(keys) and len(keys) == len(set(keys))
