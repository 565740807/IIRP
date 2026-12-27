"""The user's watched stock codes, when each one's news was last seen, and its marks.

Codes are kept in the form they are compared in (``ticker_key``: upper case, "."
read as "-"), so BRK.B and BRK-B are one entry; at most ``LIMIT`` are kept. The
list, its order, the time each code's company page last read its data (``seen_at``) and
the big-move threshold live in the database, so every browser sees the same list and
they are part of every backup. New codes join the
end of the list (a pasted list in the pasted order); the reader can reorder it.

Adding, importing and reading the list only read and write local tables: no
source is asked, and no price, identity or classification refresh is queued. A
code without any local data is kept as given; its name is simply unknown. The
scheduler's next round keeps the daily prices of watched codes long-term
(``market.long_prices.reconcile``) while market collection is on.

A guest process (``iirp.access.guest``) never reads the owner's list. A guest with an identity
keeps their own in their sandbox (``guest_watchlist_item``, its preferences in
``iirp.guest.preferences``; at most ``GUEST_LIMIT`` codes, gone three hours after their first
save), which nothing else reads but the worker carrying out that guest's request (read only): it
is not kept long-term, read ahead or noticed. Any other guest has an empty list.
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import delete, false, func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from iirp import stored_preferences
from iirp.access import guest
from iirp.insider.activity import ticker_key
from iirp.insider.overview import states_any, ticker_tokens
from iirp.messages import UserError
from iirp.models import (
    IndexConstituent,
    Issuer,
    LongPriceSeries,
    OverviewSnapshot,
    Preferences,
    Security,
    WatchlistItem,
    now,
)

LIMIT = 500
# A guest's list (``iirp.guest`` sandbox data limits).
GUEST_LIMIT = 100
# A stock code: letters and digits, then up to two class suffixes after "-" (BRK-B, BF-B).
FORM = re.compile(r"[A-Z0-9]{1,10}(?:-[A-Z0-9]{1,5}){0,2}")
# Commas, spaces and new lines separate pasted codes (also full-width commas and semicolons).
SEPARATORS = re.compile(r"[\s,;，；、]+")
IMPORT_TEXT_LIMIT = 10_000
PREFERENCES_KEY = "watchlist"
# A day's move of at least this many percent (either way) marks a stock; the reader can
# choose another from MOVE_THRESHOLDS.
MOVE_THRESHOLD = 5.0
MOVE_THRESHOLDS = (1.0, 20.0, 0.5)
# The closes behind the small line of each stock on the board (about two months of sessions).
TREND_SESSIONS = 40


@dataclass(frozen=True, eq=False)
class Scope:
    """Whose list a request reads and writes: the owner's table, or a guest's sandbox rows."""
    model: type = WatchlistItem
    # Conditions that keep the rows of this list, and the values its new rows carry.
    where: tuple = ()
    values: dict = field(default_factory=dict)
    limit: int = LIMIT
    sandbox: str | None = None

    @property
    def order(self):
        # The reader's order, then (for codes written without a place) when added.
        return self.model.position, self.model.added_at, self.model.ticker

    @property
    def columns(self):
        return self.model.ticker, self.model.added_at, self.model.seen_at

    def rows(self, *columns):
        return select(*(columns or self.columns)).where(*self.where)

    @property
    def lock(self):
        """The advisory lock serializing this list's changes; None for a guest's empty list."""
        if self.model is WatchlistItem:
            return "iirp.watchlist"
        return f"iirp.watchlist:{self.sandbox}" if self.sandbox else None


OWNER = Scope()
SCOPE = "iirp.watchlist.scope"


def _guest_scope(s, save):
    from iirp.guest import open_sandbox, sandbox
    from iirp.models import GuestWatchlistItem as Item

    # An anonymous guest has no sandbox, and may not open one (403).
    found = open_sandbox(s) if save else sandbox(s)
    if found is None:
        return Scope(Item, (false(),), limit=GUEST_LIMIT)
    return Scope(Item, (Item.sandbox_id == found.id,), {"sandbox_id": found.id}, GUEST_LIMIT,
                 found.id)


def _requested_scope(sandbox_id):
    """The list of the guest whose request the worker carries out (``iirp.guest.REQUEST``),
    read only: their codes answer as theirs, never the owner's."""
    from iirp.models import GuestWatchlistItem as Item

    return Scope(Item, (Item.sandbox_id == sandbox_id,), limit=GUEST_LIMIT)


