"""The latest session's daily bar from Tiingo while Yahoo has not published it.

After the daily update's short retries, a few codes most evenings still lack the session that just
closed, and Yahoo is asked again only hours later. Everything that waits for the close of each
large or followed stock waits with them. ``due`` picks those codes; ``persist`` saves Tiingo's bar only
when the same answer agrees with Yahoo's saved bars on every session before it. The bar names its
source (``LongPriceBar.provider``) and its session is noted on the series
(``long_prices.STAND_INS``): Yahoo is asked again when it would have been without the bar, and its
bar replaces this one. An answer that cannot be used changes no bar and no retry of Yahoo's.
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from time import monotonic

from sqlalchemy import select

from iirp.analysis.calendar import ET, next_session, previous_session, session_bounds, sessions
from iirp.config import refresh
from iirp.market import long_prices as prices
from iirp.market import tiingo
from iirp.messages import msg
from iirp.models import (
    IndexConstituent,
    LongPriceBar,
    LongPriceSeries,
    Security,
    StockSize,
    WatchlistItem,
    now,
)

# Outcomes not asked about again for the session: the answer cannot be used. Others can change:
# no bar yet, or a failed request.
LASTING = ("differs", "unproven", "action", "large_move", "invalid_bar")
# The scheduler ticks every two seconds: once only codes out of scope lack the session (past
# members), who is in scope is read again after this long. When that was found, by session.
IDLE_SECONDS = 60
_nothing = {}


def config():
    return refresh()["tiingo"]["latest"]


def open_for(last, stamp):
    """Whether ``last``'s late bars are asked for now: from the configured time of its day until
    the next session opens."""
    begins = datetime.combine(last, time.fromisoformat(config()["time"]), ET)
    return begins <= stamp < session_bounds(next_session(last, inclusive=False))[0]


def lacking(row, last):
    """Whether a series holds every session but ``last``, and Yahoo was asked for it since the
    daily time. One still to be verified whole (``needs_full``) waits for Yahoo."""
    return (row is not None and row.active and not row.needs_full
            and row.complete_through == previous_session(last)
            and row.attempted_at is not None and row.attempted_at >= prices.daily_slot(last)
            and bool(tiingo.TICKER.fullmatch(row.symbol)))


def _waits(row, last, stamp):
    """Whether the session was asked for already and is not to be asked for again now."""
    asked = row.details.get(prices.STAND_IN_ASKED, {})
    if asked.get("session") != str(last):
        return False
    return (asked["outcome"] in LASTING or asked["attempts"] >= config()["attempts"]
            or datetime.fromisoformat(asked["retry_at"]) > stamp)


def first_group(s):
    """The codes asked for first: SPY and QQQ, what the owner watches or follows, what features
    keep a series of, and the largest index members by market value."""
    from iirp.extensions import provided

    codes = {"SPY", "QQQ"} | prices.retained(s) | set(s.scalars(select(WatchlistItem.ticker)))
    codes |= {code for read in provided("FOLLOWED_TICKERS") for code in read(s)}
    codes = {code.upper().replace(".", "-") for code in codes}
    members = {code.replace(".", "-") for code in s.scalars(select(IndexConstituent.ticker))}
    largest = s.scalars(select(StockSize.symbol).where(
        StockSize.symbol.in_(members), StockSize.market_cap.is_not(None))
        .order_by(StockSize.market_cap.desc()).limit(config()["largest"]))
    return codes | set(largest)


def due(s, stamp, last, *, asking=()):
    """``{code: how many codes such requests may use this month}``, the most needed first and no
    more than can be sent now. Codes Yahoo is being asked for (``asking``) are left out."""
    if not (tiingo.enabled() and config()["enabled"] and open_for(last, stamp)):
        return {}
    rows = [row for row in s.scalars(select(LongPriceSeries).where(
        LongPriceSeries.active.is_(True), LongPriceSeries.needs_full.is_(False),
        LongPriceSeries.complete_through == previous_session(last)))
        if lacking(row, last) and not _waits(row, last, stamp) and row.symbol not in asking]
    if not rows or monotonic() - _nothing.get(last, float("-inf")) < IDLE_SECONDS:
        return {}
    room = tiingo.latest_room(s, stamp, last)
    if not room:
        return {}
    first = first_group(s)
    wanted = first | prices.shown(s)
    usable = set(s.scalars(select(Security.id).where(
        Security.id.in_([row.security_id for row in rows]), Security.instrument.in_(("EQUITY", "ETF")),
        Security.currency == "USD")))
    codes = sorted((row.symbol not in first, row.symbol) for row in rows
                   if row.symbol in wanted and row.security_id in usable)
    if not codes:
        _nothing.clear()
        _nothing[last] = monotonic()
    return {code: config()["others_per_month" if other else "symbols_per_month"]
            for other, code in codes[:room]}


def target(row, last, places):
    """The job target's fields: the session and the ones before it that prove the basis."""
    days = sessions(last - timedelta(days=40), last)
    return {"provider": tiingo.PROVIDER, "latest": True, "full": False, "places": places,
            "start_date": str(days[-1 - prices.config()["recent_sessions"]]), "end_date": str(last)}


