"""A stock's seasonality for its overview: the monthly study, read from the long-term store.

The numbers are the monthly research (``research.compute_research``) of the
default ten complete past years, computed on request from the long-term daily
bars (index members, watched stocks, sector and group ETFs, benchmarks). The
inputs are the ones a monthly analysis with the default conditions started now
would use: the cutoff it would freeze (``analysis_cutoff`` of the stock, the
default benchmark and sector reference, as ``cutoff_symbols`` lists them), the
same date ranges and the same bar reader, so every cell equals that analysis's
cell. Year to date follows the
sector strip's rule: the previous year's last close to the latest close.

A stock without a long-term series has no numbers here (``no_prices``); the
monthly study fetches what it needs. This module reads local tables only and
never asks a source.
"""

from datetime import date, datetime

from sqlalchemy import select

from iirp.analysis import provisional
from iirp.analysis.calendar import ET
from iirp.analysis.dependencies import research_ranges
from iirp.analysis.requests import cutoff_symbols
from iirp.analysis.research import DEFAULT_YEARS, compute_research
from iirp.analysis.sectors import closing_periods, valid_closes
from iirp.market.cache import analysis_cutoff, bars_version, price_bars
from iirp.market.classification import sectors_of
from iirp.market.long_prices import final_session, local_series
from iirp.messages import msg
from iirp.models import LongPriceSeries, Security, now


def _code(symbol: str) -> str:
    return symbol.strip().upper().replace(".", "-")


def _month(period: dict) -> dict:
    stats = period["stats"]
    return {"month": period["month"], "n": stats["n"], "up": stats["up"],
            "median": stats["median"]}


def _year_to_date(bars: list[dict], cutoff: date, listed_from: date | None,
                  first: date | None = None) -> dict:
    """``first``: the day of the series' first close when ``bars`` start later."""
    closes = {day: close for day, close in valid_closes(bars).items() if day <= cutoff}
    if not closes:
        return {"value": None, "start_date": None, "end_date": None, "status": "no_prices"}
    return closing_periods(closes, min(first or min(closes), min(closes)), max(closes),
                           listed_from)["ytd"]


def _heat(periods: list[dict]) -> list[dict]:
    """One row per year, newest first; each row has the twelve months' candles."""
    rows = [{"year": candle["year"], "current": candle["current"], "cells": []}
            for candle in periods[0]["years"]]
    for period in periods:
        for row, candle in zip(rows, period["years"], strict=True):
            row["cells"].append({"month": period["month"], "status": candle["status"],
                                 "change": candle["change"]})
    return rows[::-1]


def _defaults(symbol: str) -> dict:
    """A monthly analysis's conditions when only the stock is given."""
    from iirp.api.schemas import AnalysisInput

    return AnalysisInput(request_id="seasonality", tickers=[symbol]).model_dump()


def seasonality(s, symbol: str, at: datetime | None = None, *, include_today: bool = False) -> dict:
    """``include_today``: this month and year to date end with today's session as a provisional
    bar from the saved quote snapshot (``iirp.analysis.provisional``); nothing is asked for."""
    at = at or now()
    return with_today(s, stored(s, symbol, at), at, include_today=include_today)


def stored(s, symbol: str, at: datetime, candle: dict | None = None) -> dict:
    """The study from the saved bars alone, as JSON (``with_today`` finishes it). ``tail``
    keeps what ending it on today's quote needs: the cutoff, the saved bars from December of
    last year (this year's candles, the year to date's starting close and the last bar), the day
    of the series' first close and of its last bar. ``candle``: today's provisional bar, which
    the study then ends on, read with the whole series."""
    code = _code(symbol)
    today = at.astimezone(ET).date()
    head = {"symbol": code, "current_year": today.year, "current_month": today.month}
    found = stored_inputs(s, code, at)
    if found is None:
        return {**head, "status": "no_prices",
                "reason": msg("seasonality.no_long_prices", symbol=code)}
    row, security, params = found["series"], found["security"], found["params"]
    cutoff = date.fromisoformat(params["cutoff_date"])
    bars, _ = price_bars(s, security.id, row.id, ranges=research_ranges(params, params["calendar"]))
    extended = provisional.extend(bars, candle)
    if extended is not None:
        bars, cutoff = extended, today
    result = compute_research({**params, "cutoff_date": cutoff.isoformat()}, bars, today=cutoff,
                              provisional=cutoff == today)
    periods = result["periods"]
    following = today.month % 12 + 1
    closes = [day for day, _ in valid_closes(bars).items() if day <= cutoff]
    return {
        **head, "status": "available", "reason": None,
        "historical_years": result["metadata"]["historical_years"],
        "cutoff_date": result["metadata"]["cutoff_date"],
        "first_date": str(row.start_date), "complete_through": str(row.complete_through),
        "this_month": _month(periods[today.month - 1]),
        "next_month": _month(periods[following - 1]),
        "year_to_date": _year_to_date(bars, cutoff, row.retain_from),
        "months": [_month(period) for period in periods],
        "years": _heat(periods),
        "tail": {"cutoff": str(cutoff), "params": params, "quote_symbol": security.symbol,
                 "sector": found["sector"],
                 "retain_from": str(row.retain_from) if row.retain_from else None,
                 "first": str(min(closes)) if closes else None,
                 # Not read here: a version that reads it may meet this snapshot after a rollback.
                 "last": bars[-1]["date"] if bars else None,
                 "bars": [bar for bar in bars if bar["date"] >= f"{today.year - 1}-12-01"]},
    }