def scope(s, save=False):
    """The list this request reads; ``save`` opens a guest's sandbox with their first save. A
    session keeps the guest's scope once found."""
    if not guest():
        from iirp.guest import REQUEST

        asked = REQUEST.get()
        return OWNER if asked is None else _requested_scope(asked["sandbox"])
    found = s.info.get(SCOPE)
    if found is None or (save and found.sandbox is None):
        found = s.info[SCOPE] = _guest_scope(s, save)
    return found


def parse_ticker(value):
    """The compared form of one code, or None when it is not a stock code; a leading "$" is dropped."""
    key = ticker_key(value).removeprefix("$")
    return key if FORM.fullmatch(key) else None


def _lock(s, list_=OWNER):
    # Adds, removals, reorders and acknowledgements are serialized, so the limit holds, no two
    # codes share a place, and a reorder sees a removal whole when two browsers change the
    # list at once. Each guest's list has its own lock.
    if list_.lock:
        s.execute(text("SELECT pg_advisory_xact_lock(hashtext(:name))"), {"name": list_.lock})


def keys(s):
    list_ = scope(s)
    return list(s.scalars(list_.rows(list_.model.ticker).order_by(list_.model.ticker)))


def sandbox_keys(s, sandbox_id):
    """A guest's codes, for work the worker does for them after their request (a computation
    their request queued)."""
    list_ = _requested_scope(sandbox_id)
    return list(s.scalars(list_.rows(list_.model.ticker).order_by(list_.model.ticker)))


def _names(s, wanted):
    """Code → (name, issuer id) from local tables: the index lists (ordinary case),
    then saved securities, then SEC issuers; a code none of them knows is absent."""
    from iirp.access import for_guest
    from iirp.market import long_prices

    if not wanted:
        return {}
    names, issuers = {}, {}
    normal = func.upper(func.replace(IndexConstituent.ticker, ".", "-"))
    for ticker, name, cik in s.execute(select(IndexConstituent.ticker, IndexConstituent.name, IndexConstituent.cik)
                                       .where(normal.in_(wanted)).order_by(IndexConstituent.index_name)):
        names.setdefault(ticker_key(ticker), name)
        if cik:
            issuers.setdefault(ticker_key(ticker), cik)
    symbol = func.upper(func.replace(Security.symbol, ".", "-"))
    for ticker, name in s.execute(select(Security.symbol, Security.name).where(symbol.in_(wanted), Security.name != "")):
        names.setdefault(ticker_key(ticker), name)
    for issuer, name, ticker in s.execute(
            select(Issuer.id, Issuer.name, Issuer.ticker).where(states_any(Issuer.ticker, wanted)).order_by(Issuer.id)):
        for key in ticker_tokens(ticker) & set(wanted):
            names.setdefault(key, name)
            issuers.setdefault(key, issuer)
    # A series the scheduler opened for a watched code counts once it has been fetched; for a
    # guest, not one kept only for the owner.
    rows = s.execute(select(func.upper(LongPriceSeries.symbol),
                            LongPriceSeries.details.has_key(long_prices.WATCHED)).where(
        func.upper(LongPriceSeries.symbol).in_(wanted), LongPriceSeries.fetched_at.is_not(None))).all()
    marked = [code for code, watched in rows if watched]
    hidden = long_prices.owner_only(s, marked) if marked and for_guest() else set()
    series = {code for code, _ in rows} - hidden
    return {key: (names.get(key), issuers.get(key), key in names or key in issuers or key in series)
            for key in wanted}


def _saved(s):
    if guest():
        from iirp.guest import preferences

        row = preferences.saved(s)
    else:
        row = stored_preferences.saved(s)
    return ((row.values or {}).get(PREFERENCES_KEY) or {}) if row else {}


def acknowledged_at(s):
    value = _saved(s).get("acknowledged_at")
    return datetime.fromisoformat(value) if value else None


def move_threshold(s):
    """The big-move threshold in percent."""
    return float(_saved(s).get("move_threshold", MOVE_THRESHOLD))


