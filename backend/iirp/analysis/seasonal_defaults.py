"""The research the monthly and interval pages open with: SPY and QQQ under the default
conditions (``AnalysisInput``'s; the interval is the month from the session after the cutoff),
made ahead after the daily update so a page shows it at once.

Each is an automatic analysis (guests read automatic batches) whose request id names its kind,
its conditions (``condition_key``), its cutoff and a round:
``seasonal:<kind>:<conditions>:<cutoff>:<round>``; changed default conditions or calculation
start new rounds at the next check. Every ``CHECK_SECONDS`` the scheduler opens a new round of a
kind that has none for the cutoff a new research would freeze now, whose newest round a new
research would supersede (``freshness.superseded``) or whose results have expired (24 hours, as
every result's). Otherwise the newest is reused: the same conditions with the same cutoff are
never made twice. A round that ends without a result is tried again after ``RETRY``. A session's
round waits until that session's bars are saved (``saved``: by the daily update at 17:30
Eastern, or by an update asked for after the close), as a research made before would fetch them
itself; the page shows the round before meanwhile (``latest``). A round is planned and computed
as any analysis, with the same jobs, leases and limits; nothing is made while the market
strategy is off.
"""

import calendar as gregorian
import time
from datetime import timedelta

from sqlalchemy import select

from iirp.db import session
from iirp.messages import UserError
from iirp.models import (
    ACTIVE,
    AnalysisRequest,
    AnalysisResult,
    Batch,
    CollectionStrategy,
    RequestReceipt,
    RequestScope,
    now,
)

TICKERS = ("SPY", "QQQ")
KINDS = ("monthly", "interval")
# Rounds under one cutoff: one a day while no session closes (a long weekend makes about five).
ROUNDS = 16
# Sessions looked back for the newest round: its cutoff can trail the latest final session.
SESSIONS = 6
CHECK_SECONDS = 60
RETRY = timedelta(hours=1)
_looked = 0.0


def month_ahead(cutoff):
    """The default interval: from the first session after ``cutoff`` (today, until its own bars are
    final) to the same day of the next month, or that month's last day; as month-days."""
    from iirp.analysis.calendar import next_session
    start = next_session(cutoff, inclusive=False)
    year, month = (start.year, start.month + 1) if start.month < 12 else (start.year + 1, 1)
    end = start.replace(year=year, month=month,
                        day=min(start.day, gregorian.monthrange(year, month)[1]))
    return {"start_mmdd": f"{start:%m-%d}", "end_mmdd": f"{end:%m-%d}"}


def conditions(kind, cutoff, request_id=""):
    """The default research of ``kind`` through ``cutoff`` as ``POST /analyses`` takes it."""
    from iirp.api.schemas import AnalysisInput
    return AnalysisInput(request_id=request_id or kind, kind=kind, tickers=list(TICKERS),
                         **(month_ahead(cutoff) if kind == "interval" else {}),
                         ).model_dump(mode="json")


def condition_key(kind, cutoff):
    """The default conditions of ``kind`` and the calculation version, in short: rounds made
    under other conditions or by another calculation are never shown or reused."""
    from iirp.analysis.requests import submitted_input
    from iirp.analysis.research import CALCULATION_VERSION
    from iirp.market.yahoo import digest
    return digest([submitted_input(conditions(kind, cutoff)), CALCULATION_VERSION])[:12]


def request_id(kind, cutoff, number):
    return f"seasonal:{kind}:{condition_key(kind, cutoff)}:{cutoff.isoformat()}:{number}"


def rounds(s, kind, cutoff):
    """The requests made for ``cutoff``, newest first."""
    batch_ids = []
    for number in range(ROUNDS):
        receipt = s.get(RequestReceipt, request_id(kind, cutoff, number))
        if receipt is None:
            break
        batch_ids.append(receipt.batch_id)
    if not batch_ids:
        return []
    found = {request.batch_id: request for request in s.scalars(
        select(AnalysisRequest).where(AnalysisRequest.batch_id.in_(batch_ids)))}
    return [found[batch_id] for batch_id in reversed(batch_ids) if batch_id in found]


