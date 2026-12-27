"""Update now: one stock's daily bars and quote, all long-term series, and the session's candle.

POSTs only queue durable jobs (or answer from saved data); the worker fetches
under the existing Yahoo lane and pacing.
"""

from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from iirp.access import guest_post_read, guest_read, guest_request, owner_only
from iirp.api.schemas import Output, TodayCandle
from iirp.db import session
from iirp.messages import UserError

router = APIRouter()


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RefreshInput(Strict):
    symbol: str = Field(min_length=1, max_length=32)
    # The first day the chart shows; a stock without a cache fetches from here (plus a month).
    start_date: date | None = None


class RefreshState(Output):
    symbol: str
    status: Literal["idle", "queued", "running", "done", "partial", "failed"]
    # False when the request fell within the cooldown and nothing new was queued.
    accepted: bool | None = None
    requested_at: datetime | None = None
    finished_at: datetime | None = None
    cooldown_until: datetime | None = None
    cooldown_seconds: int
    step: Literal["bars", "quote"] | None = None
    done: int
    total: int
    # What the daily bars needed: ``long`` and ``cache`` fetched the recent sessions or the
    # cached range, ``history`` came with the quote, ``current`` were already up to date.
    bars: Literal["long", "cache", "history", "current", "unavailable"] | None = None
    reason: str | None = None
    complete_through: date | None = None


class TodayInput(Strict):
    symbol: str = Field(min_length=1, max_length=32)
    # The newest daily bar on the chart; an older session is not returned.
    after: date | None = None


class TodayOutput(Output):
    symbol: str
    today: TodayCandle | None = None
    cache_seconds: int


class LongRefreshState(Output):
    status: Literal["idle", "running", "done", "partial"]
    accepted: bool | None = None
    last_session: date
    # Active long-term series and the newest session any of them holds.
    symbols: int
    complete_through: date | None = None
    # The daily update time, US Eastern (config/refresh.toml).
    daily_time: str
    # True before today's close: only the previous session can be saved now.
    session_open: bool
    due: int
    total: int
    done: int
    failed: int
    started_at: datetime | None = None
    finished_at: datetime | None = None
    estimate_seconds: int | None = None
    seconds_per_symbol: float
    origin: Literal["manual", "daily"] | None = None
    batch_id: str | None = None


def _invoke(command, *args):
    try:
        return command(*args)
    except UserError as exc:
        raise HTTPException(422, str(exc)) from exc


def _symbol(value):
    from iirp.market.refresh import canonical
    return _invoke(canonical, value)


@router.post("/api/v1/prices/refresh", response_model=RefreshState, status_code=202)
@guest_request("refresh")
def refresh_stock(body: RefreshInput):
    """Update one stock now: recent daily bars (or its cached range) and the latest quote."""
    from iirp.market.refresh import request_stock
    symbol = _symbol(body.symbol)
    with session() as s, s.begin():
        return request_stock(s, symbol, body.start_date)


@router.get("/api/v1/prices/refresh", response_model=RefreshState)
@guest_read
def refresh_state(symbol: str):
    """A guest reads only their own updates (row-level security on ``batch``)."""
    from iirp.market.refresh import stock_state
    symbol = _symbol(symbol)
    with session() as s:
        return stock_state(s, symbol)


@router.post("/api/v1/prices/today", response_model=TodayOutput)
@guest_post_read("today's provisional candle as stored")
def today(body: TodayInput):
    """The session's provisional candle as saved; asks for a new snapshot when one is due."""
    from iirp.market.today import config, ensure
    symbol = _symbol(body.symbol)
    with session() as s, s.begin():
        return {"symbol": symbol, "today": ensure(s, symbol, body.after),
                "cache_seconds": config()["cache_seconds"]}


@router.get("/api/v1/long-prices/refresh", response_model=LongRefreshState)
@owner_only
def long_refresh_state():
    from iirp.market.refresh import all_state
    with session() as s:
        return all_state(s)


class TiingoState(Output):
    # A personal token is set (IIRP_TIINGO_API_KEY, the worker's; the page is told only
    # whether it is set); without it nothing is requested.
    enabled: bool
    # Codes asked this month, requests today (US Eastern) and in the last 60 minutes.
    symbols: int
    symbols_limit: int
    requests_today: int
    requests_day_limit: int
    requests_hour: int
    requests_hour_limit: int
    # Set while requests wait (a limit reached, or the provider asked to wait).
    retry_at: datetime | None = None
    # The series holding Tiingo bars now and those bars in all (bars a later download replaced
    # or a deletion removed are not counted); the other former members' series Yahoo has no
    # history for: those whose saved bars already hold their membership (nothing asked), those
    # Tiingo has no usable history for (checked again a month later), and those not checked yet.
    saved: int
    records: int
    covered: int
    unavailable: int
    unchecked: int


@router.get("/api/v1/long-prices/tiingo", response_model=TiingoState)
@owner_only
def tiingo_state():
    from iirp.market.tiingo_backfill import status
    from iirp.models import now
    with session() as s:
        return status(s, now())


@router.post("/api/v1/long-prices/refresh", response_model=LongRefreshState, status_code=202)
def long_refresh():
    """Update every long-term series to the latest completed session now, once."""
    from iirp.market.refresh import request_all
    with session() as s, s.begin():
        return request_all(s)
