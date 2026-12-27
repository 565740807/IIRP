"""Annual high/low months from split-only daily highs/lows, never adjusted close."""
from datetime import date

from pydantic import BaseModel

from iirp.analysis.calendar import sessions


class Extremum(BaseModel):
    date: str
    month: int
    price: str


class AnnualExtremaYear(BaseModel):
    year: int
    high: Extremum
    low: Extremum


class MonthCount(BaseModel):
    month: int
    count: int


class AnnualExtrema(BaseModel):
    n: int
    price_basis: str = "split_only"
    high_months: list[MonthCount]
    low_months: list[MonthCount]
    years: list[AnnualExtremaYear]
    incomplete_years: list[int]
    current: AnnualExtremaYear | None


def annual_extrema(index, years, current, cutoff, calendar="XNYS"):
    """Only whole past calendar years with every session's valid high and low
    enter counts. Missing days cannot certify an annual extremum. Equal prices
    choose the earliest session. Current-year observations remain separate.
    """
    def extrema(year, days):
        ordered = sorted(days)
        high = max(ordered, key=lambda d: index[d]["high"])
        low = min(ordered, key=lambda d: index[d]["low"])
        def item(day, field):
            return {"date": str(day), "month": day.month, "price": str(index[day][field])}
        return {"year": year, "high": item(high, "high"), "low": item(low, "low")}
    complete, incomplete = [], []
    for year in years:
        expected = sessions(date(year, 1, 1), date(year, 12, 31), calendar)
        if year >= current or expected[-1] > cutoff or any(
            not index.get(d) or index[d]["high"] is None or index[d]["low"] is None for d in expected
        ):
            incomplete.append(year)
            continue
        complete.append(extrema(year, expected))
    days = [d for d, bar in index.items() if d.year == current and d <= cutoff
            and bar["high"] is not None and bar["low"] is not None]
    def counts(field):
        return sorted([{"month": m, "count": sum(row[field]["month"] == m for row in complete)}
                       for m in range(1, 13)], key=lambda r: (-r["count"], r["month"]))
    return {"n": len(complete), "high_months": counts("high"), "low_months": counts("low"),
            "years": complete, "incomplete_years": incomplete,
            "current": extrema(current, days) if days else None, "price_basis": "split_only"}
