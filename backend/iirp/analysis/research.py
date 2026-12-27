"""Monthly and interval research: first session open → last session close.

Each year contributes one candle per period: the open of its first session,
the close of its last session, and the high and low in between. The change is
close / open − 1. Prices are the 24-hour cache's split-only adjusted bars; the
provider applies one split factor to open, high, low and close alike, so open
and close are on the same basis. The gap from the previous close to the first
open is not included, so monthly changes do not compound to a yearly change.

Ratios are decimal strings (not percent points). Statistics use the complete
past years only (the current year is shown separately). A benchmark or sector
change uses the stock's own first and last session dates and starts where the
stock's does: both at their first opens, or both at the close of the session
before the first one when the reference's first open is missing or equals that
close (older index data repeats the previous close as the open, which would set
an index's previous close against the stock's open). The stock's own change stays
open → close; only its excess uses the shared start. This module neither fetches
nor adjusts prices; graphs, tables, the conclusion and the CSV export all read
the result it returns, and the frontend does not recompute it.
"""

import calendar as gregorian
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from iirp.analysis.annual_extrema import AnnualExtrema, annual_extrema
from iirp.analysis.calendar import ET, calendar_version, completed_through, sessions
from iirp.analysis.distributions import (
    DistributionStatistics,
    paired_ratio,
    statistics,
    wilson_interval,
)
from iirp.analysis.prices import endpoint_change
from iirp.analysis.sector_benchmarks import SectorReference, public_sector

CALCULATION_VERSION = "research-v14-shared-start"
DEFAULT_YEARS = 10
MAX_YEARS = 30
# Calendar days read before each period: the close of the session before its first one, where
# a comparison starts when a reference's first open is not a real one (``_start``). No closure in
# the years a research reaches is longer (after September 11, 2001 sessions were 7 days apart).
LOOKBACK_DAYS = 10


class Candle(BaseModel):
    """One year of one period."""

    year: int
    current: bool
    status: Literal["complete", "in_progress", "not_started", "no_data", "incomplete"]
    period_start: str
    period_end: str
    start_date: str | None = None  # first session (actual)
    end_date: str | None = None  # last session, or the last completed one while in progress
    sessions: int = 0
    expected_sessions: int = 0
    missing_dates: list[str] = Field(default_factory=list)
    open: str | None = None
    high: str | None = None
    low: str | None = None
    close: str | None = None
    change: str | None = None
    # High and low relative to the open, for candles drawn from a common zero.
    high_change: str | None = None
    low_change: str | None = None
    # A reference's start (its first open or previous close, ``*_basis``) and last close.
    benchmark_open: str | None = None
    benchmark_close: str | None = None
    benchmark_change: str | None = None
    benchmark_basis: Literal["open", "previous_close"] | None = None
    excess: str | None = None
    sector_open: str | None = None
    sector_close: str | None = None
    sector_change: str | None = None
    sector_basis: Literal["open", "previous_close"] | None = None
    sector_excess: str | None = None


class PeriodStats(DistributionStatistics):
    """Complete past years only; ``target_n`` is how many were asked for."""

    target_n: int
    n: int
    median: str | None = None
    mean: str | None = None
    q25: str | None = None
    q75: str | None = None
    best: str | None = None
    worst: str | None = None
    best_year: int | None = None
    worst_year: int | None = None
    up: int = 0
    flat: int = 0
    # Wilson score 95% interval of the share of up years.
    up_low: str | None = None
    up_high: str | None = None
    # The interval contains one half: no different from a coin flip.
    coin_flip: bool | None = None
    paired_n: int = 0
    beat: int = 0
    median_excess: str | None = None
    mean_excess: str | None = None
    benchmark_median: str | None = None
    benchmark_excess_box: DistributionStatistics = Field(default_factory=lambda: DistributionStatistics(n=0))
    sector_excess_box: DistributionStatistics = Field(default_factory=lambda: DistributionStatistics(n=0))
    sector_paired_n: int = 0
    sector_beat: int = 0
    sector_beat_ratio: str | None = None
    sector_median: str | None = None
    sector_median_excess: str | None = None
    sector_mean_excess: str | None = None


class Period(BaseModel):
    key: str
    month: int | None = None
    start_mmdd: str
    end_mmdd: str
    cross_year: bool = False
    stats: PeriodStats
    years: list[Candle]


class BenchmarkInfo(BaseModel):
    symbol: str
    status: str