def _save(s, keep=lambda saved: True, **values):
    """Write the watchlist's preferences when ``keep`` accepts the saved ones (read locked)."""
    if guest():
        from iirp.guest import preferences

        preferences.save(s, PREFERENCES_KEY,
                         lambda saved: {**saved, **values} if keep(saved) else None)
        return
    from iirp.jobs.batches import defaults

    defaults(s)
    row = s.get(Preferences, 1, with_for_update=True)
    saved = (row.values or {}).get(PREFERENCES_KEY) or {}
    if keep(saved):
        row.values = {**row.values, PREFERENCES_KEY: {**saved, **values}}
        row.version += 1


def set_move_threshold(s, value):
    """Keep a new threshold: from 1 to 20 percent in steps of 0.5."""
    low, high, step = MOVE_THRESHOLDS
    if not low <= value <= high or (value / step) % 1:
        raise UserError("watchlist.threshold_invalid", low=low, high=high, step=step)
    _save(s, move_threshold=float(value))


def state(s):
    list_ = scope(s)
    rows = list(s.execute(list_.rows().order_by(*list_.order)))
    known = _names(s, [row.ticker for row in rows])
    return {
        "items": [{"ticker": row.ticker, "name": known[row.ticker][0], "issuer_id": known[row.ticker][1],
                   "local": known[row.ticker][2], "added_at": row.added_at, "seen_at": row.seen_at}
                  for row in rows],
        "limit": list_.limit,
        "acknowledged_at": acknowledged_at(s),
        "move_threshold": move_threshold(s),
    }


def _quiet(s, wanted, at):
    """The watched codes whose long-term series gets no new bars (``long_prices.quiet``)."""
    from iirp.analysis.calendar import last_completed_session
    from iirp.market.long_prices import guest_hidden, quiet

    last = last_completed_session(at)
    rows = list(s.scalars(select(LongPriceSeries).where(
        func.upper(LongPriceSeries.symbol).in_(wanted), LongPriceSeries.active.is_(True))))
    hidden = guest_hidden(s, rows)
    return {row.symbol.upper() for row in rows if row.symbol.upper() not in hidden
            and quiet(row, last)}


def _quote(today):
    """The list's view of ``stocks_today``: the same price and change as the stock's page header."""
    change = today["today"]
    intraday = change["mode"] == "intraday"
    return {"price": today["price"], "currency": today["currency"], "change": change["value"],
            "session": change["mode"], "end_date": change["end_date"],
            "as_of": change["as_of"] if intraday else today["quoted_at"],
            # Only an intraday price can lag; a close is final.
            "delayed": intraday and change["delayed"], "fetched_at": today["fetched_at"]}


def _board_sector(sector):
    # The sector the analysis page compares with automatically, named as on the home strip;
    # a code no rule places is "other".
    if sector is None:
        return {"id": "other", "name_key": "ui.watchlist.rail.sector.other"}
    return {"id": sector, "name_key": f"ui.sectors.name.{sector}"}


def board_facts(s, at, checkpoint=None):
    """Unpriced metadata and Insider candidates, read ahead without any quote dependency."""
    from datetime import timedelta

    from iirp.insider.activity import NEWS_DAYS, new_trade_rows
    from iirp.market.classification import sectors_of
    from iirp.watchlist_marks import covered_filings

    list_ = scope(s)
    rows = list(s.execute(list_.rows().order_by(*list_.order)))
    wanted = [row.ticker for row in rows]
    starts = {row.ticker: _start(row) for row in rows}
    skip = covered_filings(s, starts, at) if starts else frozenset()
    trades = []
    floor = max(min(starts.values()), at - timedelta(days=NEWS_DAYS)) if starts else at
    while floor < at:
        if checkpoint:
            checkpoint()
        end = min(floor + timedelta(days=1), at)
        trades.extend(new_trade_rows(s, {key: max(start, floor) for key, start in starts.items()},
                                     end, skip))
        floor = end
    return {"names": _names(s, wanted), "quiet": sorted(_quiet(s, wanted, at)),
            "sectors": sectors_of(s, wanted),
            "trades": trades}


