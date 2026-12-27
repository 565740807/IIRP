"""Index lists (weekly update state, update now), a security's sector classification and
its seasonality."""

from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Path, Response
from pydantic import BaseModel, ConfigDict

from iirp.access import guest_read, guest_request
from iirp.api.schemas import ProvisionalToday
from iirp.db import session
from iirp.messages import UserError

router = APIRouter(prefix="/api/v1")
SYMBOL = Path(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9][A-Za-z0-9.^=-]{0,31}$")
# An index's code too (^GSPC), for the reads of the long-term prices.
PRICE_SYMBOL = Path(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9^][A-Za-z0-9.^=-]{0,31}$")
IndexName = Literal["sp500", "nasdaq100"]


class Output(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class IndexList(Output):
    index_name: IndexName
    members: int
    updated_at: datetime | None = None
    attempted_at: datetime | None = None
    # Message of the last failed attempt after the last success; the old list stays in use.
    error: str | None = None
    running: bool
    # Now when due, the retry time after a failure, otherwise the next weekly time.
    next_run_at: datetime


class IndexListsOutput(Output):
    """The two unofficial index lists and their fixed weekly update time (US Eastern)."""
    items: list[IndexList]
    weekday: Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    time: str
    timezone: str
    retry_seconds: int
    next_scheduled_at: datetime


class SectorRef(Output):
    id: str
    etf: str


class GroupRef(Output):
    id: str
    # The group's primary ETF; None when no suitable ETF exists (coverage pending).
    etf: str | None = None
    coverage: Literal["complete", "partial", "reference", "pending"]


class UpEstimate(Output):
    """A month's estimated chance to rise: its up years shrunk toward its peers in that month
    (``iirp.analysis.season_prior``). Historical statistics, not a recommendation."""
    # Fractions ("0.58" is 58%).
    up_chance: str
    # The stock's GICS sector, or every index member when it has none or the sector is small.
    peer: Literal["sector", "all"]
    peer_up_chance: str
    # The mean of the peers' own medians in that month; None without any.
    peer_median: str | None = None


class MonthSummary(Output):
    """One month over the complete past years: how many there were, rose, and the median."""
    month: int
    n: int
    up: int
    # Open → close change as a fraction ("0.035" is +3.5%); None without any complete year.
    median: str | None = None
    # None until the worker has fitted this window's priors.
    estimate: UpEstimate | None = None


class HeatCell(Output):
    month: int
    # The monthly study's candle status; the current year's month runs "in_progress".
    status: Literal["complete", "in_progress", "not_started", "no_data", "incomplete"]
    change: str | None = None


class HeatYear(Output):
    year: int
    current: bool
    cells: list[HeatCell]


class YearToDate(Output):
    # The previous year's last close to the latest close, as the sector strip measures it.
    value: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    status: Literal["available", "missing", "before_listing", "no_prices"]


class SeasonalityOutput(Output):
    """This month's pattern and the year × month table, as the monthly study of the
    default ten past years computes them from the long-term daily store.

    ``status`` is ``no_prices`` (with ``reason``, a message code) when the stock has no
    long-term daily prices here; every other field is then empty.
    """
    symbol: str
    status: Literal["available", "no_prices"]
    reason: str | None = None
    current_year: int
    current_month: int
    historical_years: list[int] = []
    cutoff_date: str | None = None
    first_date: str | None = None
    complete_through: str | None = None
    this_month: MonthSummary | None = None
    next_month: MonthSummary | None = None
    year_to_date: YearToDate | None = None
    # January to December.
    months: list[MonthSummary] = []
    # Newest year first; the current year's row included.
    years: list[HeatYear] = []
    today: ProvisionalToday | None = None


class ClassificationOutput(Output):
    """Sector of a security: the S&P 500 list's GICS first, then Yahoo's sector, else none.

    ``refresh`` is ``needed`` when the identity was checked before Yahoo's sector was
    kept (the page may ask once), ``pending`` while that refresh runs.
    """
    symbol: str
    source: Literal["sp500_gics", "yahoo", "none"]
    sector: SectorRef | None = None
    industry_group: GroupRef | None = None
    gics_sector: str | None = None
    gics_sub_industry: str | None = None
    yahoo_sector: str | None = None
    yahoo_industry: str | None = None
    indexes: list[IndexName]
    removed_on: date | None = None
    refresh: Literal["none", "needed", "pending"]


@router.get("/index-constituents", response_model=IndexListsOutput)
@guest_read
def index_lists():
    from iirp.market.constituents import status

    with session() as s:
        return status(s)


@router.post("/index-constituents/refresh", response_model=IndexListsOutput, status_code=202)
def index_lists_refresh():
    """Update both lists now (one job each unless one already runs)."""
    from iirp.market.constituents import SOURCES, enqueue, status

    with session() as s, s.begin():
        enqueue(s, list(SOURCES), trigger="manual")
    with session() as s:
        return status(s)


@router.get("/securities/{symbol}/classification", response_model=ClassificationOutput)
@guest_read
def classification(response: Response, symbol: str = SYMBOL):
    """A watched company's classification comes from its snapshot, unless it waits for an
    identity refresh under way: that is read now, as the page reads it again until it ends."""
    from iirp import overview_snapshots
    from iirp.market.classification import _ticker, classify

    found = overview_snapshots.lookup_prices("classification", _issuer(_ticker(symbol)),
                                             {"symbol": _ticker(symbol)})
    if found is not None and found[0]["refresh"] != "pending":
        response.headers[overview_snapshots.HEADER] = "stale" if found[1] else "current"
        return found[0]
    with session() as s:
        return classify(s, symbol)


def _issuer(code):
    from sqlalchemy import select

    from iirp.models import Security

    with session() as s:
        return s.scalar(select(Security.issuer_id).where(Security.symbol == code)
                        .order_by(Security.id).limit(1))


@router.post("/securities/{symbol}/classification/refresh", response_model=ClassificationOutput, status_code=202)
@guest_request("classification")
def classification_refresh(symbol: str = SYMBOL):
    """Ask once for the identity refresh a classification is waiting for; otherwise nothing."""
    from iirp.market.classification import request_refresh

    try:
        with session() as s, s.begin():
            return request_refresh(s, symbol)
    except UserError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/securities/{symbol}/seasonality", response_model=SeasonalityOutput)
@guest_read
def seasonality(response: Response, symbol: str = PRICE_SYMBOL, today: bool = True):
    """Read-only: local long-term daily bars; a stock without them returns ``no_prices``.
    ``today`` (unless false): today's session as a provisional bar from the saved quote snapshot."""
    from iirp import overview_snapshots
    from iirp.analysis import seasonality as study
    from iirp.models import now

    code = study._code(symbol)
    # A watched company's code comes from its snapshot.
    found = overview_snapshots.lookup_prices("seasonality", _issuer(code), {"symbol": code})
    with session() as s:
        if found is None:
            return study.seasonality(s, symbol, include_today=today)
        response.headers[overview_snapshots.HEADER] = "stale" if found[1] else "current"
        return study.with_today(s, found[0], now(), include_today=today)
