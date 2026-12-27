"""Product preferences and automatic-update strategies."""

import logging

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from iirp import stored_preferences
from iirp.db import session
from iirp.jobs.batches import control_batch, defaults, product_preferences
from iirp.jobs.strategy_failures import clear_failures
from iirp.messages import NotFoundError, UserError
from iirp.models import (
    Batch,
    CollectionStrategy,
    Preferences,
    now,
)

# The strategies whose switch pauses their batches and, on again, resumes them; and the option
# that lists those batches until each has resumed. An earlier version listed the long price ones.
SOURCES = ("sec", "market")
SWITCH_PAUSED, LONG_PAUSED = "paused_batches", "paused_long_batches"


def _public(values):
    """Only the product contract is exposed; unknown partitions stay stored."""
    return {key: value for key, value in values.items() if key in product_preferences()}


def get_preferences():
    with session() as s:
        p = stored_preferences.saved(s)
        return {
            "values": _public(p.values) if p else product_preferences(),
            "version": p.version if p else 1,
        }


def update_preferences(values):
    with session() as s, s.begin():
        defaults(s)
        p = s.get(Preferences, 1, with_for_update=True)
        previous = {**product_preferences(), **p.values}
        p.values = {**previous, **_public(values)}
        p.version += 1
        # Fence old automatic demands when their saved boundary is no longer wanted.
        stop_history = not p.values["automatic_history"] or (
            p.values["history_months"] < previous["history_months"]
        )
        ids = (
            list(
                s.scalars(
                    select(Batch.id).where(
                        Batch.kind == "sec_history",
                        Batch.trigger == "automatic",
                        Batch.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT", "PARTIAL")),
                    )
                )
            )
            if stop_history
            else []
        )
        policy = s.get(CollectionStrategy, "sec", with_for_update=True)
        if policy.enabled:
            policy.next_run_at = now()
        result = {"values": _public(p.values), "version": p.version}
    for identifier in ids:
        control_batch(identifier, "cancel", view=False)
    return result


def get_strategies():
    from iirp.jobs.providers import SEC_USER_AGENT_HINT, sec_configured

    blocked = {} if sec_configured() else {"sec": SEC_USER_AGENT_HINT}
    with session() as s:
        return {
            "items": [
                {
                    **{
                        k: getattr(p, k)
                        for k in ("key", "enabled", "version", "options", "next_run_at", "last_run_at")
                    },
                    "blocked_reason": blocked.get(p.key),
                }
                for p in s.scalars(select(CollectionStrategy).order_by(CollectionStrategy.key))
            ]
        }


def update_strategy(key, enabled):
    """Turn a strategy on or off. Off pauses its automatic batches and guests' background ones;
    on again, exactly those resume (``resume_switched``), not one the user paused."""
    with session() as s, s.begin():
        defaults(s)
        p = s.get(CollectionStrategy, key, with_for_update=True)
        if not p:
            raise NotFoundError("preference.not_found")
        ids = (
            list(
                s.scalars(
                    select(Batch.id).where(
                        Batch.policy_key == key,
                        # Guests' work in the background (``iirp.guest.requests``) pauses with
                        # the owner's automatic work of the same strategy, and resumes with it.
                        Batch.trigger.in_(("automatic", "guest")),
                        Batch.status.in_(("QUEUED", "RUNNING", "RETRY_WAIT")),
                    )
                )
            )
            if not enabled
            else []
        )
        # Turned off twice, or on before every batch had paused: the earlier ones stay listed.
        paused = switch_paused(p) + ids if key in SOURCES else []
        p.enabled = enabled
        # A streak from before the toggle says nothing about the next runs.
        p.options = _listing({**clear_failures(p.options), "user_controlled": True}, paused)
        p.version += 1
        p.next_run_at = now() if enabled else None
    for batch_id in ids:
        control_batch(batch_id, "pause", view=False)
    if enabled or ids and _on_again(key, ids):
        try:
            resume_switched()
        except DBAPIError as exc:  # The switch is on; the scheduler resumes the rest.
            logging.warning("batches not resumed with their strategy type=%s", type(exc).__name__)
    return get_strategies()


def _on_again(key, ids):
    """After off paused ``ids`` one by one: whether the switch was turned on meanwhile (another
    tab). That found some of them not paused yet and took them off its list; they go back on."""
    with session() as s, s.begin():
        policy = s.get(CollectionStrategy, key, with_for_update=True)
        if policy.enabled and key in SOURCES:
            policy.options = _listing(policy.options, switch_paused(policy) + ids)
            policy.version += 1  # A resume under way leaves this list alone.
        return policy.enabled


def switch_paused(policy):
    """The batches the strategy's switch paused and has yet to resume."""
    return list(policy.options.get(SWITCH_PAUSED) or policy.options.get(LONG_PAUSED) or [])


def _listing(options, paused):
    kept = {key: value for key, value in options.items() if key not in (SWITCH_PAUSED, LONG_PAUSED)}
    return {**kept, SWITCH_PAUSED: list(dict.fromkeys(paused))} if paused else kept


def resume_switched():
    """Resume the batches their strategy's switch paused, once it is on again.

    A batch whose running job has yet to stop cannot resume and stays listed; the scheduler asks
    again every round, also after a restart. One the user resumed or cancelled meanwhile only
    leaves the list. A database error is raised once the other batches have been asked.
    """
    with session() as s:
        waiting = [(policy.key, policy.version, listed) for policy in s.scalars(
            select(CollectionStrategy).where(CollectionStrategy.key.in_(SOURCES),
                                             CollectionStrategy.enabled.is_(True)))
                   if (listed := switch_paused(policy))]
    failed = None
    for key, version, listed in waiting:
        settled = set()
        for identifier in listed:
            try:
                if _resumed(identifier):
                    settled.add(identifier)
            except DBAPIError as exc:
                failed = exc
        if not settled:
            continue
        with session() as s, s.begin():
            policy = s.get(CollectionStrategy, key, with_for_update=True)
            if policy.version == version:  # Turned off meanwhile, the list is the switch's again.
                policy.options = _listing(policy.options, [
                    identifier for identifier in switch_paused(policy) if identifier not in settled])
    if failed:
        raise failed


def _resumed(identifier):
    """Resume one batch still paused; whether it no longer waits to be resumed."""
    with session() as s:
        batch = s.get(Batch, identifier)
        if batch is None or batch.requested_action != "pause":
            return True
        if batch.status != "PAUSED":
            return False
    try:
        control_batch(identifier, "resume", view=False)
    except UserError:  # Its state changed meanwhile; the next round reads it again.
        return False
    return True


def preference_section(s, key):
    """Read an installed owner's partition without exposing other JSON partitions."""
    from iirp.extensions import provided

    if key not in provided("PREFERENCE_SECTIONS"):
        raise NotFoundError("preference.not_found")
    row = stored_preferences.saved(s)
    return (row.values or {}).get(key) if row else None
