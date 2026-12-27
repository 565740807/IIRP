"""Durable, low-priority history of index/ETF benchmarks, index members (current and
former) and watched stocks.

Provider calls use the existing Yahoo lane and fences. Recent price-only revisions
update locally; older or action-affected differences require a complete retained range.
"""
import logging
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from statistics import median
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

from dateutil.relativedelta import relativedelta
from sqlalchemy import delete, exists, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert

from iirp import stored_preferences
from iirp.access import for_guest
from iirp.analysis.calendar import (
    ET,
    closed_sessions,
    last_completed_session,
    previous_session,
    session_bounds,
    sessions,
)
from iirp.clock import elapsed
from iirp.config import refresh
from iirp.messages import UserError, msg
from iirp.models import (
    ACTIVE,
    Batch,
    CollectionStrategy,
    IndexConstituent,
    IndexConstituentState,
    IndexMembership,
    Job,
    LongPriceBar,
    LongPriceSeries,
    Preferences,
    PriceCache,
    Security,
    Subscription,
    WatchlistItem,
    has_dividend,
    is_long_price_update,
    is_open_long_price_update,
    now,
)

FIELDS = ("open", "high", "low", "close", "volume", "dividends", "splits")
# ``details`` key of a series held only because its stock is watched.
WATCHED = "watched"
# ``details`` key of a series held because its stock was an index member since the
# history start, but is in neither list now. Kept to limit survivorship bias.
FORMER = "former_member"
# Sessions without a new bar after which a watched-only or former member's stock
# counts as no longer trading.
QUIET_SESSIONS = 5
# ``details`` keys: on how many sessions in a row answers had no bar for a series' window,
# and the last session counted; a bar resets both. An answer counts once per session asked,
# so retries the same day, weekends and holidays add nothing (``silent``).
EMPTY_ANSWERS = "empty_answers"
EMPTY_THROUGH = "empty_through"
# ``details`` key: the day Yahoo first had no prices for a former member never
# downloaded (delisted, acquired or renamed); tried again after ``unavailable_retry_days``.
UNAVAILABLE = "unavailable_since"
# ``details`` key: a watched code that a past membership or a feature keeps as well has its bars
# as it would unwatched: it held them when watched (``mark``), or an idle round's first downloads
# have passed it (``due``).
REACHED = "idle_reached"
# ``details`` key: the day Yahoo's prices for a former member's or watched stock's code
# were found to belong to a later company; it is not shown as having left an index.
REUSED = "ticker_reused"
# ``details`` key: the last bar of the answer that showed a later holder of the code of a series
# holding bars (``REUSED``). A mark without it names no such answer and is checked against the
# saved bars (``recheck_reused``).
REUSED_LAST = "reused_last_bar"
# ``details`` key of a former member's series downloaded from the code its company trades
# under now (``renamed``).
SOURCE = "source_code"
# ``details`` key of a feature's kept series with index spans of its own (``listed_spans``), not
# a current or past member of the product's lists: like a former member, a source standing in
# for Yahoo may fill it within those spans when Yahoo has no prices for it.
LISTED = "listed_spans"
# ``details`` key: the sessions whose bar a stand-in source wrote while Yahoo had none
# (``tiingo_latest``). Each stays until Yahoo's bar replaces it.
STAND_INS = "stand_ins"
# ``details`` key: when a stand-in source was asked for the latest session, and the outcome.
STAND_IN_ASKED = "stand_in_asked"
# A past member's first download takes turns on the idle-window lease as this participant.
IDLE_KEY = "long_prices"
IDLE_ASK_SECONDS = 60
# When the lease was last asked for, and whether it may still be held.
_idle_asked = [0.0, False]
# Answers that mean the source has no prices for the code, not a fault.
NO_PRICES = {"market.identity_fields_missing", "market.empty_response", "market.no_data",
             "market.identity_pending", "long_prices.ticker_reused"}


# Under the 500 ms lock timeout of a price fetch that saves meanwhile (``Turn``).
TURN_SECONDS = 0.4


def config():
    return refresh()["long_prices"]


def history_start(at=None):
    """January 1 of the earliest of the configured complete past years.

    Keeping whole calendar years lets monthly and rotation statistics count
    every month of the first year; the start moves forward each January.
    """
    return date((at or now()).astimezone(ET).date().year - config()["history_years"], 1, 1)


def retained_start(saved, earliest=None):
    """The configured start (or ``earliest``, a kept series' own earlier start), or a later
    deletion frontier the user chose."""
    start = min(history_start(), earliest) if earliest else history_start()
    frontier = saved.values.get("long_prices", {}).get("retain_from") if saved else None
    return max(start, date.fromisoformat(frontier)) if frontier else start


class Turn:
    """How long one transaction goes on deleting bars, series by series: one, then more for
    TURN_SECONDS. It holds their rows and the lock every price fetch saves under (``lock``)."""
    def __init__(self, seconds=None):
        self.until = monotonic() + (TURN_SECONDS if seconds is None else seconds)
        self.started = False

    def more(self):
        going = not self.started or monotonic() < self.until
        self.started = True
        return going


def trim(s, row, start):
    """Advance a series to a later start, dropping bars and gap notes before it."""
    s.execute(delete(LongPriceBar).where(LongPriceBar.cache_id == row.id, LongPriceBar.session_date < start))
    row.retain_from = start
    row.start_date = max(row.start_date, start) if row.start_date else None
    row.details = {**row.details,
        **{key: [day for day in row.details.get(key, []) if day >= str(start)]
           for key in ("missing_dates", "accepted_missing_dates")},
        "invalid_dates": {day: reason for day, reason in row.details.get("invalid_dates", {}).items()
                          if day >= str(start)}}
    recount(s, row)


def renamed(symbol):
    """The code a past member's company trades under now, from ``[long_prices.renamed]``,
    or None: Yahoo serves a renamed company's whole history only under its new code."""
    return config().get("renamed", {}).get(symbol)


def switch_source(s, row, source):
    """Download a former member's series from ``source`` (its company's code now), or again
    from its own code (None).

    Waits and marks from answers for the other code are dropped, the identity is read again
    from the new code (``PENDING``), and the whole range is fetched in the idle window.
    """
    dropped = (SOURCE, UNAVAILABLE, REUSED, REUSED_LAST, EMPTY_ANSWERS, EMPTY_THROUGH, "error")
    rest = {key: value for key, value in row.details.items() if key not in dropped}
    row.details = {**rest, **({SOURCE: source} if source else {})}
    row.needs_full, row.attempted_at = True, None
    row.generation += 1
    s.get(Security, row.security_id).status = "PENDING"


def lock(s):
    from iirp.jobs.batches import advisory
    advisory(s, ["long_prices"])


def funds():
    """The sector and industry-group ETFs, benchmark ETFs and indexes kept long-term."""
    from iirp.analysis.sectors import group_etfs, sector_etfs
    return set(sector_etfs()) | set(group_etfs()) | {"^GSPC", "^IXIC", "^NDX", "SPY", "QQQ"}


def shown(s):
    """The codes the evening's work and pages read, updated before the past members and the
    series kept for studies: the index lists', the watched ones, ``funds`` and the other two
    major US indexes."""
    listed = {ticker.replace(".", "-") for ticker in s.scalars(select(IndexConstituent.ticker))}
    return funds() | {"^DJI", "^RUT"} | listed | set(s.scalars(select(WatchlistItem.ticker)))


def reconcile(s):
    """Keep the ETFs, benchmarks, index members, former members and watched stocks.

    A stock that left both index lists keeps its series and its daily updates
    (``FORMER``) while it was a member since the history start (``membership.since``):
    studies over past members need their prices after they left. Watched codes
    are kept in the compared form of the series ("." read as "-"), except codes
    the source could not verify (``unverified``); so are the codes installed features
    retain (``retained``), counted as watched, and the series they keep (``kept_series``), from
    their own start and whatever the instrument. A past member that only a feature keeps stays
    a past member (``FORMER``), kept from the feature's start; a kept code with index spans of
    its own (``listed_spans``) is marked ``LISTED``. A series held only for the
    watchlist is marked (``WATCHED``), so removing it from the watchlist (and from
    every feature's retained codes) stops it at once (``stoppable``); the mark stays
    on the stopped series, which never was an index member. Stopped series keep their bars (unread), and are resumed
    with them when wanted again. A past member's older mark of a reused code is checked
    again against its saved bars (``recheck_reused``). Deletion frontiers are preserved, including
    across restores. Stocks are then linked to their CIK from the saved lists
    (``issuer_links.link``).
    """
    from iirp.jobs.batches import advisory
    from iirp.market import issuer_links, membership
    indexed = funds()
    indexed |= {ticker.replace(".", "-") for ticker in s.scalars(select(IndexConstituent.ticker))}
    # A watched past member is kept for the watchlist first (downloaded at once, all of
    # it saved); taken off the watchlist, it is a former member again.
    kept = kept_series(s)
    named = set(s.scalars(select(WatchlistItem.ticker))) | retained(s)
    watched = (named | set(kept)) - indexed
    watched -= unverified(s, watched - set(kept))
    # A past member a feature keeps (and nobody watches) stays a past member, from the
    # feature's start: its index spans let a stand-in source fill it (``tiingo_backfill``).
    former = membership.since(s, history_start()) - indexed - (watched & named)
    watched -= former
    listed = set(listed_spans(s)) & set(kept)
    spanned = listed & watched
    extensions = {}
    desired = indexed | former | watched
    complete_lists = s.scalar(select(func.count()).select_from(IndexConstituentState).where(
        IndexConstituentState.updated_at.is_not(None))) == 2
    saved = stored_preferences.saved(s)
    starts = {symbol: retained_start(saved, start) for symbol, (start, _) in kept.items()}
    default = retained_start(saved)
    known = {row.symbol: row for row in s.scalars(select(LongPriceSeries))}
    turn = Turn()
    for row in known.values():
        first = starts.get(row.symbol, default)
        if row.retain_from < first:
            # A new year (or a deletion frontier) moves the retained start forward, of every
            # index member at once: a few series a round, the others in the next rounds.
            if turn.more():
                trim(s, row, first)
        elif row.retain_from > first and row.active:
            # Keep the daily update on its usual range until an idle turn can add the
            # earlier history. A manual refresh also leaves that work to the idle round.
            if row.symbol in listed and populated(row):
                extensions[row.symbol] = (row, first)
                continue
            # Series saved from a later start (an earlier rule, not a user
            # deletion, which is part of ``first``) are fetched again whole.
            row.retain_from, row.needs_full, row.attempted_at = first, True, None
            row.generation += 1
    for symbol in sorted(desired):
        first = starts.get(symbol, default)
        if symbol in known:
            row = known[symbol]
            mark(row, WATCHED if symbol in watched else FORMER if symbol in former else None)
            flag_listed(row, symbol in spanned)
            source = renamed(symbol) if symbol in former else None
            if row.details.get(SOURCE) != source:
                switch_source(s, row, source)
            if not row.active:
                row.active, row.removed_on = True, None
                row.generation += 1
                if row.retain_from > first:
                    row.retain_from, row.needs_full, row.attempted_at = first, True, None
            continue
        advisory(s, ["security", symbol])
        security = s.scalar(select(Security).where(Security.symbol == symbol).order_by(Security.id).limit(1))
        if security is None:
            security = Security(symbol=symbol)
            s.add(security)
            s.flush()
        source = {SOURCE: renamed(symbol)} if symbol in former and renamed(symbol) else {}
        s.add(LongPriceSeries(symbol=symbol, security_id=security.id, retain_from=first,
                              details={WATCHED: True, **({LISTED: True} if symbol in spanned
                                                         else {})} if symbol in watched
                              else {FORMER: True, **source} if symbol in former else {}))
    recheck_reused(s, [row for row in known.values() if row.active])
    for symbol, row in known.items():
        if stoppable(row, desired, complete_lists):
            row.active, row.removed_on = False, now().astimezone(ET).date()
            row.generation += 1
    s.flush()
    issuer_links.link(s)
    return extensions