def stored_inputs(s, code: str, at: datetime) -> dict | None:
    """The series, its security and the study's conditions a read at ``at`` uses."""
    stored = s.scalar(select(LongPriceSeries).where(LongPriceSeries.symbol == code,
                                                    LongPriceSeries.active.is_(True)))
    row = local_series(s, stored.security_id) if stored else None
    if row is None:
        return None
    security = s.get(Security, row.security_id)
    # The cutoff a monthly analysis with the default conditions would freeze now. That
    # analysis would fetch a final session the store still lacks (after the close, before
    # the daily update); read locally, the card ends at the latest saved session instead.
    symbols = cutoff_symbols(s, _defaults(security.symbol))
    cutoff = min(analysis_cutoff(s, symbols, final_session(as_of=at)), row.complete_through)
    params = {"kind": "monthly", "historical_years": DEFAULT_YEARS,
              "cutoff_date": cutoff.isoformat(), "current_year": at.astimezone(ET).date().year,
              "calendar": security.calendar or "XNYS"}
    sector = sectors_of(s, [security.symbol]).get(_code(security.symbol))
    return {"series": row, "security": security, "params": params, "sector": sector}


def inputs(s, symbol: str, at: datetime) -> dict | None:
    """What ``stored`` reads at ``at`` besides the bars, with the bars' version, as JSON:
    equal inputs give an equal read."""
    found = stored_inputs(s, _code(symbol), at)
    if found is None:
        return None
    row = found["series"]
    return {"series": bars_version(s, row), "retain_from": str(row.retain_from),
            "symbol": found["security"].symbol, "params": found["params"],
            "sector": found["sector"]}


def with_today(s, study: dict, at: datetime, *, include_today: bool = False) -> dict:
    """``stored`` finished at ``at``: with ``include_today``, while today's session can be
    added, this year's candles, this month and the year to date end on today's bar. Each
    month gets its estimated chance to rise (``season_prior``) beside its own counts."""
    from iirp.analysis import season_prior

    tail = study.get("tail")
    result = _with_today(s, study, at, include_today=include_today)
    # A read saved before the sector was kept has no estimate until it is read again.
    if tail is not None and "sector" in tail:
        season_prior.attach(s, result, tail["sector"])
    return result


def _with_today(s, study: dict, at: datetime, *, include_today: bool) -> dict:
    tail = study.get("tail")
    study = {key: value for key, value in study.items() if key != "tail"}
    if tail is None:
        return study
    today = at.astimezone(ET).date()
    study["today"] = provisional.idle(at, [tail["cutoff"]])
    if include_today and study["today"]["status"] == "excluded":
        candle, reason = provisional.snapshot(s, tail["quote_symbol"], at)
        # The series' last bar; a series that ends before last December has none here: a gap.
        extended = provisional.extend(tail["bars"][-1:], candle)
        if extended is None:
            study["today"].update(status="unavailable", reason=reason or "gap")
            return study
        provisional.include(study["today"], at, [candle])
        if date.fromisoformat(tail["cutoff"]).year != today.year:
            # Today's session opens a new year: the past years move with it.
            whole = stored(s, study["symbol"], at, candle)
            return {**{key: value for key, value in whole.items() if key != "tail"},
                    "today": study["today"]}
        bars = [*tail["bars"], extended[-1]]
        # The past years and their figures end before today; only this year moves.
        result = compute_research({**tail["params"], "cutoff_date": today.isoformat()}, bars,
                                  today=today, provisional=True)
        study["cutoff_date"] = result["metadata"]["cutoff_date"]
        study["years"] = [_heat(result["periods"])[0], *study["years"][1:]]
        retain = date.fromisoformat(tail["retain_from"]) if tail["retain_from"] else None
        study["year_to_date"] = _year_to_date(
            bars, today, retain, date.fromisoformat(tail["first"]) if tail["first"] else None)
    elif include_today:
        study["today"]["status"] = "none"
    return study