def _fact_trades(data):
    """Restore only the types of the unpriced fact columns, not a financial calculation."""
    from datetime import date, datetime
    from decimal import Decimal

    rows = []
    for saved in data:
        row = dict(saved)
        for key in ("trade_shares", "reported_price", "price_range_low", "price_range_high"):
            row[key] = Decimal(str(row[key])) if row[key] is not None else None
        for key in ("accepted_at", "first_accepted_at"):
            row[key] = datetime.fromisoformat(row[key])
        row["transaction_date"] = date.fromisoformat(row["transaction_date"])
        rows.append(row)
    return rows


def board(s, at, facts=None):
    """Every watched code in list order, with its local name, today's price
    and change, its pre-market or after-hours price (``shown_extended``), its overnight trading
    (``overnight_views``), its last closes for a small line, its sector,
    whether its daily prices have stopped and its marks (``iirp.watchlist_marks``); local
    reads only."""
    from iirp.analysis.sectors import stocks_today
    from iirp.market.classification import sectors_of
    from iirp.market.stock_quotes import market_phase, overnight_views, shown_extended
    from iirp.watchlist_marks import marks, saved_quotes

    list_ = scope(s)
    rows = list(s.execute(list_.rows().order_by(*list_.order)))
    wanted = [row.ticker for row in rows]
    known = dict(facts["names"]) if facts is not None else {}
    missing = [key for key in wanted if key not in known]
    known.update(_names(s, missing))
    today = stocks_today(s, wanted, at, TREND_SESSIONS) if wanted else []
    quotes = {item["symbol"]: _quote(item) for item in today}
    trends = {item["symbol"]: item["trend"] for item in today}
    stopped = set(facts["quiet"]) if facts is not None else set()
    stopped.update(_quiet(s, missing, at) if missing else set())
    sectors = dict(facts["sectors"]) if facts is not None else {}
    sectors.update(sectors_of(s, missing))
    threshold = move_threshold(s)
    starts = {row.ticker: _start(row) for row in rows}
    saved = saved_quotes(s, wanted) if wanted else {}
    overnight = overnight_views(s, wanted, at, saved) if wanted else {}
    insider_rows = None
    if facts is not None:
        from iirp.insider.activity import new_trade_rows
        from iirp.watchlist_marks import covered_filings

        added = {key: starts[key] for key in missing}
        extra = new_trade_rows(s, added, at, covered_filings(s, added, at)) if added else []
        insider_rows = list({row["id"]: row for row in [*_fact_trades(facts["trades"]),
                                                       *extra]}.values())
    marked = marks(s, starts, quotes, threshold, at, saved, insider_rows) if wanted else {}
    items = [{"ticker": row.ticker, "name": known[row.ticker][0], "issuer_id": known[row.ticker][1],
              "added_at": row.added_at, "seen_at": row.seen_at, "quiet": row.ticker in stopped,
              "quote": quotes[row.ticker], "trend": trends[row.ticker],
              "extended": shown_extended(saved.get(row.ticker) or {}, at),
              "overnight": overnight[row.ticker],
              "sector": _board_sector(sectors[row.ticker]),
              "marks": marked.get(row.ticker, [])} for row in rows]
    return {"as_of": at, "period": market_phase(at), "limit": list_.limit, "items": items,
            "move_threshold": threshold,
            "updated_at": max((item["quote"]["fetched_at"] for item in items
                               if item["quote"]["fetched_at"]), default=None)}


def _insert(s, wanted, at):
    """Insert the codes not yet watched at the end of the list, in the given order, while
    room remains; returns (added, already watched, left out for the limit)."""
    list_ = scope(s, save=bool(wanted))
    item = list_.model
    _lock(s, list_)
    present = set(s.scalars(list_.rows(item.ticker).where(item.ticker.in_(wanted)))) if wanted else set()
    room = list_.limit - (s.scalar(list_.rows(func.count()).select_from(item)) or 0)
    added, existing, over = [], [], []
    for key in wanted:
        if key in present:
            existing.append(key)
        elif len(added) < room:
            added.append(key)
        else:
            over.append(key)
    if added:
        end = s.scalar(list_.rows(func.coalesce(func.max(item.position) + 1, 0)))
        # One microsecond apart, so a pasted list also keeps its order by when added.
        rows = [{**list_.values, "ticker": key, "added_at": at + timedelta(microseconds=index),
                 "position": end + index} for index, key in enumerate(added)]
        s.execute(insert(item).values(rows).on_conflict_do_nothing(
            index_elements=list(item.__table__.primary_key.columns)))
    return added, existing, over


