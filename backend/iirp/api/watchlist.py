"""The watched stock codes: list, add, remove, import, reorder, acknowledge, mark as seen and
set the big-move threshold; local reads and writes only.

A guest with an identity reads and changes their own list in their sandbox (``iirp.watchlist``);
an anonymous guest reads an empty list and may not change it (403 ``guest.identity_required``).
"""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Response
from pydantic import BaseModel, Field

from iirp.access import guest, guest_read, guest_sandbox
from iirp.api.insider_schemas import Output
from iirp.api.sectors import OvernightTrade
from iirp.db import session
from iirp.messages import UserError

router = APIRouter(prefix="/api/v1/watchlist")


class WatchlistEntry(Output):
    # Upper case with "." read as "-" (BRK-B).
    ticker: str
    # The name a local table gives the code (index lists, saved securities, SEC issuers).
    name: str | None = None
    issuer_id: str | None = None
    # Whether any local table knows the code; a code without local data is still kept.
    local: bool
    added_at: datetime
    # When its company page last read its data; news of the code after the later of this
    # and ``added_at`` is new. Null before the first time.
    seen_at: datetime | None = None


class WatchlistOutput(Output):
    # In list order: the reader's order; new codes join the end.
    items: list[WatchlistEntry]
    limit: int
    # News up to this time has been acknowledged for the whole list; null before the first time.
    acknowledged_at: datetime | None = None
    # A day's move of at least this many percent (either way) marks a stock.
    move_threshold: float


class BoardQuote(Output):
    """Today's price and change, as the stock's page header shows them (``stocks_today``)."""
    # The regular-session quote in session, else the close the change ends on; null when unknown.
    price: str | None = None
    currency: str | None = None
    # A ratio (0.0123 is +1.23%) against the previous session's close; null when unknown.
    change: str | None = None
    session: Literal["intraday", "close"]
    # The session the change ends on.
    end_date: str
    # The quote's time for an intraday price, or for a price quoted before its day's close.
    as_of: datetime | None = None
    delayed: bool
    fetched_at: datetime | None = None


class BoardExtended(Output):
    """The pre-market or after-hours price, read from the same saved quote as ``quote``."""
    session: Literal["pre", "post"]
    price: str
    # A ratio (0.0123 is +1.23%) against the regular close; the big-move mark uses the same.
    change: str
    # When it was quoted. After 20:00 and until the next pre-market starts (over weekends
    # and holidays too), the latest session's after-hours price stays.
    at: datetime


class BoardTrend(Output):
    """A stock's last closes (up to 40 completed sessions) for a small line; display only."""
    # Oldest first, rounded for display; at least two.
    closes: list[str]
    start_date: str
    end_date: str


class BoardSector(Output):
    """The stock's sector by the rule the analysis page's automatic sector comparison uses."""
    # A sector id of config/sector-map.toml, or "other" when no rule places the stock.
    id: str
    # The translation key of its name (the home sector strip's name for a sector).
    name_key: str


class BoardMark(Output):
    """Something to notice about a watched stock, decided by the server (iirp.watchlist_marks)."""
    # A big move today, earnings within seven days, or new Insider trades.
    kind: Literal["move", "earnings", "insider"]
    # When it became news: the quote's time, the earnings time, or the newest filing's acceptance.
    at: datetime
    # A message (code and parameters) saying what it is.
    text: str
    # The block of the company page it points to (#chart, #earnings, #insider).
    anchor: Literal["chart", "earnings", "insider"]


class BoardItem(Output):
    ticker: str
    name: str | None = None
    issuer_id: str | None = None
    added_at: datetime
    seen_at: datetime | None = None
    # Its long-term daily prices got no new bar for several sessions: it has most likely
    # stopped trading and can be removed from the list.
    quiet: bool
    quote: BoardQuote
    # Null without daily prices of at least two of those sessions.
    trend: BoardTrend | None = None
    # Null in the regular session, and when no price was quoted in the extended hours shown.
    extended: BoardExtended | None = None
    # From 20:00 Eastern before a session until its open; null at other times.
    overnight: OvernightTrade | None = None
    sector: BoardSector
    # In the order move, earnings, Insider; empty when there is nothing to notice.
    marks: list[BoardMark]


class WatchlistBoard(Output):
    as_of: datetime
    # The US stock market's period now (``iirp.market.stock_quotes.market_phase``).
    period: Literal["regular", "pre", "post", "overnight", "closed"]
    # The latest time any of the quotes was fetched.
    updated_at: datetime | None = None
    limit: int
    # The big-move threshold the marks used, in percent.
    move_threshold: float
    # In list order, as GET /api/v1/watchlist lists them.
    items: list[BoardItem]


class WatchlistAdd(BaseModel):
    ticker: str = Field(min_length=1, max_length=32)


class WatchlistImport(BaseModel):
    text: str = Field(max_length=10_000)


class WatchlistOrder(BaseModel):
    # Every watched code once, first to last.
    tickers: list[Annotated[str, Field(max_length=32)]] = Field(max_length=500)


class WatchlistImportOutput(WatchlistOutput):
    added: list[str]
    existing: list[str]
    # Pasted words that are not stock codes, as given.
    invalid: list[str]
    # Codes left out because the list reached its limit.
    over_limit: list[str]


class NewsOwner(Output):
    id: str
    name: str


