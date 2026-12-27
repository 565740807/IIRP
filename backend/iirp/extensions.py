"""Optional feature packages.

A subpackage of ``iirp`` that has an ``extension`` module is an optional
feature: a checkout may leave the whole package out. The application, the
worker, the scheduler and migrations ask this module what is installed instead
of importing such a feature directly, so nothing else changes when it is absent.

An ``extension`` module may define:

- ``ROUTERS``: FastAPI routers to mount on the application;
- ``MIGRATIONS``: a directory of Alembic revisions on its own branch;
- ``MODELS``: the module that declares its tables (imported for migrations);
- ``JOBS``: job kind → ``(lane, handler, title)``; the worker claims each kind
  in its lane (one job at a time) and calls ``handler(job, stopping)``;
- ``schedule(s)``: called by the scheduler tick inside its transaction;
- ``SOURCE_POLLS``: ``PollSpec`` entries; the worker runs a due poll in a slot of its
  lane, after the SEC latest poll, the way it runs that poll (off the coordinator thread);
- ``COMPANY_SIZES``: ``SizeReader`` entries, called by the company-size job with the values it
  has just saved, in its fenced transaction (``market.company_size.persist``);
- ``BACKUP_DATA_EXCLUDED``: table names that backups keep as structure only, without rows
  (``scripts/backup.py``); a restore has them empty;
- ``HEALTH_GROUPS``: callables ``(s, current)`` giving the feature's own system health
  groups (the dictionaries of ``iirp.api.health``), read in the health check's session;
- ``IDLE_PARTICIPANTS``: ``iirp.jobs.idle.IdleParticipant`` entries; background work that
  runs only in the idle window and takes its turn on the idle-window lease;
- ``WATCHLIST_COVERED_FILINGS``: callables ``(s, since, at)`` giving the accession numbers
  of SEC filings that the feature's own watchlist marks show (``since``: watched code →
  start of its news), so the public Insider mark does not count them again;
- ``OVERVIEW_BLOCKS``: ``OverviewBlock`` entries, a block of a stock's overview that the
  worker reads ahead for each watched company (``iirp.overview_snapshots``).
- ``RETAINED_TICKERS``: callables ``(s)`` giving stock codes whose daily prices the feature
  needs kept long-term; the long-term store keeps them like watched codes
  (``market.long_prices.reconcile``), also after they leave the watchlist.
- ``RETAINED_SERIES``: callables ``(s)`` giving ``KeptSeries`` entries, daily market series the
  feature keeps long-term from a year of its own (indexes, futures, currencies, crypto, foreign
  listings as well as stocks); kept like ``RETAINED_TICKERS``, on NYSE sessions only.
- ``LISTED_SPANS``: callables ``(s)`` giving, for codes the feature keeps that are not the
  product's own current or past index members, the index spans of their company (code →
  ``[[first day, last day or None], ...]``, ISO dates); when Yahoo has no prices for such a code,
  a stand-in source may fill it if its listing covers every span (``market.tiingo_backfill``).
- ``FOLLOWED_TICKERS``: callables ``(s)`` giving the stock codes the owner follows now in the
  feature, for work that puts the owner's stocks first besides the watchlist.
- ``COMING_EVENTS``: callables ``(s, start, end)`` giving the owner's own dated events between
  two days for the known market dates (dictionaries with ``day``, ``kind``, ``symbol``,
  ``issuer_id`` and ``time``, US Eastern ``HH:MM`` or None); none in a guest process.
- ``STORY_ACTIONS``: ``StoryAction`` entries, kinds of item an AI submission may carry besides
  those of the feature that receives it, each checked and written by its feature in the
  submission's transaction.
- ``CALENDAR_EVENT_GROUPS``: ``iirp.analysis.calendar_events.EventGroup`` entries, a group of
  calendar events of the feature's own, listed after the built-in groups on the calendar events
  page; their names are in the feature's locales (``ui.analysis.calendar.group.<key>`` and
  ``ui.analysis.calendar.event.<key>``, and ``ui.analysis.calendar.detail.mark.<kind>`` for the
  kinds of day its windows mark; entry keys so they load with the page).
- ``KNOWN_DATES``: callables ``(start, end)`` giving the official dates the feature keeps
  between two days, for a feature that lists coming events: dictionaries with a ``key`` of
  their own, ``kind``, ``day``, ``time`` (US Eastern ``HH:MM``, or None) and ``source`` (a link).
- ``NOTICE_*``: what a feature tells the other features; the module that carries it, when
  installed, describes each.
- ``GUEST_PRIVATE_TABLES``: table names the read-only guest role never reads (``iirp.dbroles``),
  such as keys and the owner's own records. While a feature with ``MODELS`` leaves it out,
  every table of its models is private; ``()`` makes all of them readable.
- ``GUEST_PREFERENCE_SECTIONS``: top-level sections of ``user_preferences`` that guests read
  (``guest.preferences``); every other section is absent there, and its default applies.
- ``GUEST_SANDBOX_TABLES``: the feature's tables that hold guests' saved data (``iirp.guest``),
  which the guest role may write; each has a ``sandbox_id`` referencing ``guest_sandbox``
  (``ON DELETE CASCADE``) and row-level security limiting it to the guest's own sandbox.
- ``GUEST_SECURED_TABLES``: ``SecuredTable`` entries, the feature's shared tables whose row-level
  security shows guests only their own rows (``iirp.dbroles``), checked before a guest process
  serves.
"""

