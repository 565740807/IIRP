"""A calendar month's estimated chance to rise: the stock's own up years shrunk toward its peers.

The seasonality card counts how many of the ten complete past years a month rose in. With ten
years or fewer that count is noisy, so the card adds an empirical-Bayes estimate beside it:
the up years ``k`` of ``n`` with a Beta(α, β) prior of the stock's GICS sector in that calendar
month, ``(k + α) / (n + α + β)``. A stock without a sector (an ETF, say) or in a sector with
fewer than ``MIN_STOCKS`` stocks uses the prior of every stock in that month. The prior's mean
``α / (α + β)`` is shown as the peers' figure; the mean of the peers' own medians is shown as a
reference for the median, which is not shrunk. The card's counts and medians do not change.

Peers are the index members (S&P 500 and Nasdaq-100, current or former) with a long-term
series. Each member's months come from the same monthly study the card uses
(``research.compute_research``, the same ten years), so a member's ``k`` and ``n`` equal its own
card's. α and β are the beta-binomial maximum-likelihood fit on the grid below (mean 0.01–0.99,
α + β from 0.5 to 2000), the approach of David Robinson's ebbr (``ebb_fit_prior``, MIT,
https://github.com/dgrtwo/ebbr); no code is taken from it. The grid's bounds keep α + β finite
when a group shows no spread beyond chance and above zero when it shows a lot.

The worker fits the priors once a month in the idle window (after the 17:30 daily update) and
keeps them in ``page_snapshot`` under the window's first and last year; a read adds one primary
key lookup. Historical statistics, not a recommendation to buy or sell.
"""

import logging
from datetime import date, timedelta
from decimal import Decimal
from math import exp, log
from statistics import fmean

from sqlalchemy import delete, select
from sqlalchemy.orm import defer

from iirp.analysis.calendar import ET
from iirp.analysis.research import DEFAULT_YEARS, compute_research
from iirp.db import session
from iirp.extensions import PollSpec
from iirp.jobs import idle
from iirp.market.cache import price_bars
from iirp.market.classification import sectors_of
from iirp.market.long_prices import REUSED
from iirp.models import (
    IndexConstituent,
    IndexMembership,
    LongPriceSeries,
    PageSnapshot,
    Security,
    SourcePoll,
    now,
)

KIND = "season_prior"
# Stocks with at least one complete year a sector's month needs for a prior of its own.
MIN_STOCKS = 10
# Complete years a stock's median needs to count toward the peers' median.
MEDIAN_YEARS = 3
BATCH = 25
MEANS = [step / 100 for step in range(1, 100)]
SIZES = [exp(log(0.5) + (log(2000) - log(0.5)) * step / 69) for step in range(70)]


def key(years: list[int]) -> str:
    return f"{KIND}:{years[0]}-{years[-1]}"


def window(at) -> list[int]:
    """The complete past years the card counts at ``at``."""
    current = at.astimezone(ET).year
    return list(range(current - DEFAULT_YEARS, current))


def fit(cells) -> tuple[float, float]:
    """Beta-binomial (α, β) of (up, years) pairs by maximum likelihood on the grid.

    The log likelihood up to a constant is Σ over pairs of Σ_{m<k} log(α+m) + Σ_{m<n−k}
    log(β+m) − Σ_{m<n} log(α+β+m); counting the pairs with k > m, n − k > m and n > m
    for each m reduces each grid point to a few logarithms."""
    cells = [(up, n) for up, n in cells if n > 0]
    if not cells:
        return 1.0, 1.0
    top = max(n for _, n in cells)
    ups = [sum(up > m for up, _ in cells) for m in range(top)]
    downs = [sum(n - up > m for up, n in cells) for m in range(top)]
    totals = [sum(n > m for _, n in cells) for m in range(top)]
    best, found = None, (1.0, 1.0)
    for size in SIZES:
        base = sum(count * log(size + m) for m, count in enumerate(totals))
        for mean in MEANS:
            a, b = mean * size, (1 - mean) * size
            value = sum(count * log(a + m) for m, count in enumerate(ups)) \
                + sum(count * log(b + m) for m, count in enumerate(downs)) - base
            if best is None or value > best:
                best, found = value, (a, b)
    return found


def _group(cells) -> dict:
    alpha, beta = fit([(cell["up"], cell["n"]) for cell in cells])
    medians = [Decimal(cell["median"]) for cell in cells
               if cell["n"] >= MEDIAN_YEARS and cell["median"] is not None]
    return {"alpha": round(alpha, 4), "beta": round(beta, 4), "stocks": len(cells),
            "median": f"{fmean(medians):.6f}" if medians else None}


def priors(cells) -> list[dict]:
    """Each month's prior of every stock and of each sector with ``MIN_STOCKS`` stocks, from
    the members' months (``sector``, ``month``, ``up``, ``n``, ``median``)."""
    result = []
    for month in range(1, 13):
        own = [cell for cell in cells if cell["month"] == month and cell["n"] > 0]
        sectors = {}
        for sector in sorted({cell["sector"] for cell in own if cell["sector"]}):
            group = [cell for cell in own if cell["sector"] == sector]
            if len(group) >= MIN_STOCKS:
                sectors[sector] = _group(group)
        result.append({"all": _group(own) if own else None, "sectors": sectors})
    return result