class NewsTrader(Output):
    """The new trades of the same filing owners on one side."""
    # Their newest transaction (its detail page is /transactions/{id}).
    id: str
    side: Literal["buy", "sell"]
    owners: list[NewsOwner]
    # The counted amount; null when no trade has a usable price.
    amount: str | None = None
    # Some trades have no usable price and are left out of the amount.
    amount_partial: bool = False
    amount_estimated: bool = False
    # Some trades have a suspect price: shown, their amounts not counted.
    price_mismatch: bool = False
    trades: int
    first_date: str
    last_date: str
    # When the SEC accepted the newest (for a correction, the original filing's time).
    accepted_at: datetime


class InsiderNews(Output):
    ticker: str
    issuer_id: str
    name: str
    # News of this code starts here: the later of when it was added and when it was last seen.
    since: datetime
    latest_at: datetime
    # Transactions, counted one by one.
    trades: int
    buys: int
    sales: int
    # One line per insider and side, largest amount first (at most five), and how many there are.
    traders: list[NewsTrader]
    trader_count: int


class WatchlistNews(Output):
    # Read up to this time; acknowledging sends it back.
    as_of: datetime
    acknowledged_at: datetime | None = None
    # Codes with new open-market purchases or sales, the newest first.
    insider: list[InsiderNews]


class WatchlistAcknowledge(BaseModel):
    at: datetime


class WatchlistSeen(BaseModel):
    # The time the company page read its data.
    at: datetime


class WatchlistThreshold(BaseModel):
    # Percent, from 1 to 20 in steps of 0.5.
    move_threshold: float


def _state(s):
    from iirp.watchlist import state

    return state(s)


@router.get("", response_model=WatchlistOutput)
@guest_read
def read_watchlist():
    with session() as s:
        return _state(s)


@router.get("/board", response_model=WatchlistBoard)
@guest_read
def read_board(response: Response):
    """The watched codes with names, today's prices and changes for the side panel; local
    reads only. New quotes come from the shared request, POST /api/v1/insider/quotes."""
    from iirp import page_snapshots
    from iirp.models import now
    from iirp.watchlist import board

    at = now()
    # The worker reads ahead the owner's list only.
    facts = None if guest() else page_snapshots.lookup("board", {}, response, at)
    with session() as s:
        return board(s, at, facts)


@router.post("", response_model=WatchlistOutput)
@guest_sandbox
def add_to_watchlist(body: WatchlistAdd):
    from iirp.watchlist import add

    try:
        with session() as s, s.begin():
            add(s, body.ticker)
            return _state(s)
    except UserError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/{ticker}", response_model=WatchlistOutput)
@guest_sandbox
def remove_from_watchlist(ticker: str = Path(min_length=1, max_length=32)):
    from iirp.watchlist import remove

    with session() as s, s.begin():
        remove(s, ticker)
        return _state(s)


@router.post("/import", response_model=WatchlistImportOutput)
@guest_sandbox
def import_watchlist(body: WatchlistImport):
    from iirp.watchlist import import_text

    try:
        with session() as s, s.begin():
            result = import_text(s, body.text)
            return {**_state(s), **result}
    except UserError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.put("/order", response_model=WatchlistOutput)
@guest_sandbox
def reorder_watchlist(body: WatchlistOrder):
    """Put the list in this order. It must name every watched code once; otherwise nothing
    changes and the answer is 409 (the list changed elsewhere) or 422 (a repeated code)."""
    from iirp.watchlist import reorder

    try:
        with session() as s, s.begin():
            reorder(s, body.tickers)
            return _state(s)
    except UserError as exc:
        status = 422 if exc.code == "watchlist.order_repeated" else 409
        raise HTTPException(status, str(exc)) from exc


@router.get("/news", response_model=WatchlistNews)
@guest_read
def read_news():
    """New open-market Insider purchases and sales of the watched codes since each code's
    start (the later of when it was added and when it was last seen); local reads only."""
    from iirp.insider.activity import new_trades
    from iirp.models import now
    from iirp.watchlist import acknowledged_at, since

    at = now()
    with session() as s:
        return {"as_of": at, "acknowledged_at": acknowledged_at(s), "insider": new_trades(s, since(s), at=at)}


@router.put("/acknowledged", response_model=WatchlistOutput)
@guest_sandbox
def acknowledge_watchlist(body: WatchlistAcknowledge):
    """News of every watched code up to ``at`` (the time the page read it) has been seen."""
    from iirp.watchlist import acknowledge

    if body.at.tzinfo is None:
        raise HTTPException(422, str(UserError("watchlist.time_without_zone")))
    with session() as s, s.begin():
        acknowledge(s, body.at)
        return _state(s)


@router.put("/threshold", response_model=WatchlistOutput)
@guest_sandbox
def set_threshold(body: WatchlistThreshold):
    """Keep the big-move threshold (percent, from 1 to 20 in steps of 0.5)."""
    from iirp.watchlist import set_move_threshold

    try:
        with session() as s, s.begin():
            set_move_threshold(s, body.move_threshold)
            return _state(s)
    except UserError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.put("/{ticker}/seen", response_model=WatchlistOutput)
@guest_sandbox
def mark_seen(body: WatchlistSeen, ticker: str = Path(min_length=1, max_length=32)):
    """The code's news up to ``at`` (the time its company page read its data, never later than
    now) has been seen; an older time, or a code that is not watched, changes nothing."""
    from iirp.watchlist import seen

    if body.at.tzinfo is None:
        raise HTTPException(422, str(UserError("watchlist.time_without_zone")))
    with session() as s, s.begin():
        seen(s, ticker, body.at)
        return _state(s)