import importlib
import importlib.util
import os
import pkgutil
import re
import shutil
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Callable

from fastapi.routing import iter_route_contexts
from starlette.routing import compile_path

import iirp
from iirp.config import ROOT
from iirp.messages import NotFoundError, UserError


@cache
def installed() -> tuple:
    found = []
    for info in sorted(pkgutil.iter_modules(iirp.__path__), key=lambda item: item.name):
        name = f"iirp.{info.name}.extension"
        if info.ispkg and importlib.util.find_spec(name) is not None:
            found.append(importlib.import_module(name))
    return tuple(found)


def routers(existing=()) -> list:
    """Reject duplicate route matchers before mounting any optional routers.

    Parameter names do not distinguish routes; HTTP methods and parameter
    converters do. The application supplies its already mounted routes.
    """
    found = [router for module in installed() for router in getattr(module, "ROUTERS", ())]
    seen = set()
    for route in iter_route_contexts([*existing, *(route for router in found for route in router.routes)]):
        matcher = re.sub(r"\(\?P<[^>]+>", "(?:", compile_path(route.path)[0].pattern)
        for method in getattr(route, "methods", None) or ("WEBSOCKET",):
            key = (matcher, method)
            if key in seen:
                raise UserError("extensions.registration_conflict", registration="route",
                                key=f"{method} {route.path}")
            seen.add(key)
    return found


def jobs(core=()) -> dict:
    """Each kind has one owner, and so has each lane of a feature's own; an owner's jobs may share
    its lane. Several features may put kinds in a built-in lane, such as Yahoo's.

    The worker supplies its built-in kinds, which no feature may take over.
    """
    from iirp.jobs.registry import CORE_LANES

    found, lanes, taken = {}, {}, set(core)
    for module in installed():
        for kind, spec in getattr(module, "JOBS", {}).items():
            if kind in found or kind in taken:
                raise UserError("extensions.registration_conflict", registration="job", key=kind)
            lane, _handler, _title = spec
            if lane not in CORE_LANES and lanes.get(lane, module) is not module:
                raise UserError("extensions.registration_conflict", registration="lane", key=lane)
            lanes[lane] = module
            found[kind] = spec
    return found


def schedules() -> list:
    return [module.schedule for module in installed() if hasattr(module, "schedule")]


def load_models() -> None:
    for module in installed():
        if hasattr(module, "MODELS"):
            importlib.import_module(module.MODELS)


def version_locations() -> list[str]:
    extra = [str(Path(module.MIGRATIONS)) for module in installed() if hasattr(module, "MIGRATIONS")]
    return [str(ROOT / "migrations/versions"), *extra]


def alembic_config(cmd_opts=None):
    """``alembic.ini`` with the revision directories of every installed feature."""
    from alembic.config import Config

    config = Config(str(ROOT / "alembic.ini"), cmd_opts=cmd_opts)
    # alembic.ini sets path_separator = os.
    config.set_main_option("version_locations", os.pathsep.join(version_locations()))
    return config


def migration_heads() -> set[str]:
    from alembic.script import ScriptDirectory

    return set(ScriptDirectory.from_config(alembic_config()).get_heads())


@dataclass(frozen=True)
class OverviewBlock:
    """A watched company's overview block read ahead under ``key``: ``read(s, symbol, at)`` is
    what a request finishes (JSON-able), ``inputs(s, symbol, at)`` what that read takes from
    storage, as JSON: equal inputs give an equal read. ``symbol`` is the stock's code as the
    company's first listed one, upper case with ``-`` for ``.``."""
    key: str
    read: Callable
    inputs: Callable