def extend_history(extensions, selected, stamp):
    """Move only this idle turn's starts. An unavailable code stays on its Tiingo retry. A
    series with bars keeps the start it had (``from`` of its Tiingo receipt, made if it has
    none yet), so a Tiingo check, before its first one too, also asks for the earlier ones."""
    targets = []
    for symbol in selected:
        row, first = extensions[symbol]
        receipt = row.details.get("tiingo")
        if (receipt or populated(row)) and "from" not in (receipt or {}):
            row.details = {**row.details,
                           "tiingo": {**(receipt or {}), "from": str(row.retain_from)}}
        row.retain_from, row.needs_full = first, True
        row.generation += 1
        if not unavailable(row, stamp):
            row.attempted_at = None
            targets.append(symbol)
    return targets


def listed_spans(s):
    """Index spans features give for codes they keep (``LISTED_SPANS``): code (upper case) →
    sorted ``(first day, last day or None)``. A source standing in for Yahoo must cover each."""
    from iirp.extensions import provided
    found = {}
    for read in provided("LISTED_SPANS"):
        for code, spans in read(s).items():
            found.setdefault(code.upper().replace(".", "-"), set()).update(
                (date.fromisoformat(first), date.fromisoformat(last) if last else None)
                for first, last in spans)
    return {code: sorted(spans, key=lambda span: (span[0], span[1] or date.max))
            for code, spans in found.items()}


def flag_listed(row, on):
    """Mark a watched series that has index spans of its own (``LISTED``), or clear the mark."""
    if on and not row.details.get(LISTED):
        row.details = {**row.details, LISTED: True}
    elif not on and LISTED in row.details:
        row.details = {key: value for key, value in row.details.items() if key != LISTED}


def retained(s):
    """Codes installed features keep long-term (``RETAINED_TICKERS``), in the series' form."""
    from iirp.extensions import provided
    return {code.upper().replace(".", "-") for read in provided("RETAINED_TICKERS") for code in read(s)}


def kept_series(s):
    """Series installed features keep (``RETAINED_SERIES``): code → (first day, own calendar).

    A code named more than once starts at the earliest of its years, with the first calendar named.
    """
    from iirp.extensions import provided
    found = {}
    for read in provided("RETAINED_SERIES"):
        for item in read(s):
            code, first = item.code.strip(), date(item.first_year, 1, 1)
            start, calendar = found.get(code, (first, None))
            found[code] = (min(start, first), calendar or item.calendar)
    return found


def owner_only(s, codes, *, listed=False):
    """The codes among ``codes`` (compared in upper case) whose series is kept only for the owner:
    marked ``WATCHED`` (the watchlist or a feature's retained codes), and neither a feature's kept
    series nor an index member since the history start, which would be kept anyway. Unwatched,
    those two have an active series at once but get their first download in an idle window, in
    code order (``due``); a watched one is downloaded at once. So for its bars one counts as kept
    anyway only once an idle round has passed its code (``REACHED``); for whether it is kept at
    all (``listed``: a detail page, a list of kept stocks) it always does.

    A guest (``iirp.access.for_guest``) reads prices as if these series did not exist; take
    them off the long-term codes and what remains is the owner's watchlist. To a guest the
    series holding licensed bars (``licensed``) are absent as well.
    """
    codes = {code.upper() for code in codes if code}
    symbol = func.upper(LongPriceSeries.symbol)
    personal = licensed(s, codes) if for_guest() else set()
    held = dict(s.execute(select(symbol, LongPriceSeries.details.has_key(REACHED)).where(
        symbol.in_(codes), LongPriceSeries.details.has_key(WATCHED))).all()) if codes else {}
    if not held:
        return personal
    kept = {code.upper() for code in kept_series(s)}
    ticker = func.upper(IndexMembership.ticker)
    former = set(s.scalars(select(ticker).where(ticker.in_(held), or_(
        IndexMembership.removed_on.is_(None), IndexMembership.removed_on > history_start()))))
    return personal | {code for code, reached in held.items()
                       if code not in kept | former or not (listed or reached)}


def licensed(s, codes):
    """The codes among ``codes`` (upper case) whose series hold a bar of a source licensed to
    the owner alone: one a fallback source wrote (``LongPriceBar.provider``). Tiingo's free plan
    lets its data be neither displayed nor shared with another person, so a guest reads such a
    series as absent while any of those bars remains: an update of other sessions keeps them,
    and only a download replacing them (a whole-range download, or one session's) lifts it."""
    codes = {code.upper() for code in codes if code}
    if not codes:
        return set()
    symbol = func.upper(LongPriceSeries.symbol)
    return set(s.scalars(select(symbol).where(symbol.in_(codes), exists().where(
        LongPriceBar.cache_id == LongPriceSeries.id, LongPriceBar.provider.is_not(None)))))


def _reachable(s, kept):
    """The watched codes that are a feature's kept series or an index member since the history
    start: those an idle round's first downloads would reach unwatched (``due``)."""
    since = {code.upper().replace(".", "-") for code in s.scalars(
        select(IndexMembership.ticker).where(or_(IndexMembership.removed_on.is_(None),
                                                 IndexMembership.removed_on > history_start())))}
    return since | {code.upper() for code in kept}


def mark_reached(s, symbols):
    """Note that an idle round passed these watched codes (``REACHED``, read by ``owner_only``)."""
    if symbols:
        for row in s.scalars(select(LongPriceSeries).where(LongPriceSeries.symbol.in_(symbols))):
            row.details = {**row.details, REACHED: True}


def guest_hidden(s, rows):
    """The symbols (upper case) of these series a guest reads as absent (``owner_only``,
    ``licensed``); none when the reader is not a guest (``iirp.access.for_guest``)."""
    if not for_guest():
        return set()
    rows = [row for row in rows if row is not None]
    marked = [row.symbol for row in rows if row.details.get(WATCHED)]
    return (owner_only(s, marked) if marked else set()) | licensed(s, [row.symbol for row in rows])


def unverified(s, symbols):
    """Codes whose security the source could not verify (an OTC or foreign listing).

    Their daily prices cannot be kept long-term, so no series is opened or resumed
    for them; a code not checked yet (``PENDING``) is kept for its first check.
    """
    first = {}
    for symbol, status in s.execute(select(Security.symbol, Security.status)
                                    .where(Security.symbol.in_(symbols)).order_by(Security.id)):
        first.setdefault(symbol, status)
    return {symbol for symbol, status in first.items() if status == "NEEDS_REVIEW"}


def stoppable(row, desired, complete_lists):
    """Whether an active series is no longer wanted and can be stopped now.

    A series held only for the watchlist stops as soon as it leaves it. Other series
    stop only once both index lists have been loaded: a list that was never loaded
    says nothing about its members, which must not be stopped for it.
    """
    if row.symbol in desired or not row.active:
        return False
    return complete_lists or bool(row.details.get(WATCHED))


def quiet(row, last, calendar="XNYS"):
    """Whether a watched-only or former member's series has had no new bar for
    ``QUIET_SESSIONS`` sessions.

    Its stock has most likely stopped trading (delisted, acquired or renamed). It is
    not reported late and is tried at most once a day (a week once ``silent``), keeping
    its bars, until it trades again or (watched only) leaves the watchlist. A current
    member leaves its list first. A former member counts from its last saved bar: a
    whole-range download of a stock that stopped trading reaches the latest session with
    every later one missing.
    """
    if not held(row.details) or row.complete_through is None:
        return False
    latest = last_saved(row, calendar) if row.details.get(FORMER) else row.complete_through
    if latest >= last:
        return False
    return len(sessions(latest + timedelta(days=1), last, calendar)) >= QUIET_SESSIONS


def halted(row, last, calendar="XNYS"):
    """Whether a series kept for a current list (not ``held``) was answered without a bar
    for ``halted_sessions`` or more sessions after its last one, and has none for ``last``.

    The answer is the evidence: the series reaches ``complete_through`` with every session
    after its last bar missing. A series not fetched for days has no such answer and stays
    late. Its stock may have been halted or delisted while still listed; it is tried at
    most once a day (a week once ``silent``), keeping its bars, and reported with its own
    notice instead of late until it trades again or leaves its list (then ``quiet`` applies).
    """
    if held(row.details) or row.complete_through is None:
        return False
    latest = last_saved(row, calendar)
    stretch = sessions(latest + timedelta(days=1), row.complete_through, calendar)
    return latest < last and len(stretch) >= config()["halted_sessions"]


