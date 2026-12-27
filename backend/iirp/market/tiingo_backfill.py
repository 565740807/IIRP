"""Supplement unavailable former-member series in the long-price idle round.

A former member's spans are its intervals in the product's index lists; a feature's kept series
with spans of its own (``long_prices.LISTED``) is checked against those (``LISTED_SPANS``). A
series whose retained start moved earlier than the start its last fill asked for (``from`` of
the receipt) is asked again for the earlier sessions.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from statistics import median

from sqlalchemy import delete, func, or_, select

from iirp.analysis.calendar import sessions
from iirp.config import refresh
from iirp.market import long_prices as prices
from iirp.market import tiingo
from iirp.messages import msg
from iirp.models import IndexMembership, LongPriceBar, LongPriceSeries, Security, SourcePoll, now

STATE = "tiingo"
# Outcomes rechecked only after ``unavailable_retry_days``: Tiingo has no usable history.
LASTING = ("no_listing", "incomplete_history", "identity_conflict", "ticker_reused",
           "basis_mismatch", "ambiguous_listing", "listing_active", "mapping_changed",
           "mixed_sources")

# How many of the sessions an incomplete history lacks are named in its receipt.
MISSING_KEPT = 5


def lost(row):
    """Whether a series Yahoo stopped answering (``long_prices.silent``) holds fewer than
    ``truncated_share`` of the sessions up to its last bar. Yahoo can answer a delisted code
    with its last bar alone; a series holding that one is not marked ``UNAVAILABLE``."""
    kept = row.details.get("records", 0)
    return bool(kept) and prices.silent(row, prices.final_session()) and (
        kept < prices.config()["truncated_share"]
        * len(sessions(row.retain_from, prices.last_saved(row))))


def eligible(row):
    return (row is not None and row.active
            and (row.details.get(prices.FORMER) or row.details.get(prices.LISTED))
            and not row.details.get(prices.SOURCE)
            and bool(row.details.get(prices.UNAVAILABLE) or lost(row)))


def unanswered():
    """The series ``eligible`` can accept: marked unavailable, or answered without bars."""
    return or_(LongPriceSeries.details.has_key(prices.UNAVAILABLE),
               LongPriceSeries.details.has_key(prices.EMPTY_ANSWERS))


def spanned():
    return or_(LongPriceSeries.details.has_key(prices.FORMER),
               LongPriceSeries.details.has_key(prices.LISTED))


def unchecked(checked):
    """Whether no Tiingo check has finished for a series yet: no receipt, or only the start
    an idle turn recorded (``from``) while the first check was waiting."""
    return "outcome" not in checked


def earlier(row, checked):
    """Whether the retained start moved before the start the last fill asked for."""
    asked = checked.get("from")
    return bool(asked) and row.retain_from < date.fromisoformat(asked)


def outdated(row, checked):
    """Whether a check that found no usable history went by other rules or another hand-kept
    entry than the ones now."""
    return checked.get("outcome") in LASTING and checked.get("rules") != tiingo.rules(row.symbol)


def due(s, stamp, end):
    if not tiingo.enabled():
        return []
    budget = s.get(SourcePoll, tiingo.PROVIDER)
    if budget and budget.next_poll_at > stamp:
        return []
    rows = s.scalars(select(LongPriceSeries).where(
        LongPriceSeries.active.is_(True), LongPriceSeries.retain_from <= end,
        spanned(), unanswered())
        .order_by(LongPriceSeries.symbol))
    former, features = [], []
    for row in rows:
        if not eligible(row):
            continue
        checked = row.details.get(STATE, {})
        retry = checked.get("retry_at")
        if (unchecked(checked) or outdated(row, checked)
                or (retry and datetime.fromisoformat(retry) <= stamp)
                or (not retry and earlier(row, checked))):
            group = former if row.details.get(prices.FORMER) else features
            group.append(row.symbol)
    # Batches sort their targets by code. Give regular members a separate round first.
    return former or features


def _current(s, row, target):
    from iirp.jobs import idle
    if not tiingo.enabled() or not eligible(row) or row.generation != target["generation"]:
        return False
    if not idle.in_window(now()):
        return False
    try:
        idle.fence(s, target["idle_token"])
    except idle.LeaseLost:
        return False
    return True


def _intervals(s, row, start):
    """``[(first day, last day or None)]``: the product's index intervals of a former member,
    else the spans a feature gives its kept series; [] when they name two companies."""
    if not row.details.get(prices.FORMER):
        return prices.listed_spans(s).get(row.symbol.upper(), [])
    intervals = s.execute(select(IndexMembership.joined_on, IndexMembership.removed_on,
                                 IndexMembership.cik)
                          .where(IndexMembership.ticker == row.symbol)).all()
    issuers = {cik for _, removed, cik in intervals if cik and (not removed or removed > start)}
    if len(issuers) > 1:
        return []
    return [(joined, removed and removed - timedelta(days=1)) for joined, removed, _ in intervals]


def _membership(s, row, start, end):
    intervals = _intervals(s, row, start)
    if not intervals or any(last is None for _, last in intervals):
        return []
    spans = set()
    for joined, last_day in intervals:
        first, last = max(start, joined), min(end, last_day)
        if first <= last:
            days = sessions(first, last)
            if days:
                spans.add((days[0], days[-1]))
    return sorted(spans)


def covered(s, row, spans, since=None):
    """Whether the saved bars already hold every session from the earliest first day of the
    membership spans (or ``since``, when earlier) to their latest last day, but for gaps
    accepted as missing: Tiingo would add nothing, so no request is sent."""
    if not spans or not prices.populated(row):
        return False
    # The earliest first day and the latest last day: spans of two indexes can nest.
    first, last = min(start for start, _ in spans), max(end for _, end in spans)
    first = min(first, since or first)
    security = s.get(Security, row.security_id)
    expected = set(sessions(first, last, security.calendar or "XNYS")) - {
        date.fromisoformat(day) for day in row.details.get("accepted_missing_dates", [])}
    saved = set(s.scalars(select(LongPriceBar.session_date).where(
        LongPriceBar.cache_id == row.id, LongPriceBar.session_date.between(first, last))))
    return expected <= saved


def prepare(s, target):
    row = s.get(LongPriceSeries, target["series_id"])
    if not _current(s, row, target):
        return {**target, "tiingo_outcome": "superseded"}
    start = max(row.retain_from, date.fromisoformat(target["start_date"]))
    end = date.fromisoformat(target["end_date"])
    spans = _membership(s, row, start, end)
    # A kept start moved before the one last asked: the sessions before the membership count
    # too (a feature studies them), not only those of the product's own lists.
    if covered(s, row, spans, start if earlier(row, row.details.get(STATE, {})) else None):
        return {**target, "tiingo_outcome": "covered"}
    return {**target, "start_date": str(start),
            "tiingo_feature": not row.details.get(prices.FORMER),
            "tiingo_spans": [[str(first), str(last)] for first, last in spans]}


def fetch(target):
    if outcome := target.get("tiingo_outcome"):
        return {"provider": tiingo.PROVIDER, "outcome": outcome}
    spans = [(date.fromisoformat(first), date.fromisoformat(last))
             for first, last in target.get("tiingo_spans", [])]
    if not spans:
        return {"provider": tiingo.PROVIDER, "outcome": "no_listing"}
    return tiingo.fetch(target["symbol"], date.fromisoformat(target["start_date"]),
                        date.fromisoformat(target["end_date"]), spans,
                        feature=target.get("tiingo_feature", False))


def _defer(row, outcome, retry_at=None, asked=None, missing=()):
    """Record an outcome without writing a bar: tried again later, except ``covered`` (the
    saved bars already hold the membership; as after ``saved``, a refill asks again). A
    ``covered`` series that records the start asked (``from``) records ``asked`` as checked,
    so the same start is not asked again. A lasting outcome keeps the rules it went by
    (``outdated``), and an incomplete history the first sessions it lacks and their count."""
    delay = (timedelta(days=prices.config()["unavailable_retry_days"]) if outcome in LASTING
             else timedelta(seconds=prices.config()["retry_seconds"]))
    receipt = {**row.details.get(STATE, {}), "outcome": outcome}
    for key in ("retry_at", "rules", "missing", "missing_count"):
        receipt.pop(key, None)
    if outcome in LASTING:
        receipt["rules"] = tiingo.rules(row.symbol)
    if missing:
        receipt.update(missing=[str(day) for day in sorted(missing)[:MISSING_KEPT]],
                       missing_count=len(missing))
    if outcome != "covered":
        receipt["retry_at"] = retry_at or (now() + delay).isoformat()
    elif asked and (row.details.get(prices.LISTED) or "from" in receipt):
        receipt["from"] = str(asked)
    row.details = {**row.details, STATE: receipt}
    return {"cached": True, "records": 0, "outcome": outcome}


def _unjoined(s, row, records):
    """Why the saved bars cannot give way to the provider's, or None.

    Tiingo's answer replaces the whole series, so it must hold every saved session, and on
    them agree with the saved closes (a median relative difference within
    ``basis_tolerance``): the same company on the same split basis. Otherwise the saved bars
    stay as they are, and nothing is joined to them without that evidence.
    """
    saved = s.execute(select(LongPriceBar.session_date, LongPriceBar.close)
                      .where(LongPriceBar.cache_id == row.id)).all()
    if not saved:
        return None
    if not all(day in records for day, _ in saved):
        return "mixed_sources"
    gaps = [abs(records[day]["close"] - close) / close if close else Decimal(1)
            for day, close in saved]
    limit = Decimal(str(refresh()["tiingo"]["basis_tolerance"]))
    return "basis_mismatch" if median(gaps) > limit else None


def _publish(s, row, records, listing, calendar, asked):
    """Replace the series' bars with the provider's, each naming its source (``provider``,
    which keeps the series from guests: ``prices.licensed``)."""
    s.execute(delete(LongPriceBar).where(LongPriceBar.cache_id == row.id))
    prices.write_bars(s, [{**values, "provider": tiingo.PROVIDER} for values in records.values()],
                      update=False)
    first, last = min(records), max(records)
    row.start_date, row.end_date = first, last
    row.complete_through = last
    row.fetched_at = now()
    row.needs_full = True  # A later Yahoo recovery still verifies the entire series.
    gaps = sorted(str(day) for day in sessions(first, last, calendar) if day not in records)
    row.details = {**row.details, **prices.tally(s, row), "missing_dates": gaps,
                   "accepted_missing_dates": gaps,
                   "reason": msg("long_prices.gaps", count=len(gaps)) if gaps else "",
                   "invalid_dates": {}, "provider": tiingo.PROVIDER,
                   STATE: {"listing": listing, "records_added": len(records),
                           "outcome": "saved", **({"from": str(asked)} if row.details.get(
                               prices.LISTED) or "from" in row.details.get(STATE, {}) else {})}}
    return {"cached": True, "records": len(records), "outcome": "saved"}


def persist(s, job, response):
    from iirp.market.yahoo import price_identity_conflicts

    target = job.target
    prices.lock(s)
    row = s.get(LongPriceSeries, target["series_id"], with_for_update=True)
    if response.get("outcome") in ("disabled", "superseded") or not _current(s, row, target):
        return {"cached": True, "records": 0, "superseded": True}
    frontier = max(row.retain_from, date.fromisoformat(target["start_date"]))
    if outcome := response.get("outcome"):
        return _defer(row, outcome, response.get("retry_at"), frontier,
                      response.get("missing", ()))
    security = s.get(Security, row.security_id)
    if price_identity_conflicts(s, security, response, tiingo.PROVIDER):
        return _defer(row, "identity_conflict")
    calendar = security.calendar or "XNYS"
    listing = response["listing"]
    # The code the rules name for this member now: its own, or its hand-kept entry's.
    entry = tiingo.manual(row.symbol)
    if listing.get("ticker") != (entry["ticker"] if entry else row.symbol):
        return _defer(row, "mapping_changed")
    completed = min(prices.final_session(calendar=calendar), date.fromisoformat(target["end_date"]))
    start = max(frontier, date.fromisoformat(listing["start"]))
    end = min(completed, date.fromisoformat(listing["end"]))
    expected = set(sessions(start, end, calendar))
    records, _, _, _ = prices.validated_records(row, security, response, expected, end)
    spans = tiingo.within(date.fromisoformat(listing["start"]), date.fromisoformat(listing["end"]),
                          _membership(s, row, frontier, completed))
    # Every session of the stretch the listing bounds (not the answer's own first and last
    # bar), a bar failing validation included: a missing one may be a split day the earlier
    # prices were not rebased by. Only a checked halt may be missing, at either end as well.
    halted = tiingo.halts(row.symbol)
    lacking = expected - records.keys() - halted
    ends = {day for span in spans or [] for day in span} - halted
    if not spans or not records or lacking or not ends <= records.keys():
        return _defer(row, "incomplete_history", missing=lacking)
    if prices.reused(s, row, row.retain_from, min(records), True):
        return _defer(row, "ticker_reused")
    saved = set(s.scalars(select(LongPriceBar.session_date)
                          .where(LongPriceBar.cache_id == row.id)))
    if saved and not records.keys() - saved:
        # Nothing the saved bars lack (the listing may begin after the start asked): they
        # stay, with their source.
        return _defer(row, "covered", asked=frontier)
    if outcome := _unjoined(s, row, records):
        return _defer(row, outcome)
    return _publish(s, row, records, listing, calendar, frontier)


def status(s, at):
    """The data page's Tiingo row: whether a token is set, this period's use of each limit,
    and the former members' series: those holding Tiingo bars and how many bars they hold
    now (read from the bars, ``LongPriceBar.provider``; Tiingo is the only fallback source),
    those whose saved bars already hold their membership (``covered``), those Tiingo has no
    usable history for, and those still to check. Bars standing in for a late session
    (``long_prices.STAND_INS``) are not history and are not counted."""
    caps = refresh()["tiingo"]
    poll = s.get(SourcePoll, tiingo.PROVIDER)
    state = (poll.catchup or {}) if poll else {}
    day = at.astimezone(tiingo.EST).date()
    recent = [sent for sent in map(datetime.fromisoformat, state.get("recent", []))
              if sent > at - timedelta(hours=1)]
    held = dict(s.execute(select(LongPriceBar.cache_id, func.count())
                          .where(LongPriceBar.provider.is_not(None))
                          .group_by(LongPriceBar.cache_id)).all())
    for key, days in s.execute(select(LongPriceSeries.id, LongPriceSeries.details[prices.STAND_INS])
                               .where(LongPriceSeries.details.has_key(prices.STAND_INS))):
        if key in held:
            held[key] -= len(days)
    held = {key: count for key, count in held.items() if count > 0}
    rows = [row for row in s.scalars(select(LongPriceSeries).where(
        LongPriceSeries.active.is_(True), spanned(), unanswered())) if row.id not in held]
    return {
        "enabled": tiingo.configured(),
        "symbols": len(state.get("symbols", [])) if state.get("month") == str(day.replace(day=1))
        else 0,
        "symbols_limit": caps["symbols_per_month"],
        "requests_today": state.get("daily", 0) if state.get("day") == str(day) else 0,
        "requests_day_limit": caps["requests_per_day"],
        "requests_hour": len(recent), "requests_hour_limit": caps["requests_per_hour"],
        "retry_at": poll.next_poll_at if poll and poll.next_poll_at > at else None,
        "saved": len(held),
        "records": sum(held.values()),
        # Only while the bars are still there: deleted or trimmed away, they no longer are.
        "covered": sum(row.details.get(STATE, {}).get("outcome") == "covered"
                       and prices.populated(row) for row in rows),
        "unavailable": sum(row.details.get(STATE, {}).get("outcome") in LASTING for row in rows),
        "unchecked": sum(bool(eligible(row)) and unchecked(row.details.get(STATE, {}))
                         for row in rows),
    }