@dataclass(frozen=True)
class KeptSeries:
    """A daily series a feature keeps long-term (``RETAINED_SERIES``).

    ``code`` is the source's own code (``^VIX``, ``GC=F``, ``JPY=X``), used as written. Its bars
    are kept from January 1 of ``first_year`` when that is before the configured history start
    (a year before the source's first bar keeps all the source has), on NYSE sessions only.
    ``calendar`` names the exchange calendar the code itself trades on (an ``exchange_calendars``
    name such as ``XTKS``): an NYSE session that is not one of its sessions has no bar to expect.
    """
    code: str
    first_year: int
    calendar: str | None = None


@dataclass(frozen=True)
class JobSpec:
    """An operation runs outside transactions; persist runs only inside the lease fence.

    A direct handler owns that same responsibility itself. Existing handler tuples
    remain supported. Evidence lifetimes and deadlines use the existing defaults.
    ``failed(s, job, error)`` runs inside the same fence when a split unit ends
    FAILED, so the source's own status records failures that never reach persist.
    """
    lane: str
    title: str
    operation: Callable | None = None
    persist: Callable | None = None
    handler: Callable | None = None
    provider: str | Callable | None = None
    timeout: float = 110
    discovery_evidence: bool = False
    failed: Callable | None = None

    def __post_init__(self):
        direct = callable(self.handler) and self.operation is None and self.persist is None
        split = self.handler is None and callable(self.operation) and callable(self.persist)
        if not self.lane or not (direct or split) or not 0 < self.timeout <= 110:
            raise UserError("extensions.registration_conflict", registration="job_spec", key=self.lane)

    def __iter__(self):
        return iter((self.lane, self.handler, self.title))

    def __getitem__(self, index):
        return tuple(self)[index]


@dataclass(frozen=True)
class TickSpec:
    """One coordinator-local timer. Its callback owns its transactions, never network IO."""
    key: str
    callback: Callable
    interval: float
    initial: object = None

    def __post_init__(self):
        if not self.key or not callable(self.callback) or self.interval <= 0:
            raise UserError("extensions.registration_conflict", registration="tick", key=self.key)


@dataclass(frozen=True)
class PollSpec:
    """A source poll kept as one state row, not as jobs.

    ``due()`` is a short read; ``run(stopping)`` takes its own lease and does the work
    in a worker slot of ``lane`` (a built-in lane's limit covers it; any other lane
    runs one at a time); ``release()`` clears a lease left by a stopped worker at startup.
    ``first``: asked before the application's own polls when several are due.
    """
    key: str
    lane: str
    due: Callable
    run: Callable
    release: Callable
    first: bool = False

    def __post_init__(self):
        if not self.key or not self.lane or not all(map(callable, (self.due, self.run, self.release))):
            raise UserError("extensions.registration_conflict", registration="poll", key=self.key)


@dataclass(frozen=True)
class SizeReader:
    """``read(s, sizes, at)`` gets the company-size job's values (``StockSize`` rows as
    dictionaries) and its time, in the job's transaction, and returns a short outcome for the
    job's result (``key``). It must not commit or fetch; its failure undoes only what it wrote.
    """
    key: str
    read: Callable

    def __post_init__(self):
        if not self.key or not callable(self.read):
            raise UserError("extensions.registration_conflict", registration="sizes", key=self.key)


@dataclass(frozen=True)
class StoryAction:
    """An item kind of an AI submission (``action`` = ``key``):
    ``apply(s, item, today)`` checks and writes one item in the caller's transaction and returns
    its outcome (written, duplicate, rejected), the item's key and a message code or None."""
    key: str
    apply: Callable

    def __post_init__(self):
        if not self.key or not callable(self.apply):
            raise UserError("extensions.registration_conflict", registration="story", key=self.key)


@dataclass(frozen=True)
class SourceSpec:
    key: str
    system_health: bool = True
    providers: tuple[str, ...] = ()
    project: Callable | None = None


def provided(name: str) -> tuple:
    """Flatten a capability in discovery order, rejecting duplicate identities.

    Callers own the element protocol and transaction boundary. Exceptions propagate
    to the caller; read providers cannot fetch or publish behind that boundary.
    """
    found, seen = [], set()
    for module in installed():
        values = getattr(module, name, ())
        if not isinstance(values, tuple):
            raise UserError("extensions.registration_conflict", registration=name, key="protocol")
        for value in values:
            key = getattr(value, "key", None) or (value if isinstance(value, (str, Path)) else id(value))
            if key in seen:
                raise UserError("extensions.registration_conflict", registration=name, key=str(key))
            seen.add(key)
            found.append(value)
    return tuple(found)


def polls(core: tuple[PollSpec, ...]) -> list[PollSpec]:
    """The source polls in the order the worker asks them: those marked ``first``, the
    application's own, then the features' others."""
    return sorted((*core, *provided("SOURCE_POLLS")), key=lambda spec: not spec.first)