def silent(row, last, calendar="XNYS"):
    """Whether a series answered empty on ``silent_answers`` sessions in a row and, once it
    has answered with bars, has had none for ``silent_bar_sessions`` sessions up to ``last``."""
    if row.details.get(EMPTY_ANSWERS, 0) < config()["silent_answers"]:
        return False
    if row.complete_through is None:
        return True
    since = last_saved(row, calendar) + timedelta(days=1)
    return len(sessions(since, last, calendar)) >= config()["silent_bar_sessions"]


def weekly(row, last, calendar="XNYS"):
    """Whether a series is tried once a week: ``silent`` while it stopped trading (``quiet``,
    ``halted``) or before any answer with bars (the source has no prices for the code).

    A delisted former member, or a kept code the source never served, answers empty every
    day. The first bar it has again brings back the daily tries and fills what is missing.
    """
    return silent(row, last, calendar) and (row.complete_through is None or quiet(
        row, last, calendar) or halted(row, last, calendar))


def last_saved(row, calendar="XNYS"):
    """The latest session a series holds a bar for: ``complete_through`` before the
    missing sessions that end it."""
    gaps = set(row.details.get("missing_dates", []))
    if str(row.complete_through) not in gaps:
        return row.complete_through
    days = sessions(date.fromisoformat(min(gaps)), row.complete_through, calendar)
    saved = [day for day in days if str(day) not in gaps]
    return saved[-1] if saved else previous_session(days[0], calendar)


def held(details):
    """The mark of a series kept only for the watchlist or a past membership, as ``details``."""
    return {key: True for key in (WATCHED, FORMER) if details.get(key)}


def mark(row, reason):
    """Record why a series is kept when not for a current list: ``WATCHED``, ``FORMER`` or None.

    A series that holds bars when it becomes watched (a past or current member, a feature's) was
    downloaded without the watch: it counts as reached (``REACHED``, ``owner_only``)."""
    wanted = {reason: True} if reason else {}
    if held(row.details) != wanted:
        # A new reason is tried again at once; a current member's code is its own again.
        dropped = (WATCHED, FORMER, UNAVAILABLE) + (() if reason else (REUSED, REUSED_LAST))
        rest = {key: value for key, value in row.details.items() if key not in dropped}
        if reason == WATCHED and populated(row):
            rest[REACHED] = True
        row.details = {**rest, **wanted}


def idle(stamp):
    """Trading days from the evening to the next morning; weekends and holidays all day."""
    local = stamp.astimezone(ET)
    if not sessions(local.date(), local.date()):
        return True
    return (local.time() >= time.fromisoformat(config()["idle_evening"])
            or local.time() < time.fromisoformat(config()["idle_morning"]))


def unavailable(row, stamp):
    """Whether a former member Yahoo had no prices for still waits before another try."""
    since = row.details.get(UNAVAILABLE)
    return bool(since) and row.attempted_at is not None and (
        stamp < row.attempted_at + timedelta(days=config()["unavailable_retry_days"]))


def reused(s, row, start, first, full, last=None):
    """Whether prices from ``first`` (to ``last``, when given), asked for from ``start``, belong
    to a later holder of the ticker of a former member's or watched stock's series.

    Yahoo keeps only the current holder of a code. A company that took over a past
    member's ticker (ADT Inc. after ADT Corp.) has no bar before the day the past
    member last left its index, which a first download asked from before that day
    shows. A series holding bars is answered for its whole range from
    ``reused_gap_days`` after its first saved bar only by a later holder, or by a past
    member's own last bars once it stopped trading (``delisted_tail``). A feature's code with
    index spans of its own (``LISTED``) is judged by the day after its last span instead.
    """
    from iirp.market.membership import left
    if not held(row.details):
        return False
    if row.complete_through is None:
        removed = left(s, row.symbol).get(row.symbol)
        if removed is None and row.details.get(LISTED):
            # A feature's code: after the last day of its own spans (all of them ended).
            ends = [last for _, last in listed_spans(s).get(row.symbol.upper(), [])]
            removed = max(ends) + timedelta(days=1) if ends and None not in ends else None
        return removed is not None and start < removed <= first
    return full and late(s, row, start, first) and not delisted_tail(s, row, last)


def delisted_tail(s, row, last):
    """Whether a late whole-range answer (``late``) ending on ``last`` holds a past member's own
    last bars, not a later holder's history.

    Once a stock stops trading, Yahoo answers its whole range with its last bar or two only,
    starting long after the saved bars as a later holder's history does. No other company can
    trade under the code while the member is in its index, so an answer with no bar after the
    day the code last left an index (``membership.left``) is the member's own. The bound is
    that day, not the number of bars: a later holder's first answer can be as short. A code
    still in an index, or a feature's code that never was in one, has no such day.
    """
    from iirp.market.membership import left
    removed = left(s, row.symbol).get(row.symbol)
    return last is not None and removed is not None and last <= removed


def recheck_reused(s, rows):
    """Drop a ``REUSED`` mark naming no answer's last bar (``REUSED_LAST``) from a past member's
    series whose saved bars all end on or before the day its code last left an index.

    Such a mark came from a late whole-range answer whose bars were not kept, so only the saved
    bars are left to judge it by, and those are the member's own (``delisted_tail``). The
    series' next whole-range answer judges the code again; a mark set from it keeps the
    answer's last bar and is not checked again. Other waits (``UNAVAILABLE``) are kept."""
    from iirp.market.membership import left
    marked = [row for row in rows if row.details.get(REUSED) and REUSED_LAST not in row.details
              and held(row.details) and populated(row)]
    if not marked:
        return []
    departed, spans = left(s), bar_range(s, marked)
    cleared = []
    for row in marked:
        removed, span = departed.get(row.symbol), spans.get(row.id)
        if removed is not None and span is not None and span[1] <= removed:
            unmark_reused(row)
            cleared.append(row.symbol)
    if cleared:
        logging.warning("long-term prices dropped the ticker_reused mark of past members whose "
                        "saved bars end by the day they left an index symbols=%s", cleared)
    return cleared


def late(s, row, start, first):
    """Whether a series holding bars is answered from ``reused_gap_days`` after its first
    saved bar or the asked start, whichever is later."""
    stored = s.scalar(select(func.min(LongPriceBar.session_date))
                      .where(LongPriceBar.cache_id == row.id))
    return stored is not None and (
        first > max(start, stored) + timedelta(days=config()["reused_gap_days"]))


def own_bars(s, row, first):
    """Whether bars from ``first`` can be the series' own company's, not a later holder's:
    its code never left an index, or the bars start before it last did."""
    from iirp.market.membership import left
    removed = left(s, row.symbol).get(row.symbol)
    return removed is None or first < removed


def truncated(s, row, start, end, observed, first):
    """The saved bars' count and first session in [start, end] when a whole-range answer
    holds a much shorter history than they do, else None.

    Yahoo has answered the whole range of a stock that stopped trading with its last bar
    only. An answer starting ``reused_gap_days`` after the first saved bar (or the asked
    start, whichever is later), or holding fewer sessions than ``truncated_share`` of the
    saved ones, is not the series' whole history and must not replace it.
    """
    count, stored = s.execute(select(func.count(), func.min(LongPriceBar.session_date)).where(
        LongPriceBar.cache_id == row.id, LongPriceBar.session_date.between(start, end))).one()
    if not count:
        return None
    gap = timedelta(days=config()["reused_gap_days"])
    if first > max(start, stored) + gap or len(observed) < count * config()["truncated_share"]:
        return count, stored
    return None


def stopped_member(s, row, start, records):
    """Whether a truncated whole-range answer is a past member's own last bars
    (``delisted_tail``): its stock stopped trading. Its saved bars stay (``keep_saved``), and
    it waits ``unavailable_retry_days`` between tries, as a past member Yahoo has no prices for
    (``UNAVAILABLE``); a stand-in source may fill it then (``tiingo_backfill``)."""
    return (held(row.details) and row.complete_through is not None
            and late(s, row, start, min(records)) and delisted_tail(s, row, max(records)))


def unmark_reused(row):
    """Drop a ``REUSED`` mark: the series' own company answered."""
    row.details = {key: value for key, value in row.details.items()
                   if key not in (REUSED, REUSED_LAST)}


def keep_saved(s, row, records, observed, saved, end, calendar):
    """Keep every saved bar against a truncated whole-range answer, adding only the
    sessions it holds that no saved bar does; the series waits as after a failed attempt.
    A stock that stopped trading has its sessions after the last bar accepted
    (``accept_stretch``)."""
    count, stored = saved
    added = [] if unjoinable(s, row, records) else write_bars(s, list(records.values()),
                                                                update=False)
    reason = msg("long_prices.history_truncated", saved=count, saved_first=str(stored),
                 returned=len(observed), returned_first=str(min(records)))
    logging.warning("long-term prices kept saved bars against a truncated history symbol=%s "
                    "saved=%s from %s returned=%s from %s added=%s", row.symbol, count, stored,
                    len(observed), min(records), len(added))
    row.details = {**row.details, "error": reason}
    recount(s, row)
    accept_stretch(s, row, added, end, calendar)
    return {"cached": False, "reason": reason, "records": len(added)}


def unjoinable(s, row, records):
    """Whether an answer's sessions are not to be added to saved bars a fallback source wrote
    (``keep_saved``, ``LongPriceBar.provider``): its basis is shown only by sessions both hold,
    at least ``join_min_shared`` of them, and there their median relative close difference must
    be at most ``join_tolerance`` (a split rebases one source's prices and not the other's).
    Bars of the series' own source take the answer's sessions as before."""
    if not s.scalar(select(exists().where(LongPriceBar.cache_id == row.id,
                                          LongPriceBar.provider.is_not(None)))):
        return False
    shared = s.execute(select(LongPriceBar.session_date, LongPriceBar.close).where(
        LongPriceBar.cache_id == row.id, LongPriceBar.session_date.in_(list(records)))).all()
    gaps = [abs(records[day]["close"] - close) / close if close else Decimal(1)
            for day, close in shared]
    return (len(gaps) < config()["join_min_shared"]
            or median(gaps) > Decimal(str(config()["join_tolerance"])))