def prepare(s, asked):
    row = s.get(LongPriceSeries, asked["series_id"])
    if not (config()["enabled"] and lacking(row, date.fromisoformat(asked["end_date"]))
            and row.generation == asked["generation"]):
        return {**asked, "tiingo_outcome": "superseded"}
    return asked


def fetch(asked):
    if outcome := asked.get("tiingo_outcome"):
        return {"provider": tiingo.PROVIDER, "outcome": outcome}
    return tiingo.recent(asked["symbol"], date.fromisoformat(asked["start_date"]),
                         date.fromisoformat(asked["end_date"]), asked["places"])


def _apart(ours, theirs):
    return abs(theirs / ours - 1) if ours else Decimal(0 if theirs == ours else 1)


def _proof(s, row, records, last):
    """Why the answer's bar of ``last`` cannot stand in for Yahoo's, or None, and the largest
    differences found on the sessions before it.

    Every one of Yahoo's saved bars since the answer's first day must be in it and agree, at
    least ``check_sessions`` of them; Tiingo's own earlier stand-ins prove nothing. The prices of
    both are raw there: with a split in between they would differ, and one is refused anyway.
    """
    limits, days = config(), {date.fromisoformat(record["date"]): record for record in records}
    saved = s.scalars(select(LongPriceBar).where(
        LongPriceBar.cache_id == row.id, LongPriceBar.session_date >= min(days),
        LongPriceBar.session_date < last).order_by(LongPriceBar.session_date)).all()
    own = [bar for bar in saved if bar.provider is None]
    apart = {}
    for name in ("close", "volume"):
        gaps = [_apart(getattr(bar, name) or 0, Decimal(days[bar.session_date][name]))
                for bar in own if bar.session_date in days]
        apart[name] = max(gaps, default=Decimal(0))
    told = {name: f"{float(gap):.6f}" for name, gap in apart.items()}
    today = days[last]
    if any(Decimal(record["splits"]) for record in records) or Decimal(today["dividends"]):
        return "action", told
    if len(own) < limits["check_sessions"] or own[-1].session_date != previous_session(last):
        return "unproven", told
    if (any(bar.session_date not in days for bar in own)
            or apart["close"] > Decimal(str(limits["close_tolerance"]))
            or apart["volume"] > Decimal(str(limits["volume_tolerance"]))):
        return "differs", told
    if _apart(own[-1].close, Decimal(today["close"])) > Decimal(str(limits["max_move"])):
        return "large_move", told
    return None, told


def persist(s, job, response):
    """Save the session's bar, or note why not."""
    prices.lock(s)
    row = s.get(LongPriceSeries, job.target["series_id"], with_for_update=True)
    last = date.fromisoformat(job.target["end_date"])
    if (response.get("outcome") in ("disabled", "superseded") or not lacking(row, last)
            or row.generation != job.target["generation"] or prices.final_session() != last):
        # Yahoo's bar came meanwhile, or the session is no longer the latest.
        return {"cached": True, "records": 0, "superseded": True}
    records, told, bar = response.get("records", []), {}, None
    outcome = response.get("outcome")
    if not outcome and not any(record["date"] == str(last) for record in records):
        outcome = "no_bar"
    if not outcome:
        outcome, told = _proof(s, row, records, last)
    if not outcome:
        valid = prices.validated_records(row, s.get(Security, row.security_id), response, {last}, last)[0]
        bar = valid.get(last)
        outcome = None if bar and bar["volume"] else "invalid_bar"
    if outcome:
        return {"cached": True, "records": 0, "outcome": outcome,
                **({"differences": told} if told else {}),
                **_note(row, last, outcome, response.get("retry_at"))}
    prices.write_bars(s, [{**bar, "provider": tiingo.PROVIDER}], update=False)
    gaps = [day for day in row.details.get("missing_dates", []) if day != str(last)]
    row.end_date = row.complete_through = last
    # As after a download, so what is computed from the bars follows; ``attempted_at`` stays
    # Yahoo's, whose next try is counted from it (``long_prices.waits_retry``).
    row.fetched_at = now()
    rest = {key: value for key, value in row.details.items() if key != "latest_session_retry"}
    row.details = {**rest, **prices.tally(s, row), "missing_dates": gaps,
                   "reason": msg("long_prices.gaps", count=len(gaps)) if gaps else "",
                   prices.STAND_INS: sorted({*row.details.get(prices.STAND_INS, []), str(last)})}
    _note(row, last, "saved", None)
    return {"cached": True, "records": 1, "outcome": "saved", "differences": told}


def _note(row, last, outcome, retry_at):
    """Record an outcome. A request put off by the limits was not sent and is not counted."""
    asked = row.details.get(prices.STAND_IN_ASKED, {})
    count = asked.get("attempts", 0) if asked.get("session") == str(last) else 0
    retry = retry_at or (now() + timedelta(seconds=config()["retry_seconds"])).isoformat()
    row.details = {**row.details, prices.STAND_IN_ASKED: {"session": str(last), "outcome": outcome, "retry_at": retry,
                                          "attempts": count + (outcome != "deferred")}}
    return {} if outcome in LASTING else {"retry_at": retry}