def job_specs() -> dict[str, JobSpec]:
    return {kind: spec for kind, spec in jobs().items() if isinstance(spec, JobSpec)}


def sources() -> dict[str, SourceSpec]:
    found = {}
    for spec in provided("SOURCES"):
        for key in spec.providers or (spec.key,):
            if key in found:
                raise UserError("extensions.registration_conflict", registration="source", key=key)
            found[key] = spec
    return found


def source_data(s, key):
    """Read one installed source projection in the caller's read transaction."""
    for spec in provided("SOURCES"):
        if spec.key == key and spec.project is not None:
            return spec.project(s)
    raise NotFoundError("source.not_found")


def validate_runtime_dependencies():
    """Reject incomplete installations before web or worker accepts any work."""
    for module in installed():
        for name in getattr(module, "PYTHON_DEPENDENCIES", ()):
            try:
                importlib.import_module(name)
            except ImportError as exc:
                raise UserError("extensions.dependency_missing", module=module.__name__, dependency=name) from exc
        for name in getattr(module, "EXECUTABLE_DEPENDENCIES", ()):
            if shutil.which(name) is None:
                raise UserError("extensions.dependency_missing", module=module.__name__, dependency=name)


def guest_private_tables() -> frozenset[str]:
    """Tables of installed features the guest role does not read (``GUEST_PRIVATE_TABLES``).

    A feature that has not declared them keeps all its tables private: those of the models its
    ``MODELS`` module defines or exposes, outside the public ``iirp.models``.
    """
    from iirp.models import Base

    load_models()
    private = set()
    for module in installed():
        declared = getattr(module, "GUEST_PRIVATE_TABLES", None)
        if declared is not None:
            if not isinstance(declared, tuple):
                raise UserError("extensions.registration_conflict",
                                registration="GUEST_PRIVATE_TABLES", key="protocol")
            private.update(declared)
        elif hasattr(module, "MODELS"):
            package = module.__name__.rsplit(".", 1)[0] + "."
            exposed = {id(value) for value in vars(importlib.import_module(module.MODELS)).values()}
            private.update(
                mapper.local_table.name for mapper in Base.registry.mappers
                if not mapper.class_.__module__.startswith("iirp.models.")
                and (mapper.class_.__module__.startswith(package) or id(mapper.class_) in exposed))
    return frozenset(private)


def guest_preference_sections() -> tuple:
    return provided("GUEST_PREFERENCE_SECTIONS")


def guest_sandbox_tables() -> tuple:
    return provided("GUEST_SANDBOX_TABLES")


@dataclass(frozen=True)
class SecuredTable:
    """A feature's shared table that guests read only their own rows of (``key``, the table):
    its only row-level security ``policy``, ``words`` its condition holds, and ``hidden``, a
    query true when a guest sees a row that is not theirs (run as a guest without a sandbox).
    ``writes``: what a guest may do to their own rows besides reading them (INSERT, UPDATE,
    DELETE); ``refused``: statements writing a row that is not the guest's, each of which the
    policy must refuse a guest with a sandbox. Unlike a sandbox table's rows these do not go
    with the sandbox: the feature deletes them (``iirp.guest.gone``)."""
    key: str
    policy: str
    words: tuple[str, ...]
    hidden: str
    writes: tuple[str, ...] = ()
    refused: tuple[str, ...] = ()


def guest_secured_tables() -> tuple:
    return provided("GUEST_SECURED_TABLES")


def startup():
    """Idempotent setup; each callback owns its transaction and may fail visibly."""
    for module in installed():
        if hasattr(module, "startup"):
            module.startup()


class WorkerTicks:
    """Timers belong to a worker, so restart never reuses another coordinator's state.

    Each failure is isolated to that contribution. A failed callback retains its
    prior state and retries at its original interval, without blocking other ticks.
    """
    def __init__(self):
        self.specs = (*provided("PLANNERS"), *provided("WORKER_TICKS"))
        self.state = {spec.key: spec.initial for spec in self.specs}
        self.last = {}
        if len(self.state) != len(self.specs):
            raise UserError("extensions.registration_conflict", registration="tick", key="identity")

    def run(self):
        import logging
        import time

        from iirp.jobs.timing import log_slow_call

        stamp = time.monotonic()
        for spec in self.specs:
            if spec.key in self.last and stamp - self.last[spec.key] < spec.interval:
                continue
            self.last[spec.key] = stamp
            started = time.monotonic()
            try:
                self.state[spec.key] = spec.callback(self.state[spec.key])
            except Exception:
                logging.exception("extension tick failed key=%s", spec.key)
            log_slow_call("extension tick", started, key=spec.key)
