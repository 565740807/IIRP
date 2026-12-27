"""A company's checkup as last computed by the worker (``stock_checkup``); one row is read.

``state``: ``ready`` with the checkup; ``pending`` for a company the worker has seen as covered
but not computed yet; ``not_covered`` for any other company (the covered stocks are the S&P 500
and Nasdaq-100 members and the watched stocks).
"""

from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Path

from iirp.access import guest_read
from iirp.api.schemas import Output
from iirp.checkup.models import CheckupFinancials, StockCheckup
from iirp.db import session

router = APIRouter(prefix="/api/v1/checkup")
Key = Literal["net_income", "cash_flow", "accruals", "dilution", "leverage", "gross_profit",
              "liquidity", "momentum", "volatility"]


class Item(Output):
    key: Key
    # not_positive (≤ 0), above / below a fixed bar, high / low: the top or bottom 10% compared.
    bar: Literal["not_positive", "above", "below", "high", "low"]
    compared: Literal["sp500", "sector"] | None = None
    state: Literal["ok", "missing", "not_applicable"]
    value: float | None = None
    # Below the lenient bar; None when it cannot be told (too few compared members).
    below: bool | None = None
    # The share of the compared members with a lower value.
    percentile: float | None = None
    group_size: int | None = None
    end: date | None = None
    filed: date | None = None
    session: date | None = None
    # missing: not_read, no_xbrl, ifrs_only, read_failed, stale_or_absent, no_prices,
    # short_history; ok: small_group.
    reason: str | None = None


class Quarter(Output):
    end: date
    revenue: float | None = None
    net_income: float | None = None
    cfo: float | None = None
    shares: float | None = None
    debt_ratio: float | None = None


class Financials(Output):
    status: str
    fetched_at: datetime | None = None
    latest_filed: date | None = None
    shares_source: Literal["cover", "average"] | None = None


class Checkup(Output):
    issuer_id: str
    state: Literal["ready", "pending", "not_covered"]
    symbol: str | None = None
    computed_at: datetime | None = None
    as_of: date | None = None
    sector: str | None = None
    sector_source: Literal["sp500_gics", "yahoo", "none"] | None = None
    member: bool = False
    financial: bool = False
    financials: Financials | None = None
    items: list[Item] = []
    below: int = 0
    judged: int = 0
    history: list[Quarter] = []


@router.get("/{issuer_id}", response_model=Checkup)
@guest_read
def read_checkup(issuer_id: str = Path(pattern=r"^\d{10}$")):
    with session() as s:
        row = s.get(StockCheckup, issuer_id)
        if row is None:
            # A covered company has a financials row with a next read due; one no longer
            # covered has none due.
            known = s.get(CheckupFinancials, issuer_id)
            state = "pending" if known and known.due_at else "not_covered"
            return {"issuer_id": issuer_id, "state": state}
        return {**row.payload, "issuer_id": issuer_id, "state": "ready",
                "computed_at": row.computed_at, "as_of": row.as_of}