def stretch_grew(gaps, previous_gaps, top, stored=()):
    """Whether an answer's gaps differ from the saved ones (``previous_gaps``) only by more
    sessions after ``top``, its last bar, with ``halted_sessions`` or more after it and no
    saved bar there: the stock stopped trading.

    No answer can verify those sessions further, and a whole-range fetch each day would
    only find the stretch a session longer, so it is accepted without one; a bar inside
    it later is a gap change as usual.
    """
    days = {str(day) for day in gaps}
    stretch = {str(day) for day in gaps if day > top}
    return (previous_gaps <= days and days - previous_gaps <= stretch
            and len(stretch) >= config()["halted_sessions"]
            and not any(bar.session_date > top for bar in stored))


def accept_stretch(s, row, added, end, calendar):
    """Accept the sessions after a series' last saved bar as missing once a truncated
    whole-range answer has no bar there either, when they are ``halted_sessions`` or more
    and every older gap was accepted.

    A truncated answer cannot verify the saved history, so a whole-range fetch would be
    asked again forever (``needs_full``) and the series shown as filling. Instead it is
    complete through ``end`` with the stretch missing and accepted, like any confirmed
    gap; a bar inside the stretch later asks for the whole range again.
    """
    top = s.scalar(select(func.max(LongPriceBar.session_date))
                   .where(LongPriceBar.cache_id == row.id))
    stretch = {str(day) for day in sessions(top + timedelta(days=1), end, calendar)}
    older = {day for day in row.details.get("missing_dates", []) if day < str(top)}
    older -= {str(day) for day in added}
    if (len(stretch) < config()["halted_sessions"]
            or not older <= set(row.details.get("accepted_missing_dates", []))):
        return
    gaps = sorted(older | stretch)
    row.end_date = row.complete_through = end
    row.needs_full = False
    row.details = {**row.details, "missing_dates": gaps, "accepted_missing_dates": gaps,
                   "reason": msg("long_prices.gaps", count=len(gaps))}


def only_latest(gaps, known_gaps, end) -> bool:
    """Whether an answer lacks the latest session alone, beside gaps accepted before (another
    exchange's holidays, days the source never had): it is retried like any late session, not
    verified by a whole range."""
    return gaps == {end} or {day for day in gaps if str(day) not in known_gaps} == {end}


def confirmed(row, missing_dates, previous_gaps, full, grew):
    """Whether an answer confirms a series' gaps: the same gaps as saved, from a whole-range
    answer or as accepted before; or only a longer stretch after the last bar
    (``stretch_grew``), over gaps a whole range confirmed or that were accepted."""
    known = set(row.details.get("accepted_missing_dates", []))
    if grew:
        return full or previous_gaps <= known
    return set(missing_dates) == previous_gaps and (full or set(missing_dates) == known)


def reassigned(s, symbol):
    """Whether a code was found held by a later company than the series' own (``REUSED``)."""
    return bool(s.scalar(select(exists().where(LongPriceSeries.symbol == symbol,
                                               LongPriceSeries.details.has_key(REUSED)))))


def mark_unavailable(row, error):
    """Remember that the source has no prices of this company for a former member (or a kept
    series with index spans, ``LISTED``) never downloaded, or for a kept series whose code a
    later company holds."""
    from iirp.messages import decode
    code = (decode(error) or {}).get("code")
    spanned = row.details.get(FORMER) or row.details.get(LISTED)
    if (spanned and row.complete_through is None and code in NO_PRICES) or (
            held(row.details) and code == "long_prices.ticker_reused"):
        row.details = {**row.details, UNAVAILABLE: row.details.get(UNAVAILABLE)
                       or str(now().astimezone(ET).date())}


def has_bars(s, row):
    return s.scalar(select(exists().where(LongPriceBar.cache_id == row.id)))


def populated(row):
    """Whether a series holds bars, from its own row: ``details.records`` counts its bars
    and is written with every write and deletion of them (``persist``, ``keep_saved``,
    ``trim``, ``manage``). Scheduling and the status read it for every series each round
    instead of probing ``long_price_bar`` once per series."""
    return bool(row.details.get("records"))


def tally(s, row):
    """The number of bars a series holds and its first and last session, read from its own
    bars: ``records``, ``first_bar`` and ``last_bar`` of ``details``. The status page and the
    sector pages read these instead of every saved bar."""
    count, first, last = s.execute(select(
        func.count(), func.min(LongPriceBar.session_date), func.max(LongPriceBar.session_date))
        .where(LongPriceBar.cache_id == row.id)).one()
    return {"records": count, "first_bar": first and str(first), "last_bar": last and str(last)}


def recount(s, row):
    """Store what ``tally`` reads in the series' ``details``."""
    row.details = {**row.details, **tally(s, row)}


def bar_range(s, rows):
    """The first and last saved session of each series that holds bars, by id.

    Taken from ``details``; a series saved before those keys were kept is read from its bars.
    """
    spans = {row.id: (row.details.get("first_bar"), row.details.get("last_bar"))
             for row in rows if populated(row)}
    unknown = [key for key, span in spans.items() if None in span]
    if unknown:
        spans.update({key: (str(first), str(last)) for key, first, last in s.execute(
            select(LongPriceBar.cache_id, func.min(LongPriceBar.session_date),
                   func.max(LongPriceBar.session_date))
            .where(LongPriceBar.cache_id.in_(unknown)).group_by(LongPriceBar.cache_id))})
    return {key: (date.fromisoformat(first), date.fromisoformat(last))
            for key, (first, last) in spans.items() if first and last}


def daily_slot(day):
    """The daily update time (17:30 Eastern) after a session."""
    hour, minute = map(int, config()["time"].split(":"))
    return datetime.combine(day, time(hour, minute), ET)


def settle_time(day, calendar="XNYS"):
    """When a session's daily bar is final at the source: its close plus ``close_settle_minutes``."""
    settle = timedelta(minutes=config()["close_settle_minutes"])
    return elapsed(session_bounds(day, calendar)[1], settle)


def final_session(as_of=None, calendar="XNYS"):
    """The latest session whose daily bar is saved: a session counts from ``settle_time``.

    Until then the source may still revise the closing bar, so saving, "update now"
    and analysis cutoffs stop at the session before (the page shows the closing
    quote as provisional instead).
    """
    stamp = as_of or now()
    last = last_completed_session(as_of=stamp, calendar=calendar)
    settling = session_bounds(last, calendar)[1] <= stamp < settle_time(last, calendar)
    return previous_session(last, calendar) if settling else last


def retry_until(day):
    """The end of short retries for a session's missing latest bar (20:00 Eastern)."""
    return datetime.combine(day, time.fromisoformat(config()["latest_retry_until"]), ET)


def settled(complete_through, fetched_at, stamp=None, last=None):
    """Whether saved bars hold the latest completed session as the daily update leaves them.

    Before the daily time, holding that session is enough. From the daily time on
    the bars must also have been fetched at or after it: bars fetched soon after
    the close (by "update now") are checked once more by the daily update, since
    the source may still revise them; bars fetched after it are not fetched again.
    The daily update, "update now" for one stock and for all series use this one rule.
    """
    stamp = stamp or now()
    last = last or final_session(as_of=stamp)
    if complete_through is None or complete_through < last:
        return False
    slot = daily_slot(last)
    return stamp < slot or (fetched_at is not None and fetched_at >= slot)


def current(row, stamp=None, last=None):
    """Whether a series needs no fetch to hold the latest completed session."""
    last = last or final_session(as_of=stamp or now())
    return (not row.needs_full and str(last) not in row.details.get("missing_dates", [])
            and settled(row.complete_through, row.fetched_at, stamp, last))


def stood_in(row, last):
    """Whether the latest session's bar is a stand-in source's (``STAND_INS``): the series is
    ``current``, and Yahoo is still asked for its own bar after the usual wait."""
    return str(last) in row.details.get(STAND_INS, [])


def accepted_latest(row, last):
    """Whether the latest session is among the series' gaps and every gap was accepted.

    Whole-range answers lacked the same sessions (a stock that stopped trading), so the
    series is not ``current`` yet needs no fetch soon: the source may still publish the
    session, and the series is tried again after ``retry_seconds``.
    """
    accepted = set(row.details.get("accepted_missing_dates", []))
    return str(last) in accepted and set(row.details.get("missing_dates", [])) <= accepted


def waits_retry(row, last):
    """Whether the last attempt leaves the series waiting before the next: it failed, its
    gaps await a whole-range check, its latest session is retried or stood in for
    (``stood_in``), or that session's gap was accepted (``accepted_latest``)."""
    if not row.attempted_at:
        return False
    return (not row.fetched_at or row.attempted_at > row.fetched_at
            or bool(row.needs_full and row.details.get("missing_dates"))
            or bool(row.details.get("latest_session_retry")) or stood_in(row, last)
            or accepted_latest(row, last))


def next_try(row, stamp, last):
    """When a series waiting after its last attempt (``waits_retry``) is fetched again: soon while
    the short retries last (``latest_retry_pending``), else ``retry_seconds`` later, or at the
    next evening time (``latest_evening_retries``) when it lacks only the latest session's own bar.
    """
    if latest_retry_pending(row, stamp, last):
        return row.attempted_at + timedelta(seconds=config()["latest_retry_seconds"])
    usual = row.attempted_at + timedelta(seconds=config()["retry_seconds"])
    if row.details.get("latest_session_retry", {}).get("date") != str(last) and not stood_in(row, last):
        return usual
    times = map(time.fromisoformat, config()["latest_evening_retries"])
    evening = (datetime.combine(last + timedelta(days=at.hour < 12), at, ET) for at in times)
    return min([usual, *(at for at in evening if at > row.attempted_at)])


def latest_retry_pending(row, stamp, last):
    """Whether a series missing only the latest session is still retried soon for it.

    The source can publish a session late; until the retry time on that day
    (and within the attempt limit) the next short retry may still bring it.
    """
    retry = row.details.get("latest_session_retry", {})
    cutoff = retry_until(last)
    return (retry.get("date") == str(last) and stamp.astimezone(ET).date() == last
            and stamp < cutoff and retry.get("attempts", 0) < config()["latest_retry_attempts"])