def state(s, request, stamp):
    """``running``, ``live`` (an unexpired result), ``expired`` (its results lapsed) or
    ``empty`` (it ended without a result)."""
    if s.get(Batch, request.batch_id).status in ACTIVE:
        return "running"
    expiry = s.scalars(select(AnalysisResult.expires_at)
                       .where(AnalysisResult.analysis_id == request.id)).all()
    if any(at is None or at > stamp for at in expiry):
        return "live"
    # The worker deletes lapsed results and marks their scopes.
    deleted = s.scalar(select(RequestScope.id).where(
        RequestScope.batch_id == request.batch_id,
        RequestScope.checkpoint["results_expired_at"].astext.is_not(None)).limit(1))
    return "expired" if expiry or deleted is not None else "empty"


def due(s, request, stamp):
    """Whether a kind whose newest round for the current cutoff is ``request`` needs another."""
    from iirp.analysis.freshness import superseded
    found = state(s, request, stamp)
    if found == "live":
        return superseded(s, request.params, stamp)
    if found == "empty":
        return s.get(Batch, request.batch_id).updated_at + RETRY <= stamp
    return found == "expired"


def saved(s, symbols, cutoff, stamp):
    """Whether each code kept long-term holds the cutoff session (saved by the daily update or
    an update asked for after the close), or the daily update has stopped retrying it: a round
    made before would fetch that session itself. The same bars make the round before superseded
    (``freshness.superseded``)."""
    from iirp.analysis.freshness import saved_through
    from iirp.market.long_prices import retry_until
    if stamp >= retry_until(cutoff):
        return True
    return all(day is None or day >= str(cutoff) for day in saved_through(s, symbols))


def keep(s, kind, stamp):
    """Open the next round of ``kind`` when it is due (see the module)."""
    from iirp.analysis.requests import cutoff_symbols, open_request
    from iirp.market.cache import analysis_cutoff
    from iirp.market.long_prices import final_session
    # The codes compared are the same whatever the cutoff.
    latest_session = final_session(as_of=stamp)
    symbols = [symbol for symbol in cutoff_symbols(s, conditions(kind, latest_session)) if symbol]
    cutoff = analysis_cutoff(s, symbols, latest_session)
    made = rounds(s, kind, cutoff)
    if len(made) >= ROUNDS or (made and not due(s, made[0], stamp)):
        return None
    if not saved(s, symbols, cutoff, stamp):
        return None
    params = conditions(kind, cutoff, request_id(kind, cutoff, len(made)))
    return open_request(s, params, stamp, trigger="automatic")


def schedule(s):
    """Every ``CHECK_SECONDS``: keep each kind's default research current."""
    global _looked
    if time.monotonic() - _looked < CHECK_SECONDS:
        return
    _looked = time.monotonic()
    market = s.get(CollectionStrategy, "market")
    if market is None or not market.enabled:
        return
    stamp = now()
    for kind in KINDS:
        keep(s, kind, stamp)


def latest(kind):
    """The newest default research of ``kind`` with a result; while none has one, the newest
    still computing; else None. A new round that computes or is held (paused, waiting to retry)
    never hides the result of the round before; the page reads this again until it is current."""
    from iirp.analysis.calendar import previous_session
    from iirp.analysis.requests import analysis_view
    from iirp.market.long_prices import final_session
    if kind not in KINDS:
        raise UserError("analysis.kind_invalid")
    stamp = now()
    day = final_session(as_of=stamp)
    running = None
    with session() as s:
        for _ in range(SESSIONS):
            for request in rounds(s, kind, day):
                found = state(s, request, stamp)
                if found == "live":
                    return {"analysis": analysis_view(s, request)}
                if found == "running" and running is None:
                    running = request
            day = previous_session(day)
        return {"analysis": analysis_view(s, running) if running else None}
