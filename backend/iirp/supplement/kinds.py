"""The kinds of supplement and whether each is used.

A kind gives its built-in prompt defaults (one per language), the day they last
changed, the tables an import saves into and how many items one prompt names at most
(``batch``; more chosen items are named over several prompts). ``dividends`` and ``index_dates`` are
built in; an optional package adds its own kinds through its ``extension`` module as
``SUPPLEMENT_KINDS``, a tuple of ``Kind``, and serves their kind-specific routes itself:
its filled prompt names one batch (``iirp.supplement.choice``) chosen from filters or a
batch number, never a list of every chosen item, and its paste routes are declared as
pastes in ``REQUEST_LIMITS``.
Prompt templates, imports and the use setting are shared.

Whether a kind is used is saved in ``user_preferences.values.supplement.<kind>``,
shared by every browser; without a saved choice it is used.
"""
from dataclasses import dataclass
from datetime import datetime

from iirp.messages import NotFoundError


@dataclass(frozen=True)
class Kind:
    key: str
    defaults: dict  # language -> built-in prompt
    defaults_changed: datetime
    # Tables whose rows an import saved (each has ``import_id``), counted before deleting.
    tables: tuple = ()
    # The most items one filled prompt names, so one AI answer can cover them all.
    batch: int = 50


def kinds() -> dict[str, Kind]:
    from iirp.extensions import provided
    from iirp.supplement.prompts import DIVIDENDS, INDEX_DATES

    return {kind.key: kind for kind in (DIVIDENDS, INDEX_DATES, *provided("SUPPLEMENT_KINDS"))}


def kind(key: str) -> Kind:
    found = kinds().get(key)
    if found is None:
        raise NotFoundError("supplement.kind_unknown", kind=key)
    return found


KEY = "supplement"


def used(s, key: str) -> bool:
    from iirp import stored_preferences

    row = stored_preferences.saved(s)
    saved = ((row.values or {}).get(KEY) or {}) if row else {}
    return saved.get(key) is not False


def set_used(s, key: str, value: bool) -> bool:
    from iirp.jobs.batches import defaults
    from iirp.models import Preferences

    kind(key)
    defaults(s)
    row = s.get(Preferences, 1, with_for_update=True)
    row.values = {**row.values, KEY: {**(row.values.get(KEY) or {}), key: value}}
    row.version += 1
    return value
