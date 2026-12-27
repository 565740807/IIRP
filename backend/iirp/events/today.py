"""An event analysis with today's session as a provisional bar (``iirp.analysis.provisional``).

Only events whose path or daily cells include today change: their rows are computed again
with the stock's (and its references') bars ending with today's provisional bar, and the
values using it are marked provisional, shown but never counted. Other rows stay as
published. Due snapshots are asked for in one coalesced quote request (one home-strip
quote for an index benchmark); nothing is saved.
"""

from datetime import date

from sqlalchemy import select

from iirp.analysis import provisional
from iirp.analysis.calendar import ET
from iirp.analysis.event_windows import analyze_events, reaches, touches
from iirp.models import RequestScope, Security


def _key(row):
    return row["date"], row["name"], row["session"]


def idle(params, stamp) -> dict:
    """The today block of an analysis read without today: ``excluded`` when an event reaches it."""
    block = provisional.idle(stamp, [params["cutoff_date"]])
    day = stamp.astimezone(ET).date()
    if block["status"] == "excluded" and not reaches(
            params["events"], params["n"], date.fromisoformat(params["cutoff_date"]), day,
            earnings=params["event_kind"] == "earnings"):
        block["status"] = "none"
    return block


def with_today(s, request, results, block, stamp) -> dict:
    """Each result's data, the rows reaching today computed with its provisional bar."""
    from iirp.analysis.benchmarks import benchmark_data, benchmark_snapshot
    from iirp.market.cache import price_bars

    params, day = request.params, stamp.astimezone(ET).date()
    data = {key: row.data for key, row in results.items()}
    block["status"] = "none"
    reached = {key: row for key, row in results.items()
               if row.data["cutoff_date"] < str(day) and row.inputs.get("dataset_id")
               and any(touches(item, str(day)) for item in row.data["rows"])}
    if not reached:
        return data
    scopes = {scope.security_id: scope for scope in s.scalars(
        select(RequestScope).where(RequestScope.batch_id == request.batch_id))}
    inputs, needed = {}, set()
    for key, row in reached.items():
        security = s.get(Security, key)
        ranges = [(scopes[key].start_date, scopes[key].end_date)]
        saved = price_bars(s, key, row.inputs["dataset_id"], ranges=ranges)[0]
        references = [benchmark_data(s, benchmark_snapshot(params, security, s), ranges=ranges),
                      benchmark_data(s, row.inputs.get("sector"), ranges=ranges)]
        inputs[key] = security, saved, references
        # A code whose saved bars hold today's (saved on demand after the close) needs no quote.
        series = [(security.symbol, saved), *((ref["symbol"], ref["bars"]) for ref in references
                                              if ref and ref.get("status") == "available")]
        needed |= {symbol for symbol, bars in series if not provisional.holds(bars, day)}
    symbols = sorted(needed)
    jobs = provisional.request(s, symbols, stamp)
    on_way = provisional.fetching(s, jobs)
    snapshots = {symbol: provisional.snapshot(s, symbol, stamp) for symbol in symbols}
    reasons = []
    for key, row in reached.items():
        security, saved, references = inputs[key]
        candle, reason = snapshots.get(security.symbol, (None, None))
        bars = provisional.through(saved, candle, day)
        if bars is None:
            reasons.append(reason or "gap")
            continue
        compared = []
        for ref in references:
            if ref and ref.get("status") == "available":
                # A reference without today's bar leaves today's comparison empty.
                own = snapshots.get(ref["symbol"], (None,))[0]
                ref["bars"] = provisional.through(ref["bars"], own, day) or ref["bars"]
                compared.append(ref["symbol"])
        used = [symbol for symbol in [security.symbol, *compared] if symbol in snapshots]
        events = [event for event in params["events"] if event["ticker"] == row.data["symbol"]]
        fetched = [(symbol, (snapshots[symbol][0] or {}).get("fetched")) for symbol in used]
        computed = provisional.remembered(
            (row.id, *fetched),
            lambda: analyze_events(events, bars, n=params["n"], cutoff=day,
                                   calendar=security.calendar or "XNYS", kind=params["event_kind"],
                                   benchmark=references[0], sector=references[1], provisional=day))
        fresh = {_key(item): item for item in computed["rows"]}
        data[key] = {**row.data, "rows": [fresh.get(_key(item), item) if touches(item, str(day))
                                          else item for item in row.data["rows"]]}
        provisional.include(block, stamp, [snapshots[symbol][0] for symbol in used],
                            provisional.awaited(snapshots, compared, on_way))
    provisional.finish(s, block, jobs, reasons, stamp)
    return data