def due(s, stamp, last, *, daily=True, first=None, reached=None):
    """Active series to fetch now: missing or new ones, and those not ``current``.

    The daily update (``daily``) waits for the daily time and for the retry delay
    after a failed attempt or an accepted latest gap (``waits_retry``; a day for a
    series that stopped trading: ``quiet``, or ``halted`` while listed; a week once it is
    ``weekly``), and tells which series hold bars from their rows (``populated``). A former
    member's first download (its whole history) runs only while ``idle``, at most
    ``former_backfill_per_round`` per round; one the source has no prices for waits
    ``unavailable_retry_days``. A request to update all series now reads the series
    rows only (a page can ask for it every few seconds) and leaves those first downloads
    to the idle window; a series whose bars are missing is fetched whole either way.
    A series kept only for a feature (``kept_series``, not watched) has its first download
    in the idle window too. The first downloads chosen are added to ``first`` when given; a
    watched code the round passes that a past membership or a feature keeps too counts as one
    of them and is added to ``reached`` (``owner_only``), once.
    """
    all_kept = set(kept_series(s))
    kept = set(all_kept)
    kept -= set(s.scalars(select(WatchlistItem.ticker))) if kept else set()
    if not daily:
        return [row.symbol for row in s.scalars(select(LongPriceSeries).where(
                LongPriceSeries.active.is_(True), LongPriceSeries.retain_from <= last))
                if (not current(row, stamp, last) or stood_in(row, last))
                and not unavailable(row, stamp)
                and not ((row.details.get(FORMER) or row.symbol in kept)
                         and row.complete_through is None)]
    slot = daily_slot(last)
    result = []
    # A past member's first download waits for the idle window, a bounded number per round.
    backfill = config()["former_backfill_per_round"] if idle(stamp) else 0
    reachable = None
    for row in s.scalars(select(LongPriceSeries).where(LongPriceSeries.active.is_(True))
                         .order_by(LongPriceSeries.symbol)):
        pending = row.needs_full or not populated(row)
        # Deleting everything means resume from today, never from the old frontier.
        if row.retain_from > last or unavailable(row, stamp):
            continue
        first_download = bool(row.details.get(FORMER) or row.symbol in kept) and not populated(row)
        if (reached is not None and backfill > 0 and row.details.get(WATCHED)
                and not row.details.get(REACHED) and populated(row)):
            if reachable is None:
                reachable = _reachable(s, all_kept)
            if row.symbol.upper() in reachable:
                # Unwatched, this round would download it: it takes its turn as that would.
                reached.add(row.symbol)
                backfill -= 1
        if first_download and not backfill:
            continue
        slow = weekly(row, last)
        stopped = slow or quiet(row, last) or halted(row, last)
        wait = timedelta(days=7 if slow else 1)
        if row.attempted_at and stamp < row.attempted_at + wait and stopped:
            continue
        if waits_retry(row, last) and stamp < next_try(row, stamp, last):
            continue
        if pending or (stamp >= slot and (not current(row, stamp, last) or stood_in(row, last))):
            backfill -= first_download
            result.append(row.symbol)
            if first_download and first is not None:
                first.add(row.symbol)
            if first_download and reached is not None and row.details.get(WATCHED):
                # A feature's series (marked watched) downloaded by the round as it would be
                # unwatched.
                reached.add(row.symbol)
    return result


def _idle_turn(s, stamp) -> bool:
    """Whether first downloads may run now: the idle-window lease (``iirp.jobs.idle``), asked
    at most once a minute (the scheduler ticks every two seconds)."""
    import time as clock

    from iirp.jobs import idle as window

    if clock.monotonic() - _idle_asked[0] >= IDLE_ASK_SECONDS:
        _idle_asked[:] = [clock.monotonic(), True]
        return window.claim(s, IDLE_KEY, blocked=window.rules(s, stamp), at=stamp).token is not None
    return window.hold(s, IDLE_KEY) is not None


def active_batch(s):
    """The long-term update batch queued or running now, if any."""
    return s.scalar(select(Batch).where(is_open_long_price_update(Batch))
                    .order_by(Batch.created_at.desc()).limit(1))


def schedule(s):
    """Resume a bounded batch, or enqueue missing/new and due daily series, the ones the evening
    needs (``shown``) first."""
    from iirp.jobs import idle as window
    from iirp.jobs.batches import _create
    from iirp.market import tiingo_backfill, tiingo_latest
    from iirp.market.yahoo import digest
    if not s.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"),
                    {"key": int(digest(["long_prices"])[:15], 16)}):
        return
    policy = s.get(CollectionStrategy, "market")
    if not policy or not policy.enabled:
        return
    extensions = reconcile(s) or {}
    active = s.scalar(select(Batch).where(is_long_price_update(Batch),
        Batch.status.in_((*ACTIVE, "PARTIAL"))).order_by(Batch.created_at.desc()).limit(1))
    if active and active.status in ACTIVE:
        window.hold(s, IDLE_KEY)
        return
    stamp = now().astimezone(ET)
    end = final_session(as_of=stamp)
    first, reached = set(), set()
    symbols = due(s, stamp, end, first=first, reached=reached)
    fallback, selected = [], []
    if idle(stamp):
        limit = config()["former_backfill_per_round"] - len(first)
        if limit > 0:
            fallback = tiingo_backfill.due(s, stamp, end)[:limit]
            pending = sorted(set(extensions) - set(symbols) - set(fallback))
            selected = pending[:limit - len(fallback)]
    first.update(fallback)
    symbols = sorted(set(symbols) | set(fallback))
    if (first or reached or selected) and not _idle_turn(s, stamp):
        symbols = [symbol for symbol in symbols if symbol not in first]
        reached = set()
        fallback = []
    elif selected:
        symbols.extend(extend_history(extensions, selected, stamp))
    elif not first and _idle_asked[1]:
        window.release(s, IDLE_KEY)
        _idle_asked[1] = False
    mark_reached(s, reached)
    token = window.hold(s, IDLE_KEY, at=stamp) if fallback else None
    if fallback and not token:
        symbols = sorted(set(symbols) - set(fallback))
    late = tiingo_latest.due(s, stamp, end, asking=symbols)
    if symbols or late:
        _create(s, {"kind": "market_history", "request_id": "long:" + str(uuid4()),
            "purpose": msg("long_prices.purpose"), "tickers": sorted({*symbols, *late}),
            "start_date": str(history_start()), "end_date": str(end),
            "long_prices": True,
            **({"tiingo": fallback, "idle_token": token} if token else {}),
            **({"tiingo_latest": late} if late else {})},
            trigger="automatic", policy_key="market", first=shown(s))


def plan_scope(s, scope, batch, capacity):
    from iirp.jobs.batches import add_job
    from iirp.market import tiingo_latest
    row = s.scalar(select(LongPriceSeries).where(LongPriceSeries.security_id == scope.security_id))
    if not row or not row.active or row.retain_from > final_session():
        scope.status = "READY"
        return
    if scope.status == "READY" and scope.checkpoint.get("generation") == row.generation:
        return
    security = s.get(Security, row.security_id)
    linked = scope.checkpoint.get("job_id")
    prior = s.get(Job, linked) if linked else None
    automatic = batch.trigger == "automatic"
    fallback = automatic and row.symbol in batch.params.get("tiingo", ())
    late = automatic and batch.params.get("tiingo_latest", {}).get(row.symbol)
    if prior and prior.target.get("generation") == row.generation:
        if prior.status in ACTIVE:
            scope.status = "RUNNING"
            return
        if fallback or late:
            scope.status = "READY"
            return
        if prior.status in ("FAILED", "PARTIAL"):
            scope.status, scope.wait_reason = "PARTIAL", prior.error
            mark_unavailable(row, prior.error)
            if not (prior.status == "PARTIAL" and prior.result.get("latest_session_pending")
                    and row.details.get("latest_session_retry")):
                # Anchor genuine failure waits once to the terminal job, not each planner tick.
                failed_at = prior.finished_at or prior.updated_at
                row.attempted_at = max(row.attempted_at, failed_at) if row.attempted_at else failed_at
                row.details = {key: value for key, value in row.details.items() if key != "latest_session_retry"}
                row.details = {**row.details, "error": prior.error}
            if gaps_only(prior):
                scope.status, scope.wait_reason = "READY", None
                scope.checkpoint = {**scope.checkpoint, "generation": row.generation}
            return
        if prior.kind == "market_long_history":
            scope.status = "READY"
            scope.checkpoint = {**scope.checkpoint, "generation": row.generation}
            return
    end = final_session()
    full = fallback or row.needs_full or not has_bars(s, row)
    if late and not tiingo_latest.lacking(row, end):
        scope.status = "READY"
        return
    if not full and current(row, last=end) and not stood_in(row, end):
        # "Update now" already fetched these sessions after this batch was made.
        scope.status = "READY"
        scope.checkpoint = {**scope.checkpoint, "generation": row.generation}
        return
    identity = security.status == "PENDING" or (row.symbol in {"^GSPC", "^IXIC", "^NDX"} and security.status == "VERIFIED_MARKET")
    # A kept series is fetched whatever its instrument once the source has named it.
    if (not fallback and not late and not identity and security.status != "VERIFIED"
            and row.symbol not in kept_series(s)):
        if scope.status != "PARTIAL":
            # A code the source does not verify waits like a failed attempt instead
            # of opening a batch every round (watched ones get no series at all).
            row.attempted_at = now()
        scope.status, scope.wait_reason = "PARTIAL", msg("market.identity_pending")
        mark_unavailable(row, scope.wait_reason)
        return
    shared = None if identity or fallback or late else shared_job(s, row, full)
    if shared is None and capacity[0] <= 0:
        scope.status = "QUEUED"
        return
    if shared is not None:
        job = add_job(s, scope, shared.kind, shared.target)
    else:
        target = series_target(row, full, batch.request_id)
        if fallback:
            target.update(provider="tiingo", idle_token=batch.params["idle_token"])
            identity = False
        elif late:
            target.update(tiingo_latest.target(row, end, late))
            identity = False
        job = add_job(s, scope, "market_identity" if identity else "market_long_history", target)
        job.title = msg("long_prices.job", symbol=row.symbol, start=target["start_date"], end=target["end_date"])
        capacity[0] -= 1
    scope.checkpoint = {**scope.checkpoint, "job_id": job.id}
    scope.status = "RUNNING"