class ResearchMetadata(BaseModel):
    # Publication adds source, cache and dependency facts.
    model_config = ConfigDict(extra="allow")
    params: dict[str, Any]
    historical_years: list[int]
    current_year: int
    cutoff_date: str
    calendar: str
    calendar_version: str
    calculation_version: str = CALCULATION_VERSION
    price_basis: str = "split_only"
    benchmark: BenchmarkInfo | None = None
    sector: SectorReference | None = None
    sector_comparison_included: bool = False


class ResearchResult(BaseModel):
    annual_extrema: AnnualExtrema | None = None
    kind: Literal["monthly", "interval"]
    metadata: ResearchMetadata
    periods: list[Period]


# --- shared bar helpers (also used by the Insider before/after windows) --------


def _text(value: Decimal | None) -> str | None:
    return str(value) if value is not None else None


def _ratio(first: Decimal | None, last: Decimal | None) -> str | None:
    return _text(endpoint_change(first, last).value)


def _positive(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        number = Decimal(str(value))
        return number if number.is_finite() and number > 0 else None
    except InvalidOperation:
        return None


def _bars_by_date(bars: list[dict]) -> dict[date, dict[str, Decimal | None]]:
    result = {}
    for bar in bars:
        day = date.fromisoformat(str(bar["date"])[:10])
        if day in result:
            # Selecting a duplicate is version reconciliation, never arithmetic.
            raise ValueError(f"Duplicate daily bar for {day}; select one published version first")
        valid = bar.get("status") == "VALID"
        result[day] = {
            key: _positive(bar.get(key)) if valid else None
            for key in ("open", "high", "low", "close")
        }
    return result


def _price(index: dict, day: date, cutoff: date, field: str = "close") -> Decimal | None:
    if day > cutoff:
        return None
    return index.get(day, {}).get(field)


def _point(day: date, x: int, baseline: Decimal | None, index: dict, cutoff: date) -> dict:
    value = _price(index, day, cutoff)
    status = (
        "not_yet_formed"
        if day > cutoff
        else "missing_baseline"
        if baseline is None
        else "missing_price"
        if value is None
        else "available"
    )
    return {"x": x, "date": day.isoformat(), "value": _ratio(baseline, value), "status": status}


# --- conditions ------------------------------------------------------------------


def _mmdd(value: str) -> tuple[int, int]:
    try:
        month, day = (int(piece) for piece in value.split("-"))
        date(2000, month, day)
    except (ValueError, AttributeError):
        raise ValueError(f"Invalid month-day: {value}") from None
    return month, day


def _mapped_day(year: int, month_day: tuple[int, int]) -> date:
    month, day = month_day
    if month == 2 and day == 29 and not gregorian.isleap(year):
        day = 28
    return date(year, month, day)


def _interval_rules(params: dict, today: date) -> tuple[tuple, tuple, bool, int]:
    """(start, end, crosses the year end, current year). An end before the start
    crosses into the next year; the current year is the latest one already begun
    or, before this year's start, this calendar year."""
    start = _mmdd(params.get("start_mmdd", "09-20"))
    end = _mmdd(params.get("end_mmdd", "10-15"))
    cross = end < start
    current = today.year - int(cross and (today.month, today.day) <= end)
    return start, end, cross, int(params.get("current_year") or current)


def _selected_years(params: dict, current: int) -> list[int]:
    count = params.get("historical_years", DEFAULT_YEARS)
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= MAX_YEARS:
        raise ValueError(f"historical_years must be between 1 and {MAX_YEARS}")
    return list(range(current - count, current))


def plan_scope(params: dict, today: date) -> tuple[date, date]:
    """Inclusive price bounds of every year in the research, never in the future."""
    params = {key: value for key, value in params.items() if value is not None}
    kind = params.get("kind", "monthly")
    if kind == "monthly":
        current = int(params.get("current_year") or today.year)
        years = [*_selected_years(params, current), current]
        start, end = date(min(years), 1, 1), min(today, date(current, 12, 31))
    elif kind == "interval":
        start_md, end_md, cross, current = _interval_rules(params, today)
        years = [*_selected_years(params, current), current]
        start = _mapped_day(min(years), start_md)
        end = min(today, _mapped_day(current + int(cross), end_md))
    else:
        raise ValueError(f"Unsupported research kind: {kind}")
    if start > end:
        raise ValueError("The requested range has not started; no price collection is due")
    return start, end


def period_ranges(params: dict, today: date) -> list[tuple[date, date]]:
    """Calendar bounds of each year's period(s) with the ``LOOKBACK_DAYS`` before, for reading
    only the bars needed."""
    params = {key: value for key, value in params.items() if value is not None}
    if params.get("kind", "monthly") == "monthly":
        current = int(params.get("current_year") or today.year)
        bounds = [(date(year, 1, 1), date(year, 12, 31))
                  for year in [*_selected_years(params, current), current]]
    else:
        start_md, end_md, cross, current = _interval_rules(params, today)
        bounds = [(_mapped_day(year, start_md), _mapped_day(year + int(cross), end_md))
                  for year in [*_selected_years(params, current), current]]
    return [(first - timedelta(days=LOOKBACK_DAYS), last) for first, last in bounds]


# --- computation -----------------------------------------------------------------


def _candle(year, current, first, last, index, cutoff, calendar, benchmark, sector=None) -> dict:
    expected = sessions(first, last, calendar)
    done = [day for day in expected if day <= cutoff]
    row = {"year": year, "current": current, "period_start": first.isoformat(),
           "period_end": last.isoformat(), "expected_sessions": len(expected)}
    if not expected:
        return {**row, "status": "no_data"}
    if not done:
        return {**row, "status": "not_started"}
    in_progress = done[-1] < expected[-1]
    end = done[-1]
    if in_progress and index.get(end, {}).get("close") is None:
        # A period still running ends at its latest close: today's bar can lack
        # one until the provider settles it. A finished period never moves.
        end = max((day for day in done if index.get(day, {}).get("close") is not None), default=end)
    done = [day for day in done if day <= end]
    present = [day for day in done if index.get(day, {}).get("close") is not None
               and index[day].get("open") is not None]
    if not present:
        return {**row, "status": "no_data", "start_date": done[0].isoformat()}
    opening, closing = index.get(done[0], {}).get("open"), index.get(end, {}).get("close")
    high = max((index[day]["high"] for day in present if index[day].get("high") is not None), default=None)
    low = min((index[day]["low"] for day in present if index[day].get("low") is not None), default=None)
    row.update(start_date=done[0].isoformat(), end_date=end.isoformat(), sessions=len(present),
               missing_dates=[day.isoformat() for day in done if day not in present],
               open=_text(opening), close=_text(closing), high=_text(high), low=_text(low))
    if opening is None or closing is None:
        # Without the first open or the last close there is no change to report.
        return {**row, "status": "incomplete"}
    row.update(status="in_progress" if in_progress else "complete", change=_ratio(opening, closing),
               high_change=_ratio(opening, high), low_change=_ratio(opening, low))
    before = sessions(first - timedelta(days=LOOKBACK_DAYS), first - timedelta(days=1), calendar)
    prior = before[-1] if before else None
    for prefix, excess, reference in (("benchmark", "excess", benchmark),
                                      ("sector", "sector_excess", sector)):
        if reference is not None:
            row.update(_compared(prefix, excess, reference, index, done[0], prior, end))
    return row


def _start(reference: dict, own: dict, first: date, prior: date | None):
    """Where the stock and a reference start a comparison, and on which basis.

    Both start at their first opens, or both at the previous session's close when the
    reference's first open is missing or equals that close (older index data repeats the
    previous close as the open); with no previous close the first opens are used.
    """
    opening = reference.get(first, {}).get("open")
    before = reference.get(prior, {}).get("close") if prior else None
    if before is not None and (opening is None or opening == before):
        return own.get(prior, {}).get("close"), before, "previous_close"
    return own.get(first, {}).get("open"), opening, "open"


def _compared(prefix, excess, reference, index, first, prior, end) -> dict:
    """A reference's change over the stock's sessions and the stock's excess over it."""
    own_start, other_start, basis = _start(reference, index, first, prior)
    other_close = reference.get(end, {}).get("close")
    output = {f"{prefix}_open": _text(other_start), f"{prefix}_close": _text(other_close),
              f"{prefix}_change": _ratio(other_start, other_close), f"{prefix}_basis": basis}
    own_change = _ratio(own_start, index.get(end, {}).get("close"))
    if output[f"{prefix}_change"] is not None and own_change is not None:
        with localcontext() as context:
            context.prec = 34
            output[excess] = str(Decimal(own_change) - Decimal(output[f"{prefix}_change"]))
    return output


def period_stats(candles: list[dict], target_n: int) -> dict:
    """Statistics of the complete past years of one period."""
    sample = [c for c in candles if not c["current"] and c["status"] == "complete"]
    values = statistics([c["change"] for c in sample])
    paired = [c for c in sample if c.get("excess") is not None]
    excess = statistics([c["excess"] for c in paired])
    sector_paired = [c for c in sample if c.get("sector_excess") is not None]
    sector_excess = statistics([c["sector_excess"] for c in sector_paired])
    output = {
        "target_n": target_n, "n": values["n"], "up": values["up"], "flat": values["flat"],
        **{key: values.get(key) for key in ("median", "mean", "q25", "q75", "up_ratio", "whisker_low", "whisker_high", "outliers")},
        "best": values.get("max"), "worst": values.get("min"),
        "paired_n": excess["n"], "beat": excess["up"],
        "median_excess": excess.get("median"), "mean_excess": excess.get("mean"),
        "beat_ratio": paired_ratio(excess["up"], excess["n"]),
        "benchmark_median": statistics([c["benchmark_change"] for c in paired]).get("median"),
        "benchmark_excess_box": excess, "sector_excess_box": sector_excess,
        "sector_paired_n": sector_excess["n"], "sector_beat": sector_excess["up"],
        "sector_beat_ratio": paired_ratio(sector_excess["up"], sector_excess["n"]),
        "sector_median": statistics([c["sector_change"] for c in sector_paired]).get("median"),
        "sector_median_excess": sector_excess.get("median"), "sector_mean_excess": sector_excess.get("mean"),
    }
    if sample:
        ranked = sorted(sample, key=lambda c: Decimal(c["change"]))
        output["worst_year"], output["best_year"] = ranked[0]["year"], ranked[-1]["year"]
        low, high = wilson_interval(values["up"], values["n"])
        output.update(up_low=str(low), up_high=str(high), coin_flip=low <= Decimal("0.5") <= high)
    return PeriodStats.model_validate(output).model_dump()


def compute_research(
    params: dict, bars: list[dict], today: date | None = None, benchmark: dict | None = None,
    sector: dict | None = None, *, provisional: bool = False,
) -> dict:
    """One security; ``today`` is the research cutoff (the last completed session).

    ``provisional``: the bars end with today's unfinished session (``iirp.analysis.provisional``),
    which is then the cutoff.
    """
    params = {key: value for key, value in params.items() if value is not None}
    kind = params.get("kind", "monthly")
    calendar = params.get("calendar", "XNYS")
    as_of = today or datetime.now(ET).date()
    cutoff = as_of if provisional else completed_through(today, calendar)
    index = _bars_by_date(bars)
    paired = None
    if benchmark is not None and benchmark.get("status") == "available":
        paired = _bars_by_date(benchmark.get("bars", []))
    sector_paired = _bars_by_date(sector.get("bars", [])) if sector and sector.get("status") == "available" else None
    if kind == "monthly":
        current = int(params.get("current_year") or as_of.year)
        bounds = [(month, f"{month:02d}-01", f"{month:02d}-{gregorian.monthrange(2001, month)[1]:02d}",
                   lambda year, m=month: (date(year, m, 1), date(year, m, gregorian.monthrange(year, m)[1])),
                   False)
                  for month in range(1, 13)]
    elif kind == "interval":
        start_md, end_md, cross, current = _interval_rules(params, as_of)
        bounds = [(None, f"{start_md[0]:02d}-{start_md[1]:02d}", f"{end_md[0]:02d}-{end_md[1]:02d}",
                   lambda year: (_mapped_day(year, start_md), _mapped_day(year + int(cross), end_md)),
                   cross)]
    else:
        raise ValueError(f"Unsupported research kind: {kind}")
    years = _selected_years(params, current)
    periods = []
    for month, start_mmdd, end_mmdd, span, cross in bounds:
        candles = [_candle(year, year == current, *span(year), index, cutoff, calendar, paired, sector_paired)
                   for year in [*years, current]]
        periods.append({
            "key": str(month) if month else "interval", "month": month,
            "start_mmdd": start_mmdd, "end_mmdd": end_mmdd, "cross_year": cross,
            "stats": period_stats(candles, len(years)), "years": candles,
        })
    result = {
        "kind": kind,
        "metadata": {
            "params": params, "historical_years": years, "current_year": current,
            "cutoff_date": cutoff.isoformat(), "calendar": calendar,
            "calendar_version": calendar_version(),
            "sector": public_sector(sector), "sector_comparison_included": True,
            "benchmark": {"symbol": benchmark["symbol"], "status": benchmark.get("status", "unknown")}
            if benchmark else None,
        },
        "periods": periods,
    }
    if kind == "monthly":
        result["annual_extrema"] = annual_extrema(index, years, current, cutoff, calendar)
    return ResearchResult.model_validate(result).model_dump(mode="json")