def add(s, ticker):
    key = parse_ticker(ticker)
    if key is None:
        raise UserError("watchlist.ticker_invalid", ticker=ticker.strip()[:24])
    added, existing, over = _insert(s, [key], now())
    if over:
        raise UserError("watchlist.full", limit=scope(s).limit)
    return key


def remove(s, ticker):
    list_ = scope(s)
    _lock(s, list_)
    key = ticker_key(ticker).removeprefix("$")
    s.execute(delete(list_.model).where(*list_.where, list_.model.ticker == key))
    if list_ is OWNER:
        # Its company page computes again (iirp.overview_snapshots).
        s.execute(delete(OverviewSnapshot).where(OverviewSnapshot.ticker == key))


def import_text(s, value):
    """Add every code of a pasted text; report which were added, already watched,
    not codes at all, or left out because the list is full."""
    if len(value) > IMPORT_TEXT_LIMIT:
        raise UserError("watchlist.import_too_long", limit=IMPORT_TEXT_LIMIT)
    wanted, invalid = [], []
    for token in filter(None, SEPARATORS.split(value)):
        key = parse_ticker(token)
        if key is None:
            if token[:24] not in invalid:
                invalid.append(token[:24])
        elif key not in wanted:
            wanted.append(key)
    added, existing, over = _insert(s, wanted, now())
    return {"added": added, "existing": existing, "invalid": invalid, "over_limit": over}


def _named(codes):
    # At most a few codes in a message, the first ones as given.
    return ", ".join(codes[:5]) + (" …" if len(codes) > 5 else "")


def reorder(s, order):
    """Put the list in the given order, which names every watched code once; an order
    that repeats, leaves out or adds a code changes nothing. Of two orders sent at once,
    the later one is kept whole."""
    wanted = [ticker_key(code).removeprefix("$") for code in order]
    repeated = [key for key, count in Counter(wanted).items() if count > 1]
    if repeated:
        raise UserError("watchlist.order_repeated", codes=_named(repeated))
    list_ = scope(s)
    _lock(s, list_)
    watched = list(s.scalars(list_.rows(list_.model.ticker).order_by(*list_.order)))
    present = set(watched)
    unknown = [key for key in wanted if key not in present]
    if unknown:
        raise UserError("watchlist.order_unknown", codes=_named(unknown))
    named = set(wanted)
    missing = [key for key in watched if key not in named]
    if missing:
        raise UserError("watchlist.order_missing", codes=_named(missing))
    if wanted:
        s.execute(update(list_.model), [{**list_.values, "ticker": key, "position": index}
                                        for index, key in enumerate(wanted)])


def _seen(s, at, *conditions):
    # Only forward: an older time never replaces a newer one.
    list_ = scope(s)
    item = list_.model
    earlier = item.seen_at.is_(None) | (item.seen_at < at)
    return s.execute(update(item).where(*list_.where, *conditions, earlier).values(seen_at=at))


def seen(s, ticker, at):
    """Remember that the code's news up to ``at`` (never later than now) has been seen: its
    company page read its data then. An older time never replaces a newer one. A code that
    is not watched (yet: a star pressed on its page is saved alongside) has nothing to keep."""
    key = ticker_key(ticker).removeprefix("$")
    _seen(s, min(at, now()), scope(s).model.ticker == key)


def acknowledge(s, at):
    """Remember that news up to ``at`` (never later than now) has been seen for every watched
    code; an older time never replaces a newer one."""
    at = min(at, now())
    list_ = scope(s)
    if list_.lock is None:
        # A guest who saved nothing has nothing to acknowledge.
        return
    # Every row is written, so wait for a reorder (which writes them in its own order) to
    # finish instead of meeting it half way in a deadlock.
    _lock(s, list_)
    _seen(s, at)
    _save(s, lambda saved: not saved.get("acknowledged_at")
          or datetime.fromisoformat(saved["acknowledged_at"]) < at, acknowledged_at=at.isoformat())


def _start(row):
    return max(row.added_at, row.seen_at) if row.seen_at else row.added_at


def since(s):
    """Each watched code's start of news: the later of when it was added and when it was
    last seen."""
    return {row.ticker: _start(row) for row in s.execute(scope(s).rows())}