def gaps_only(job):
    """Whether a fetch ended partial only for missing sessions (``long_prices.gaps``).

    Its bars are saved, and the series' own retries follow its gaps: the short retries of a
    late latest session, or the whole-range check of a new gap after ``retry_seconds``; a
    session still missing after them is reported late. Its scope counts as done, so a
    daily update is partial only for failures (no prices, a truncated or reused history).
    """
    from iirp.messages import decode
    return job.status == "PARTIAL" and (decode(job.error) or {}).get("code") == "long_prices.gaps"


def series_target(row, full, round_id):
    """What one fetch of a series asks for: the whole retained range, or the recent sessions."""
    end = final_session()
    month = sessions(end - timedelta(days=40), end)
    recent = month[-config()["recent_sessions"]:]
    start = row.retain_from if full else max(row.retain_from, recent[0])
    if not full and row.complete_through is not None and row.complete_through < recent[0]:
        # After an offline period, include the missed sessions and an overlap;
        # a normal daily run still requests only the configured recent window.
        overlap = sessions(row.complete_through - timedelta(days=40), row.complete_through)[-config()["recent_sessions"]:]
        start = max(row.retain_from, overlap[0])
    if not full:
        # A day the source lost can come back: the same request covers the accepted gaps of the
        # last weeks, and a bar there asks for the whole range; so for a stand-in's session.
        start = min([start, *(day for day in map(date.fromisoformat, [
            *row.details.get("accepted_missing_dates", []), *row.details.get(STAND_INS, [])])
            if month[0] <= day <= end and day >= row.retain_from)])
    return {"symbol": row.symbol, "security_id": row.security_id, "series_id": row.id,
        "generation": row.generation, "start_date": str(start), "end_date": str(end),
        "full": full, "round": round_id, **held(row.details),
        **({"source_symbol": row.details[SOURCE]} if row.details.get(SOURCE) else {})}


def shared_job(s, row, full):
    """A queued or running fetch of this series that already covers the need.

    The daily update and "update now" join it instead of fetching the same
    sessions twice; a whole-range fetch also covers the recent sessions.
    """
    for job in s.scalars(select(Job).where(Job.kind == "market_long_history", Job.status.in_(ACTIVE),
            Job.target["series_id"].astext == row.id).order_by(Job.created_at)):
        if (job.target.get("provider") != "tiingo"
                and job.target.get("generation") == row.generation
                and (job.target.get("full") or not full)
                and job.target.get("end_date") == str(final_session())):
            return job
    return None


def series_job(s, scope, row, round_id, *, full=False):
    """One "update now" fetch of a populated series: its recent sessions, or (after the
    recent ones differed from the saved bars) its whole retained range."""
    from iirp.jobs.batches import add_job
    shared = shared_job(s, row, full)
    if shared is not None:
        return add_job(s, scope, shared.kind, shared.target)
    target = series_target(row, full, round_id)
    job = add_job(s, scope, "market_long_history", target)
    job.title = msg("long_prices.job", symbol=row.symbol, start=target["start_date"], end=target["end_date"])
    return job


def latest_job(s, scope, security, start, end, *, at=None):
    """Fetch now the one session a series lacks for [start, end], if it lacks only the latest.

    A study opened between ``settle_time`` and the daily time needs the session just closed. Its series
    holding everything before gets its recent sessions fetched at once, by the job
    "update now" and the daily update use (shared with them, at most once a day:
    the daily update still checks bars fetched before its time). Returns that job,
    or None when the series is missing or behind by more than this session.
    """
    calendar = security.calendar or "XNYS"
    at = at or now()
    last = final_session(as_of=at, calendar=calendar)
    if end < last or at >= daily_slot(last):
        return None  # From the daily time on, the daily update brings the session.
    row = local_series(s, security.id, start, previous_session(last, calendar))
    if row is None or row.needs_full or row.complete_through != previous_session(last, calendar):
        return None
    return series_job(s, scope, row, "close:" + str(last))


def differs(stored, values):
    absolute, relative = (Decimal(str(config()[key])) for key in ("absolute_tolerance", "relative_tolerance"))
    return any(abs(getattr(stored, key) - values[key]) > max(absolute, abs(getattr(stored, key)) * relative)
               for key in ("open", "high", "low", "close"))


ACTIONS = ("dividends", "splits")
WRITTEN = (*FIELDS, "status", "reason", "provider")


def _changed_actions(stored, records):
    """Whether a split is among the saved or the answered bars, or their dividends differ.

    A dividend both hold alike says nothing about the prices around it, which leave cash
    dividends out; one that only the saved bars or only the answer hold counts as different.
    Amounts are compared within the price tolerance: the store rounds the source's digits.
    """
    if any(bar.splits for bar in stored) or any(values["splits"] for values in records.values()):
        return True
    saved = {bar.session_date: bar.dividends for bar in stored if bar.dividends}
    answered = {day: values["dividends"] for day, values in records.items() if values["dividends"]}
    tolerance = Decimal(str(config()["absolute_tolerance"]))
    return saved.keys() != answered.keys() or any(
        abs(saved[day] - answered[day]) > tolerance for day in saved)


def _same_bar(bar, values):
    return bar is not None and all(getattr(bar, key) == values[key] for key in WRITTEN)


def keep_dividends(s, row, records, stored=None):
    """Keep saved dividends a later response leaves out on bars whose prices did not change.

    Yahoo has answered whole ranges without ex-dividend events it reported before, the
    bars themselves unchanged; such an answer must not erase them. A changed amount, or
    a bar whose prices changed (a split adjusts both), is taken as answered. ``stored``
    holds the saved bars of a recent window; a whole range reads its saved dividends.
    Returns the sessions whose dividend was kept.
    """
    if stored is None:
        stored = s.scalars(select(LongPriceBar).where(LongPriceBar.cache_id == row.id,
            LongPriceBar.session_date.between(min(records), max(records)),
            has_dividend(LongPriceBar))).all()
    kept = []
    for bar in stored:
        values = records.get(bar.session_date)
        if values and bar.dividends and not values["dividends"] and not differs(bar, values):
            values["dividends"] = bar.dividends
            # A kept dividend stays its source's (``licensed``).
            values["provider"] = bar.provider
            kept.append(str(bar.session_date))
    if kept:
        logging.info("long-term prices kept dividends the source left out symbol=%s sessions=%s",
                     row.symbol, ",".join(sorted(kept)))
    return sorted(kept)


def keep_unanswered(s, row, records, gaps, stored=None, calendar="XNYS"):
    """The sessions among an answer's ``gaps`` whose saved bars stay: the source lost the day.

    On 2026-12-23 Yahoo answered 2026-12-22 without prices for every code, a day saved the
    evening before; a whole range written as answered erased it. A saved bar stays while the
    nearest saved sessions the answer holds, before and after it, show the prices are still on
    the same basis: they are as saved (one of the two latest may have had its usual correction,
    within ``join_tolerance``) and have the same split. With other prices there, or a split on a
    session after the saved ones, nothing is kept. ``stored`` holds the saved bars of a recent
    window; a whole range reads those in its gaps, and only when there are some their neighbours.
    """
    if not gaps:
        return set()
    if stored is None:
        held_days = s.scalars(select(LongPriceBar.session_date).where(
            LongPriceBar.cache_id == row.id, LongPriceBar.session_date.in_(gaps))).all()
        if not held_days:
            return set()
        around = timedelta(days=40)
        stored = s.scalars(select(LongPriceBar).where(
            LongPriceBar.cache_id == row.id, LongPriceBar.session_date.between(
                min(held_days) - around, max(held_days) + around))).all()
    else:
        held_days = [bar.session_date for bar in stored if bar.session_date in gaps]
    if not held_days:
        return set()
    last = max(date.fromisoformat(row.details.get("last_bar") or "0001-01-01"),
               max(bar.session_date for bar in stored))
    if any(values["splits"] for day, values in records.items() if day > last):
        return set()
    latest = sessions(last - timedelta(days=40), last, calendar)[-2:]
    tolerance = Decimal(str(config()["join_tolerance"]))

    def fits(bar):
        values = records[bar.session_date]
        return (bar.splits or 0) == (values["splits"] or 0) and (not differs(bar, values) or (
            bar.session_date in latest and abs(values["close"] / bar.close - 1) <= tolerance))

    shared = sorted((bar for bar in stored if bar.session_date in records), key=lambda bar: bar.session_date)
    kept = set()
    for day in held_days:
        before = [bar for bar in shared if bar.session_date < day][-1:]
        after = [bar for bar in shared if bar.session_date > day][:1]
        if (before or after) and all(map(fits, before + after)):
            kept.add(day)
    if kept:
        logging.info("long-term prices kept sessions the source left out symbol=%s sessions=%s",
                     row.symbol, ",".join(sorted(map(str, kept))))
    return kept


def recent_revision(stored, records, changed, complete_through, end, calendar, actions_told):
    """Price-only corrections to the last two stored sessions, at most two sessions behind end.

    The source corrects a day's prices by cents after its close, every day for some series. With
    a dividend already saved in the window that is still all there is: on 2026-12-21, 65 of 72
    whole-range fetches were asked for next to such a dividend, and none changed an older bar.
    """
    if not changed or not actions_told:
        return False
    latest = min(end, max(max(bar.session_date for bar in stored), complete_through or date.min))
    recent = set(sessions(latest - timedelta(days=40), latest, calendar)[-2:])
    current = set(sessions(end - timedelta(days=40), end, calendar)[-3:])
    if not {bar.session_date for bar in changed} <= recent & current:
        return False
    return not _changed_actions(stored, records)


def write_bars(s, rows, *, update):
    """Insert bars, replacing (``update``) or keeping saved ones; returns the sessions added when
    keeping them. One execution of many rows: the driver sends them in batches, each under
    PostgreSQL's 65,535 parameters per statement, with one compiled statement."""
    if not rows:
        return []
    table = LongPriceBar.__table__
    statement, keys = insert(table), [table.c.cache_id, table.c.session_date]
    if update:
        s.execute(statement.on_conflict_do_update(
            index_elements=keys, set_={key: statement.excluded[key] for key in WRITTEN}), rows)
        return []
    return s.execute(statement.on_conflict_do_nothing(index_elements=keys)
                     .returning(table.c.session_date), rows).scalars().all()