def _members(s) -> list[tuple[LongPriceSeries, Security]]:
    codes = {code.upper().replace(".", "-") for code in s.scalars(select(IndexMembership.ticker))}
    codes |= {code.upper().replace(".", "-") for code in s.scalars(select(IndexConstituent.ticker))}
    found, ordered = [], sorted(codes)
    for start in range(0, len(ordered), BATCH):
        found += s.execute(select(LongPriceSeries, Security).join(
            Security, Security.id == LongPriceSeries.security_id).where(
            LongPriceSeries.symbol.in_(ordered[start:start + BATCH]),
            LongPriceSeries.active.is_(True), LongPriceSeries.fetched_at.is_not(None),
            LongPriceSeries.complete_through.is_not(None),
            ~LongPriceSeries.details.has_key(REUSED))).tuples().all()
    return found


def study_months(bars: list[dict], years: list[int], last: date, calendar: str) -> list[dict]:
    """The twelve months over ``years`` of these bars (saved through ``last``), as the card
    counts them: the monthly study's complete years, up years and median."""
    params = {"kind": "monthly", "historical_years": len(years), "current_year": years[-1] + 1,
              "cutoff_date": last.isoformat(), "calendar": calendar}
    result = compute_research(params, bars, today=last)
    return [{"month": period["month"], "up": period["stats"]["up"], "n": period["stats"]["n"],
             "median": period["stats"]["median"]} for period in result["periods"]]


def months(s, row, security, years) -> list[dict]:
    bars, _ = price_bars(s, security.id, row.id,
                         ranges=[(date(years[0], 1, 1), date(years[-1], 12, 31))])
    last = min(date(years[-1], 12, 31), row.complete_through)
    return study_months(bars, years, last, security.calendar or "XNYS")


def compute(s, at, checkpoint=lambda: None) -> dict:
    years = window(at)
    members = _members(s)
    sectors = sectors_of(s, [row.symbol for row, _ in members])
    cells = []
    for index, (row, security) in enumerate(members):
        if index % BATCH == 0:
            checkpoint()
        sector = sectors.get(row.symbol.upper())
        cells += [{**cell, "sector": sector} for cell in months(s, row, security, years)]
    return {"years": [years[0], years[-1]], "stocks": len(members), "months": priors(cells)}


def estimate(data: dict, summary: dict, sector: str | None) -> dict | None:
    """``summary``'s estimate (a card month: ``month``, ``up``, ``n``) from the saved priors."""
    month = data["months"][summary["month"] - 1]
    peer = "sector" if sector in month["sectors"] else "all"
    prior = month["sectors"][sector] if peer == "sector" else month["all"]
    if prior is None:
        return None
    alpha, beta = prior["alpha"], prior["beta"]
    chance = (summary["up"] + alpha) / (summary["n"] + alpha + beta)
    return {"up_chance": f"{chance:.4f}", "peer": peer,
            "peer_up_chance": f"{alpha / (alpha + beta):.4f}", "peer_median": prior["median"]}


def attach(s, study: dict, sector: str | None) -> None:
    """Add each card month's ``estimate`` in place when the window's priors are saved."""
    years = study.get("historical_years")
    if not years:
        return
    row = s.get(PageSnapshot, key(years))
    if row is None or not row.data:
        return
    for summary in (study.get("this_month"), study.get("next_month"), *study.get("months", [])):
        if summary is not None:
            summary["estimate"] = estimate(row.data, summary, sector)


# --- worker -------------------------------------------------------------------------


def _due_now(s, at) -> bool:
    """No priors for this window yet, or none fitted this month."""
    row = s.get(PageSnapshot, key(window(at)), options=[defer(PageSnapshot.data)])
    return row is None or row.inputs.get("month") != at.astimezone(ET).strftime("%Y-%m")


def due():
    stamp = now()
    if not idle.in_window(stamp):
        return False
    with session() as s:
        poll = s.get(SourcePoll, KIND)
        return (poll is None or poll.next_poll_at <= stamp) and _due_now(s, stamp)


def release():
    with session() as s, s.begin():
        idle.release(s, KIND)


def _save(s, at, data):
    name = key(window(at))
    s.execute(delete(PageSnapshot).where(PageSnapshot.kind == KIND, PageSnapshot.key != name))
    s.merge(PageSnapshot(key=name, kind=KIND, query={"years": data["years"]},
                         inputs={"month": at.astimezone(ET).strftime("%Y-%m")}, data=data,
                         read_at=at, expires_at=at, stale_at=None))


def run(stopping):
    stamp = now()
    with session() as s, s.begin():
        poll = s.get(SourcePoll, KIND)
        if poll is None:
            poll = SourcePoll(source=KIND, next_poll_at=stamp)
            s.add(poll)
        claim = idle.claim(s, KIND, blocked=idle.rules(s, stamp, idle.busy(s, None)), at=stamp)
        poll.next_poll_at = stamp + timedelta(seconds=claim.wait or 60)
    if not claim.token:
        return

    def checkpoint():
        if stopping():
            raise idle.LeaseLost
        with session() as s, s.begin():
            if idle.hold(s, KIND) != claim.token:
                raise idle.LeaseLost

    delay = timedelta(hours=1)
    try:
        with session() as s:
            data = compute(s, stamp, checkpoint)
        with session() as s, s.begin():
            idle.fence(s, claim.token)
            _save(s, stamp, data)
        logging.info("season priors saved years=%s stocks=%s", data["years"], data["stocks"])
        delay = timedelta(minutes=10)
    except idle.LeaseLost:
        return
    finally:
        with session() as s, s.begin():
            s.get(SourcePoll, KIND).next_poll_at = now() + delay
            idle.release(s, KIND)


POLL = PollSpec(KIND, "maintenance", due, run, release)
