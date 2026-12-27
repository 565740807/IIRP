"""The automatic update switches pause what they started and resume exactly that."""
from datetime import timedelta

import pytest
from iirp.db import session
from iirp.jobs import planner, preferences
from iirp.jobs.auto_update import ensure_fresh
from iirp.jobs.batches import _create, control_batch
from iirp.jobs.preferences import SWITCH_PAUSED, update_strategy
from iirp.jobs.queue import claim, fenced
from iirp.jobs.schedule import schedule_tick
from iirp.models import Batch, CollectionStrategy, SourcePoll, now
from iirp.sec import poll

from tests.jobs.test_lifecycle import clean_lifecycle, collection, lifecycle_database  # noqa: F401


@pytest.fixture(autouse=True)
def sec_contact(monkeypatch):
    for module in ("auto_update", "schedule", "providers"):
        monkeypatch.setattr(f"iirp.jobs.{module}.sec_configured", lambda: True)


def state(identifier):
    with session() as s:
        return s.get(Batch, identifier).status


def listed(key):
    with session() as s:
        return s.get(CollectionStrategy, key).options.get(SWITCH_PAUSED)


def market_batch(symbol="SYNTH", **params):
    with session() as s, s.begin():
        batch, _ = _create(s, {**collection(tickers=[symbol]), **params},
                           trigger="automatic", policy_key="market")
        return batch.id


def test_sec_updates_go_on_after_the_switch_was_off():
    """The day's filing demand was left paused, and a paused demand is neither polled nor
    followed by the next day's: no filing arrived again until someone resumed that task."""
    first = ensure_fresh({"reason": "open", "sources": ["sec"]})["batch_ids"][0]
    planner.plan_tick()
    update_strategy("sec", False)
    assert state(first) == "PAUSED" and listed("sec") == [first]
    with session() as s, s.begin():
        s.merge(SourcePoll(source="sec_latest", next_poll_at=now(), updated_at=now()))
    assert poll.claim() is None  # Off: nothing is asked of SEC.
    update_strategy("sec", True)
    assert state(first) != "PAUSED" and listed("sec") is None
    with session() as s, s.begin():
        s.get(SourcePoll, "sec_latest").next_poll_at = now()
        s.get(Batch, first).created_at = now() - timedelta(days=2)
    assert poll.claim() is not None
    # Switched on again on a later day, a new demand follows the resumed one.
    assert ensure_fresh({"reason": "scheduler", "sources": ["sec"]})["batch_ids"] != [first]


@pytest.mark.parametrize("params", [{"long_prices": True}, {}])
def test_turned_off_twice_still_resumes_what_the_first_paused(params):
    identifier = market_batch(**params)
    update_strategy("market", False)
    update_strategy("market", False)
    assert state(identifier) == "PAUSED"
    update_strategy("market", True)
    assert state(identifier) == "QUEUED" and listed("market") is None


def test_turned_on_before_a_running_job_stopped_resumes_once_it_has():
    identifier = market_batch()
    planner.plan_tick()
    running = claim({"market_identity"})
    update_strategy("market", False)
    assert state(identifier) == "PAUSE_REQUESTED"
    update_strategy("market", True)  # Used to answer with an error and forget the batch.
    assert state(identifier) == "PAUSE_REQUESTED" and listed("market") == [identifier]
    assert not fenced(running)  # The job stops.
    planner.plan_tick()
    schedule_tick()
    assert state(identifier) == "QUEUED" and listed("market") is None


def test_only_what_the_switch_paused_resumes():
    mine, cancelled, switched = (market_batch(symbol) for symbol in ("AAA", "BBB", "CCC"))
    control_batch(mine, "pause")
    update_strategy("market", False)
    assert set(listed("market")) == {cancelled, switched}
    control_batch(cancelled, "cancel")
    update_strategy("market", True)
    assert [state(identifier) for identifier in (mine, cancelled, switched)] == [
        "PAUSED", "CANCELLED", "QUEUED"]
    assert listed("market") is None


def test_batches_an_earlier_version_listed_resume():
    identifier = market_batch(long_prices=True)
    update_strategy("market", False)
    with session() as s, s.begin():
        policy = s.get(CollectionStrategy, "market")
        policy.options = {"user_controlled": True, "paused_long_batches": [identifier]}
    update_strategy("market", True)
    assert state(identifier) == "QUEUED"
    with session() as s:
        assert s.get(CollectionStrategy, "market").options == {"user_controlled": True}


@pytest.mark.parametrize("running", [False, True])
def test_turned_on_from_another_tab_while_off_pauses_the_batches(monkeypatch, running):
    """Off commits, then pauses batch by batch. On in between found the batches not paused yet
    and forgot them; they stayed paused although the switch was on."""
    first, second = market_batch("AAA"), market_batch("BBB")
    if running:
        planner.plan_tick()
        jobs = [claim({"market_identity"})]
    asked = []

    def control(identifier, action, **options):
        if action == "pause" and not asked:
            asked.append(identifier)
            update_strategy("market", True)
        return control_batch(identifier, action, **options)

    monkeypatch.setattr(preferences, "control_batch", control)
    shown = update_strategy("market", False)["items"]
    assert next(item["enabled"] for item in shown if item["key"] == "market")
    if running:
        assert "PAUSE_REQUESTED" in {state(first), state(second)} and len(listed("market")) == 1
        assert not fenced(jobs[0])  # The job stops.
        planner.plan_tick()
        schedule_tick()
    assert {state(first), state(second)} <= {"QUEUED", "RUNNING"} and listed("market") is None