def _stand_ins(s, row, records, full, left_out):
    """What an answer does to the sessions a stand-in source filled (``STAND_INS``): those whose
    bar stays, and how far each replaced bar was from the answer's (relative)."""
    held = set(map(date.fromisoformat, row.details.get(STAND_INS, [])))
    replaced = {}
    for bar in s.scalars(select(LongPriceBar).where(
            LongPriceBar.cache_id == row.id, LongPriceBar.provider.is_not(None),
            LongPriceBar.session_date.in_(held & records.keys()))) if held else ():
        values = records[bar.session_date]
        replaced[str(bar.session_date)] = {
            key: f"{float(getattr(bar, key) / values[key] - 1):.6f}"
            for key in ("open", "high", "low", "close", "volume") if values[key]}
    kept = held & left_out if full else held - records.keys()
    return sorted(map(str, kept)), replaced


def validated_records(row, security, response, expected, end):
    """The answer's valid bars, the days it answered, the days with an invalid bar and why, and
    the days whose dividend and split are not told on a valid bar: True where an invalid bar
    gives one, False where they are only left out."""
    from iirp.market.yahoo import number, validate_bar

    records, observed, invalid, untold = {}, set(), {}, {}
    for record in response.get("records", []):
        day = date.fromisoformat(record["date"])
        if day not in expected:
            continue
        if day in observed:
            raise UserError("market.duplicate_session")
        observed.add(day)
        actions = [number(record.get(key)) for key in ACTIONS]
        values, status, reason = validate_bar(record, security, end)
        if status != "VALID":
            if actions != [0, 0]:
                untold[day] = any(actions)
            invalid[str(day)] = reason
            continue
        if None in actions:
            untold[day] = False
        records[day] = {"cache_id": row.id, "session_date": day,
            **{key: values[key] for key in ("open", "high", "low", "close", "volume")},
            **dict(zip(ACTIONS, actions)),
            "status": "VALID", "reason": None, "provider": None}
    return records, observed, invalid, untold


def persist(s, job, response):
    """Publish only complete, validated exchange sessions under the caller's fence."""
    from iirp.market.yahoo import price_identity_conflicts
    lock(s)
    row = s.get(LongPriceSeries, job.target["series_id"], with_for_update=True)
    if not row or not row.active or row.generation != job.target["generation"]:
        return {"cached": True, "records": 0, "superseded": True}
    row.attempted_at = now()
    previous_retry = row.details.get("latest_session_retry", {})
    # A count kept without its session (one per attempt) starts again.
    counted = row.details.get(EMPTY_THROUGH)
    empty = row.details.get(EMPTY_ANSWERS, 0) if counted else 0
    row.details = {key: value for key, value in row.details.items()
                   if key not in ("latest_session_retry", EMPTY_ANSWERS, EMPTY_THROUGH)}
    security = s.get(Security, row.security_id)
    conflicts = price_identity_conflicts(s, security, response, response.get("provider", "yfinance"))
    if conflicts:
        return {"cached": False, "reason": msg("common.items", items=conflicts), "records": 0}
    start = max(row.retain_from, date.fromisoformat(job.target["start_date"]))
    end = min(final_session(calendar=security.calendar or "XNYS"), date.fromisoformat(job.target["end_date"]))
    # Sessions the series' own exchange is closed on hold no bar to expect (``KeptSeries``).
    own = kept_series(s).get(row.symbol, (None, None))[1]
    expected = set(sessions(start, end, security.calendar or "XNYS"))
    expected -= closed_sessions(start, end, own, security.calendar or "XNYS") if own else set()
    records, observed, invalid, untold = validated_records(
        row, security, response, expected, end)
    if not records:
        row.details = {**row.details, EMPTY_ANSWERS: empty + (counted != str(end)),
                       EMPTY_THROUGH: str(end)}
        return {"cached": False, "reason": msg("market.empty_response"), "records": 0}
    if (not job.target["full"] and held(row.details) and row.complete_through is not None
            and late(s, row, start, min(records))):
        # A stock trading again after a long halt also answers a window asked from inside
        # the halt late; its whole range tells it from a later holder of the code.
        row.needs_full = True
        row.generation += 1
        return {"cached": True, "records": 0, "correction": True}
    # A whole range much shorter than the saved bars: they are kept (``keep_saved``).
    saved = job.target["full"] and truncated(s, row, start, end, observed, min(records))
    # Only bars kept against the answer are told from a later holder's by its last bar.
    if reused(s, row, start, min(records), job.target["full"], max(records) if saved else None):
        row.details = {**row.details, REUSED: row.details.get(REUSED)
                       or str(now().astimezone(ET).date()),
                       **({REUSED_LAST: str(max(records))} if row.complete_through is not None
                          else {})}
        # A watched stock's first download is the code's company, kept for the watchlist.
        if not (row.details.get(WATCHED) and row.complete_through is None):
            return {"cached": False, "reason": msg("long_prices.ticker_reused"), "records": 0}
    elif saved:
        if stopped_member(s, row, start, records):
            unmark_reused(row)
            row.details = {**row.details, UNAVAILABLE: row.details.get(UNAVAILABLE)
                           or str(now().astimezone(ET).date())}
        return keep_saved(s, row, records, observed, saved, end, security.calendar or "XNYS")
    elif (REUSED in row.details and job.target["full"] and row.complete_through is not None
          and own_bars(s, row, min(records))):
        # The whole range answered by the series' own company clears an earlier mark.
        unmark_reused(row)
    # Gaps at the beginning may be pre-listing; internal/trailing gaps cannot mark coverage complete.
    first_observed = min(observed)
    gaps = {day for day in expected if day >= first_observed} - records.keys()
    previous_gaps = set(row.details.get("missing_dates", []))
    known_gaps = set(row.details.get("accepted_missing_dates", []))
    revised = []
    stored = [] if job.target["full"] else s.scalars(select(LongPriceBar).where(
        LongPriceBar.cache_id == row.id, LongPriceBar.session_date.in_(expected))).all()
    # Saved sessions the source lost are no gaps; an action on such a day is taken as answered.
    left_out = keep_unanswered(s, row, records, gaps - {day for day, given in untold.items() if given},
                               None if job.target["full"] else stored, security.calendar or "XNYS")
    gaps -= left_out
    invalid = {day: reason for day, reason in invalid.items() if date.fromisoformat(day) not in left_out}
    grew = job.target["full"] and stretch_grew(gaps, previous_gaps, max(records))
    if not job.target["full"]:
        # A recent window must preserve older gaps. Repairs and newly bad days
        # require a complete response before accepting the new gap set.
        gaps |= {date.fromisoformat(day) for day in previous_gaps
                 if not str(start) <= day <= str(end)}
        # A newly unavailable latest session, or its later repair, needs only
        # the recent window. Changes to older gap evidence still require full verification.
        gap_change = previous_gaps ^ {str(day) for day in gaps}
        latest_change = gap_change <= {str(end)} and (
            only_latest(gaps, known_gaps, end) or previous_retry.get("date") == str(end))
        changed = [bar for bar in stored
                   if bar.session_date in records and differs(bar, records[bar.session_date])]
        local_revision = not row.needs_full and recent_revision(
            stored, records, changed, row.complete_through, end, security.calendar or "XNYS",
            bool(response.get("actions_complete")) and untold.keys() <= left_out)
        grew = stretch_grew(gaps, previous_gaps, max(records), stored)
        if ((changed and not local_revision) or (gap_change and not latest_change and not grew)):
            row.needs_full = True
            row.generation += 1
            return {"cached": True, "records": 0, "correction": True}
        revised = sorted(str(bar.session_date) for bar in changed)
    kept = keep_dividends(s, row, records, None if job.target["full"] else stored)
    stand_ins, replaced = _stand_ins(s, row, records, job.target["full"], left_out)
    if job.target["full"]:
        s.execute(delete(LongPriceBar).where(
            LongPriceBar.cache_id == row.id,
            *([LongPriceBar.session_date.not_in(left_out)] if left_out else [])))
    previous = {bar.session_date: bar for bar in stored}
    # Unchanged overlap bars are not rewritten.
    writes = [values for day, values in records.items() if not _same_bar(previous.get(day), values)]
    write_bars(s, writes, update=True)
    row.start_date = row.retain_from if job.target["full"] else min(row.start_date or start, start)
    latest_pending = (only_latest(gaps, known_gaps, end) and not grew
                      and end == final_session(calendar=security.calendar or "XNYS"))
    row.end_date = end
    row.complete_through = max(records) if latest_pending else end
    missing_dates = sorted(str(day) for day in gaps)
    accepted = not latest_pending and bool(gaps) and bool(row.fetched_at) and (
        confirmed(row, missing_dates, previous_gaps, job.target["full"], grew)
        # The latest session, retried beside gaps accepted before, has come.
        or previous_retry.get("date") == str(end) and set(missing_dates) == known_gaps)
    row.fetched_at, row.needs_full = now(), bool(gaps) and not accepted and not latest_pending
    reason = msg("long_prices.gaps", count=len(gaps)) if gaps else ""
    row.details = {**tally(s, row),
                   "missing_dates": missing_dates,
                   "accepted_missing_dates": (missing_dates if accepted else
                                              sorted(known_gaps & set(missing_dates))
                                              if latest_pending else []),
                   "invalid_dates": {**({day: reason for day, reason in row.details.get("invalid_dates", {}).items()
                       if not str(start) <= day <= str(end)} if not job.target["full"] else {}), **invalid},
                   "reason": reason, "provider": response.get("provider", "yfinance"),
                   **held(row.details),
                   **({STAND_INS: stand_ins} if stand_ins else {}),
                   **{key: row.details[key] for key in (REUSED, REUSED_LAST, SOURCE, STAND_IN_ASKED)
                      if key in row.details}}
    if latest_pending:
        attempts = previous_retry.get("attempts", 0) if previous_retry.get("date") == str(end) else 0
        row.details = {**row.details, "latest_session_retry": {"date": str(end), "attempts": attempts + 1}}
    return {"cached": not row.needs_full and not latest_pending, "records": len(records), "reason": reason,
            **({"latest_session_pending": True} if latest_pending else {}),
            **({"revised_sessions": revised} if revised else {}),
            **({"kept_sessions": sorted(map(str, left_out))} if left_out else {}),
            **({"stand_ins_replaced": replaced} if replaced else {}),
            **({"kept_dividends": kept} if kept else {})}


def local_series(s, security_id, start=None, end=None):
    """The active series of a security holding bars (covering ``start``–``end``), or None.

    A stopped series keeps its bars but is not read: its stock reads the 24-hour cache, as
    does a guest's read of a series kept only for the owner (``guest_hidden``).
    """
    row = s.scalar(select(LongPriceSeries).where(LongPriceSeries.security_id == security_id,
                                                 LongPriceSeries.active.is_(True)))
    if not row or not row.fetched_at or row.start_date is None or row.complete_through is None:
        return None
    if guest_hidden(s, [row]):
        return None
    if start is not None:
        from iirp.market.cache import covers
        security = s.get(Security, security_id)
        if not covers(row, start, end, security.calendar or "XNYS"):
            return None
    return row if has_bars(s, row) else None


def materialize(s, row, start=None):
    """One disposable analysis input, rebuilt from local facts without a provider task.

    The copy's id is part of every analysis input key, so an unexpired copy of
    the same series state is returned as it is: rebuilding identical bars would
    make every finished computation obsolete. It holds the configured years
    (``history_start``), or from a month before ``start`` when a request needs
    earlier sessions: a series kept from an earlier year is not copied whole for
    every analysis.
    """
    from iirp.market.cache import BUFFER_DAYS, persist_prices
    first = history_start() if start is None else min(start - timedelta(days=BUFFER_DAYS), history_start())
    first = max(row.start_date, first)
    source = {"generation": row.generation, "fetched_at": row.fetched_at.isoformat(),
              "start_date": str(row.start_date), "end_date": str(row.end_date),
              "complete_through": str(row.complete_through)}
    saved = s.scalar(select(PriceCache).where(PriceCache.security_id == row.security_id,
                                              PriceCache.expires_at > now()))
    if (saved is not None and saved.provider == "local_long_prices"
            and saved.details.get("series") == source and saved.start_date <= first):
        return saved
    records = [{"date": bar.session_date.isoformat(), **{key: str(getattr(bar, key)) if getattr(bar, key) is not None else None for key in FIELDS}}
               for bar in s.scalars(select(LongPriceBar).where(
                   LongPriceBar.cache_id == row.id, LongPriceBar.session_date >= first)
                   .order_by(LongPriceBar.session_date))]
    job = SimpleNamespace(target={"security_id": row.security_id, "start_date": str(first), "end_date": str(row.end_date)})
    persist_prices(s, job, {"provider": "local_long_prices", "records": records,
                           "complete_through": str(row.complete_through)})
    cache = s.scalar(select(PriceCache).where(PriceCache.security_id == row.security_id))
    if cache.provider == "local_long_prices":
        cache.details = {**cache.details, "series": source,
            "accepted_missing_dates": row.details.get("accepted_missing_dates", [])}
    return cache


def start_manage(s, action):
    """Save the deletion frontier (or clear it to refill) and return the start every series
    gets. Saved first: a deletion that stops part way is finished by ``reconcile``."""
    if action not in ("all", "year", "half_year", "quarter", "refill"):
        raise UserError("long_prices.action_invalid")
    today = now().astimezone(ET).date()
    cutoff = history_start() if action == "refill" else today if action == "all" else today - relativedelta(
        months={"year": 12, "half_year": 6, "quarter": 3}[action])
    saved = s.get(Preferences, 1, with_for_update=True)
    if saved is None:
        saved = Preferences(id=1, values={})
        s.add(saved)
    old = saved.values.get("long_prices", {}).get("retain_from")
    if action == "refill":
        # Refilling returns to the configured start, which keeps moving each January.
        saved.values = {key: value for key, value in saved.values.items() if key != "long_prices"}
    else:
        frontier = cutoff if not old else max(cutoff, date.fromisoformat(old))
        saved.values = {**saved.values, "long_prices": {"retain_from": str(frontier)}}
    saved.version = (saved.version or 0) + 1
    return cutoff


def manage(s, action, *, point=None, seconds=float("inf")):
    """Delete the bars before the action's day, or ask for every series' whole range again.

    Does the series from ``point`` on for ``seconds``, and returns where the next call goes on:
    the start given to every series, the last series done and how many; ``done`` once all are.
    """
    lock(s)
    if point is None:
        point = {"cutoff": str(start_manage(s, action)), "after": "", "series": 0}
    cutoff, turn = date.fromisoformat(point["cutoff"]), Turn(seconds)
    while turn.more():
        row = s.scalar(select(LongPriceSeries).where(LongPriceSeries.id > point["after"])
                       .order_by(LongPriceSeries.id).limit(1).with_for_update()
                       .execution_options(populate_existing=True))
        if row is None:
            return {**point, "done": True}
        _manage_series(s, row, action, cutoff)
        s.flush()
        point = {**point, "after": row.id, "series": point["series"] + 1}
    return point


def _manage_series(s, row, action, cutoff):
    row.generation += 1
    if action == "refill" and "tiingo" in row.details:
        receipt = row.details["tiingo"]
        row.details = {**row.details, "tiingo": {**receipt, "retry_at": now().isoformat()}}
    row.retain_from = cutoff if action == "refill" else max(row.retain_from, cutoff)
    row.needs_full = action == "refill"
    row.attempted_at = None
    if action != "refill":
        s.execute(delete(LongPriceBar).where(LongPriceBar.cache_id == row.id,
            True if action == "all" else LongPriceBar.session_date < cutoff))
        row.start_date = max(row.start_date, cutoff) if row.start_date else None
        recount(s, row)
    row.details = {**row.details,
        **{key: ([] if action == "refill" else [day for day in row.details.get(key, [])
            if day >= str(row.retain_from)]) for key in ("missing_dates", "accepted_missing_dates")},
        "invalid_dates": {day: reason for day, reason in row.details.get("invalid_dates", {}).items()
            if action != "refill" and day >= str(row.retain_from)}}
    # An old input must not hide a user-requested deletion or refilling frontier.
    s.execute(delete(PriceCache).where(PriceCache.security_id == row.security_id))


def run_manage(job, stopping=lambda: False):
    """``manage`` as a job: a few series per transaction. The point reached is in the job's
    checkpoint, so a pause, a restart or a lock timeout goes on from there."""
    from iirp.jobs.queue import fenced

    reached = {}

    def write(s, current):
        reached.update(manage(s, current.target["action"], point=(current.checkpoint or {}).get("manage"),
                              seconds=TURN_SECONDS))
        current.checkpoint = {**(current.checkpoint or {}), "manage": dict(reached)}

    while not reached.get("done"):
        if stopping() or not fenced(job, business_write=write):
            return False
    return fenced(job, status="SUCCEEDED", done=1, result={
        "message": msg("long_prices.managed"), "series": reached["series"]})


def enqueue_manage(s, action):
    lock(s)
    job = Job(kind="market_long_manage", title=msg("long_prices.manage_job"),
        target={"action": action}, idempotency_key=str(uuid4()), priority=50, progress_total=1)
    s.add(job)
    s.flush()
    s.add(Subscription(job_id=job.id, source="manual"))
    return job.id


def status(s):
    from iirp.market.membership import left
    rows = s.scalars(select(LongPriceSeries).order_by(LongPriceSeries.symbol)).all()
    departed = left(s)
    # Each series keeps its count and first and last session (``tally``); no bar is read.
    bars = sum(row.details["records"] for row in rows if populated(row))
    spans = bar_range(s, rows).values()
    first = min((span[0] for span in spans), default=None)
    last = max((span[1] for span in spans), default=None)
    size = s.scalar(text("SELECT pg_total_relation_size('long_price_bar') + pg_total_relation_size('long_price_series')"))
    policy = s.get(CollectionStrategy, "market")
    latest = final_session()
    pending = s.scalar(select(func.count()).select_from(Job).where(Job.kind == "market_long_history", Job.status.in_(ACTIVE)))
    holding = {row.id for row in rows if populated(row)}
    # Tried weekly: the source has no prices for the code (none ever, or none lately).
    silent_rows = [row for row in rows if row.active and weekly(row, latest)]
    silent_spans = bar_range(s, silent_rows)
    gaps = [{"symbol": row.symbol, "dates": row.details.get("missing_dates", []),
             "accepted": set(row.details.get("missing_dates", [])) <= set(row.details.get("accepted_missing_dates", []))} for row in rows if row.active and row.details.get("missing_dates")]
    ready = {row.id for row in rows if row.id in holding and not row.needs_full
             and set(row.details.get("missing_dates", [])) <= set(row.details.get("accepted_missing_dates", []))}
    return {"gap_symbols": len(gaps), "gap_days": sum(len(item["dates"]) for item in gaps), "gaps": gaps,
        "symbols": len(rows), "active_symbols": sum(row.active for row in rows), "ready_symbols": sum(row.active and row.id in ready for row in rows),
        "bars": bars, "start_date": first, "end_date": last, "bytes": size,
        "updated_at": max((row.fetched_at for row in rows if row.fetched_at), default=None),
        "status": "paused" if not policy or not policy.enabled else "backfilling" if pending or any(
            row.active and row.id not in ready and not row.details.get(UNAVAILABLE)
            and row not in silent_rows for row in rows) else "ready",
        "history_years": config()["history_years"], "pending_jobs": pending,
        # Former members keep updating; the day is when they last left a list.
        "removed": [{"symbol": row.symbol, "removed_on": departed[row.symbol]} for row in rows
                    if row.details.get(FORMER) and row.symbol in departed
                    and not row.details.get(REUSED)],
        "quiet": [row.symbol for row in rows if row.active and quiet(row, latest)],
        "silent": [{"symbol": row.symbol, "last_bar": silent_spans.get(row.id, (None, None))[1]}
                   for row in silent_rows]}
