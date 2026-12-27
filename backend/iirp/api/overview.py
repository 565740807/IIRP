"""Typed, local-only Insider overview reads and durable stock quote requests."""

import re
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, BeforeValidator, Field

from iirp.access import guest_read, guest_request
from iirp.api.insider_schemas import InsiderOwner, Output, SplitNote, TradePattern
from iirp.api.sectors import OvernightTrade, SectorToday
from iirp.db import session
from iirp.guest import personal
from iirp.insider.overview import overview
from iirp.messages import UserError

router = APIRouter(prefix="/api/v1/insider")
Index = Literal["all", "sp500", "nasdaq100"]
TICKER = re.compile(r"[A-Za-z0-9][A-Za-z0-9.^=-]{0,19}")


def _query_integer(value):
    # Query strings arrive as text; Literal[int] alone does not coerce them.
    return int(value) if isinstance(value, str) and value.isdigit() else value


# Days of trades, or "today": the trades filed today (US Eastern), whatever their trade day.
Period = Annotated[Literal["today", 7, 30, 90], BeforeValidator(_query_integer)]
ClusterWindow = Annotated[Literal[7, 14, 30], BeforeValidator(_query_integer)]
ClusterPeople = Annotated[Literal[2, 3], BeforeValidator(_query_integer)]


class PriceComparison(Output):
    price: str | None = None
    estimated: bool = False
    range_low: str | None = None
    range_high: str | None = None
    current_price: str | None = None
    change_percent: str | None = None
    relation: Literal["higher", "near", "lower"] | None = None
    quote_date: str | None = None
    quote_status: str | None = None
    amount: str | None = None
    amount_estimated: bool = False
    # As-filed amount including rows with a suspect price; set only when such
    # rows exist, and never counted in any amount or total.
    reported_amount: str | None = None
    # "not_applicable": no positive price to check (option exercises, awards, $0 rows).
    # "outsized": the amount exceeds the company's market cap (``overview.size_checked``).
    price_check: Literal["ok", "mismatch", "outsized", "unchecked", "not_applicable"] = "unchecked"
    # Whole times the price differs from the market reference ("mismatch"), or the amount is of
    # the market cap ("outsized").
    mismatch_ratio: str | None = None
    # The filed security is a foreign listing (iirp.models.insider.FOREIGN_TITLE):
    # its price may be quoted differently from the US listing's current price.
    foreign_listing: bool = False


IndexName = Literal["sp500", "nasdaq100"]


class CompanyOverview(Output):
    issuer_id: str
    name: str
    ticker: str | None = None
    # The filed ticker text when SEC's code is shown in its place.
    issuer_ticker_raw: str | None = None
    # Index lists the company is on (S&P 500, Nasdaq-100; unofficial weekly lists).
    indexes: list[IndexName] = Field(default_factory=list)
    people: int
    buy_people: int
    sell_people: int
    buy_amount: str | None = None
    sell_amount: str | None = None
    net_amount: str | None = None
    amount_estimated: bool = False
    missing_price_rows: int = 0
    price_mismatch_rows: int = 0
    buy_price: PriceComparison
    sell_price: PriceComparison
    start_date: str
    end_date: str
    # Market value from the saved close ("close") or the share count times the newest trade's
    # price ("trade_price"); empty when it cannot be computed (iirp.market.company_size).
    market_cap: str | None = None
    market_cap_basis: Literal["close", "trade_price"] | None = None


class OverviewTrade(Output):
    id: str
    issuer_id: str
    name: str
    ticker: str | None = None
    issuer_ticker_raw: str | None = None
    indexes: list[IndexName] = Field(default_factory=list)
    owners: list[InsiderOwner]
    date: str
    shares: str | None = None
    amount: str | None = None
    amount_estimated: bool = False
    holding_change: str | None = None
    # The filers' open-market habit that year (iirp.insider.routine); None when not labelled.
    pattern: TradePattern | None = None
    price: PriceComparison
    # Set when a split was saved after the trade day: shares and price are in today's shares.
    split: SplitNote | None = None
    # Market value from the saved close ("close") or the share count times the newest trade's
    # price ("trade_price"); empty when it cannot be computed (iirp.market.company_size).
    market_cap: str | None = None
    market_cap_basis: Literal["close", "trade_price"] | None = None


class IndexStatus(Output):
    index_name: str
    updated_at: str | None = None
    error: str | None = None


class Indices(Output):
    indices: list[IndexStatus]


class OverviewPriceKey(Output):
    ticker: str
    date: str
    issuer_id: str


class CompanySection(Output):
    """The first rows of one list, its full count and the trades left out of its amounts."""
    total: int
    items: list[CompanyOverview]
    price_mismatch_rows: int = 0


class TradeSection(Output):
    total: int
    items: list[OverviewTrade]
    price_mismatch_rows: int = 0


CompanySort = Literal["net_buy", "net_sell", "buy", "sell", "people"]


class SizePresets(Output):
    """The value each size filter starts from when switched on (config/company-size.toml)."""
    market_cap: float
    market_cap_steps: list[float]
    price: float
    dollar_volume: float
    dollar_volume_steps: list[float]


class StatsSide(Output):
    """One side's counted amount, trades, distinct filers and companies, and the part of
    them traded under 10b5-1 plans; suspect prices count as trades, never in amounts."""
    amount: str | None = None
    trades: int
    people: int
    companies: int
    plan_amount: str | None = None
    plan_trades: int = 0
    amount_estimated: bool = False
    price_mismatch_rows: int = 0


class StatsPart(Output):
    """A sector ("unclassified": no saved sector) or an industry group ("ungrouped": the
    sector's companies without a GICS sub-industry; "sic": those whose sector is approximated
    from their SEC SIC code), with percents of each side's amount."""
    id: str
    companies: int
    buy_amount: str | None = None
    sell_amount: str | None = None
    buy_share: str | None = None
    sell_share: str | None = None


class StatsSector(StatsPart):
    # Of ``companies``, those whose sector is approximated from the SIC code (group "sic").
    sic_companies: int = 0


class StatsGroup(StatsPart):
    sector: str


class OverviewStats(Output):
    """Totals of the trades the lists are drawn from (``iirp.insider.stats``)."""
    # Trades dated start_date..end_date, or ("accepted") trades filed on end_date.
    basis: Literal["trade_date", "accepted"]
    start_date: str
    end_date: str
    # For today's filings only: the newest day any purchase or sale was filed (all filters off).
    latest_filing_day: str | None = None
    buy: StatsSide
    sell: StatsSide
    net_amount: str | None = None
    # Largest gross amount first, then "unclassified"; only groups with trades.
    sectors: list[StatsSector]
    groups: list[StatsGroup]


class InsiderOverview(Indices):
    as_of: str
    # The sector filter ("all", a sector id or "unclassified") and the sector ids it offers.
    sector: str
    sectors: list[str]
    # Only the watched companies (their issuer or filing ticker states a watched code).
    watchlist: bool = False
    cluster_buys: CompanySection
    cluster_sales: CompanySection
    large_buys: TradeSection
    large_sales: TradeSection
    executive_buys: TradeSection
    holding_increases: TradeSection
    companies: CompanySection
    company_sort: CompanySort
    # Rows per "show more" step of the company list.
    company_page_rows: int
    price_keys: list[OverviewPriceKey]
    # Symbols whose quotes this response needs, for one merged quote request,
    # and how many of them have never been quoted yet.
    quote_symbols: list[str]
    quotes_pending: int
    # Ratio from which a reported price is marked as a mismatch, e.g. "10".
    price_mismatch_ratio: str
    # Trades the size filters hid, and how many of them for want of a value.
    size_hidden: int = 0
    size_missing: int = 0
    size_presets: SizePresets
    # Missing only from a snapshot saved before totals existed.
    stats: OverviewStats | None = None


class FeedPrices(Output):
    items: dict[str, PriceComparison]
    price_mismatch_ratio: str


class ActivitySide(Output):
    """Distinct insiders, transactions and their counted amount on one side."""
    people: int
    trades: int
    amount: str | None = None


class ActivityTrader(Output):
    id: str
    name: str
    roles: list[str] = Field(default_factory=list)
    side: Literal["buy", "sell"]
    trades: int
    amount: str | None = None
    last_date: str


class InsiderActivity(Output):
    issuer_id: str
    name: str
    ticker: str | None = None
    buy: ActivitySide
    sell: ActivitySide
    net_amount: str | None = None
    last_date: str
    # 10b5-1 plan transactions among the counted ones.
    plan_trades: int
    amount_estimated: bool = False
    missing_price_rows: int = 0
    price_mismatch_rows: int = 0
    # The largest insiders by amount (at most three) and how many there are in all.
    traders: list[ActivityTrader]
    trader_count: int


class InsiderActivityOutput(Output):
    as_of: str
    days: int
    start_date: str
    end_date: str
    # Keyed by the requested code in upper case with "." read as "-"; codes
    # without any open-market purchase or sale in the window are left out.
    items: dict[str, InsiderActivity]


class SummaryOwner(Output):
    """A filer of a filing, named and with the roles stated in it."""
    id: str
    name: str
    roles: list[str] = Field(default_factory=list)


class PricedNotes(Output):
    # Some counted amount uses a price estimated from the trade day's bar.
    estimated: bool = False
    # Trades without a filed or estimated price, left out of the amount.
    missing_price_rows: int = 0


class SummarySide(PricedNotes, ActivitySide):
    """A side's insiders, trades and counted amount, with how that amount was priced."""


class FilingSide(PricedNotes):
    """One side of a filing: its trades, shares, counted amount and the average price
    weighted by shares over the counted trades."""
    side: Literal["buy", "sell"]
    trades: int
    # Any of these trades was made under a 10b5-1 plan.
    plan: bool
    shares: str | None = None
    amount: str | None = None
    average: str | None = None
    # Set when a split was saved after a trade day: shares and average are in today's shares.
    split: SplitNote | None = None


class SummaryFiling(Output):
    accession: str
    # The filing's latest trade, for its detail page.
    transaction_id: str
    # First and last trade day; equal when the filing reports a single day.
    start_date: str
    end_date: str
    owners: list[SummaryOwner]
    # Sales first; both sides when the filing reports purchases and sales.
    sides: list[FilingSide]
    # Filed by a predecessor issuer before it was replaced: that issuer.
    predecessor: bool = False
    issuer_id: str | None = None
    issuer_name: str | None = None


class InsiderSummaryOutput(Output):
    """A company's open-market purchases and sales over the last ``months``, by the
    overview's rules (``iirp.insider.summary``); local reads only."""
    issuer_id: str
    months: int
    as_of: str
    start_date: str
    end_date: str
    # Every purchase and sale of the range: the count the company page's headline gives.
    trades: int
    sell: SummarySide
    buy: SummarySide
    trade_days: int
    last_date: str | None = None
    # Percent of the counted amount traded under 10b5-1 plans.
    plan_share: str | None = None
    amount_estimated: bool = False
    missing_price_rows: int = 0
    # Trades whose price fails the check: counted as trades, left out of every amount.
    price_mismatch_rows: int = 0
    top_seller: ActivityTrader | None = None
    filing_count: int
    # The latest filings, newest first (at most ten).
    filings: list[SummaryFiling]


class SectorActivityTotals(Output):
    """Distinct companies and counted amounts of a set of companies' trades."""
    companies: int
    buy_companies: int
    sell_companies: int
    buy_amount: str | None = None
    sell_amount: str | None = None
    net_amount: str | None = None
    amount_estimated: bool = False
    missing_price_rows: int = 0
    price_mismatch_rows: int = 0


class SectorActivity(SectorActivityTotals):
    id: str
    # Companies of this sector without a GICS sub-industry, so in no industry group.
    ungrouped: int
    # Of them, those whose sector is approximated from the SIC code.
    sic_companies: int = 0


class GroupActivity(SectorActivityTotals):
    id: str
    sector: str


class SectorActivityOutput(Output):
    as_of: str
    days: int
    start_date: str
    end_date: str
    companies: int
    sectors: list[SectorActivity]
    groups: list[GroupActivity]
    # Companies without any sector: counted nowhere else.
    unclassified: SectorActivityTotals


class StockQuotesInput(BaseModel):
    symbols: list[str] = Field(min_length=1, max_length=200)
    # True when a person asked (a retry button); a page asking on its own sends false.
    manual: bool = False


class StockQuotesOutput(Output):
    requested: list[str]


class StockToday(Output):
    symbol: str
    # The quote's price in the regular session, else the close the change ends on.
    price: str | None = None
    currency: str | None = None
    today: SectorToday
    # Set when the price is a quote from before the close of its day, not the close.
    quoted_at: str | None = None
    quote_status: str
    reason: str | None = None
    fetched_at: str | None = None
    # From 20:00 Eastern before a session until its open; null at other times.
    overnight: OvernightTrade | None = None


def _known_sector(sector: str):
    from iirp.analysis.sectors import sector_ids

    if sector not in ("all", "unclassified", *sector_ids()):
        raise HTTPException(422, str(UserError("sectors.unknown", sector=sector)))


@router.get("/overview", response_model=InsiderOverview)
@guest_read
def read_overview(response: Response, index: Index = "all", days: Period = 30,
                  role: Literal["all", "executive", "director", "ten_percent"] = "all",
                  min_amount: Decimal = Query(default=Decimal(0), ge=0, le=Decimal("1e15")),
                  exclude_plans: bool = False, cluster_days: ClusterWindow = 7,
                  cluster_people: ClusterPeople = 2, exclude_cluster_plans: bool = True,
                  company_sort: CompanySort = "net_buy",
                  company_limit: int | None = Query(default=None, ge=1, le=2000),
                  sector: str = Query(default="all", max_length=64), watchlist: bool = False,
                  min_market_cap: Decimal = Query(default=Decimal(0), ge=0, le=Decimal("1e15")),
                  min_price: Decimal = Query(default=Decimal(0), ge=0, le=Decimal("1e9")),
                  min_dollar_volume: Decimal = Query(default=Decimal(0), ge=0, le=Decimal("1e15"))):
    query = locals().copy()
    query.pop("response")
    from iirp import page_snapshots
    from iirp.market.classification import Memberships

    # A guest's watchlist is their own (an anonymous guest has none); a guest's overview is
    # computed (``page_snapshots.lookup``).
    if watchlist:
        personal()
    _known_sector(sector)
    saved = page_snapshots.lookup("overview", query, response)
    if saved is not None:
        return saved
    with session() as s:
        result = overview(s, index=index, days=days, role=role, min_amount=min_amount,
                          exclude_plans=exclude_plans, cluster_days=cluster_days,
                          cluster_people=cluster_people, exclude_cluster_plans=exclude_cluster_plans,
                          company_sort=company_sort, company_limit=company_limit, sector=sector,
                          watchlist=watchlist, min_market_cap=min_market_cap,
                          min_price=min_price, min_dollar_volume=min_dollar_volume)
        members = Memberships(s)
        for key in ("cluster_buys", "cluster_sales", "large_buys", "large_sales", "executive_buys",
                    "holding_increases", "companies"):
            members.mark(result[key]["items"])
        return result


@router.get("/activity", response_model=InsiderActivityOutput)
@guest_read
def read_activity(tickers: str = Query(default="", max_length=4000),
                  days: int = Query(default=30, ge=1, le=90)):
    """Open-market purchases and sales of up to 200 codes over the last ``days``
    calendar days, by the overview's rules; local reads only."""
    from iirp.insider.activity import MAX_TICKERS, activity

    codes = list(dict.fromkeys(filter(None, (value.strip() for value in tickers.split(",")))))
    if len(codes) > MAX_TICKERS or any(not TICKER.fullmatch(code) for code in codes):
        raise HTTPException(422, str(UserError("insider.activity_tickers_invalid", limit=MAX_TICKERS)))
    with session() as s:
        return activity(s, codes, days=days)


@router.get("/sectors", response_model=SectorActivityOutput)
@guest_read
def read_sector_activity(days: int = Query(default=30, ge=1, le=90)):
    """Open-market purchases and sales by each company's saved sector and industry
    group, by the overview's rules; local reads only."""
    from iirp.insider.activity import sector_activity

    with session() as s:
        return sector_activity(s, days=days)


@router.get("/indices", response_model=Indices)
@guest_read
def read_indices():
    from iirp.insider.overview import index_status
    with session() as s:
        return {"indices": index_status(s)}


@router.get("/feed-prices", response_model=FeedPrices)
@guest_read
def read_feed_prices(revisions: str = Query(default="", max_length=8000)):
    from iirp.insider.prices import feed_prices
    ids = list(dict.fromkeys(filter(None, revisions.split(","))))
    if len(ids) > 200 or any(len(value) > 36 for value in ids):
        raise HTTPException(422, str(UserError("insider.window_items_invalid")))
    with session() as s:
        return feed_prices(s, ids)


@router.post("/quotes", status_code=202, response_model=StockQuotesOutput)
@guest_request("quotes")
def request_quotes(body: StockQuotesInput):
    from iirp.market.stock_quotes import request_stock_quotes
    try:
        with session() as s, s.begin():
            request_stock_quotes(s, body.symbols, manual=body.manual, overnight=True)
        return {"requested": sorted(set(body.symbols))}
    except UserError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/quotes/{symbol}", response_model=StockToday)
@guest_read
def read_quote(symbol: str):
    """A stock's saved price and today's change for its header (local read only).

    New quotes come from the shared request, POST /api/v1/insider/quotes."""
    from iirp.analysis.sectors import stock_today
    from iirp.market.stock_quotes import overnight_views
    from iirp.models import now

    try:
        with session() as s:
            stamp = now()
            today = stock_today(s, symbol, stamp)
            code = today["symbol"]
            return {**today, "overnight": overnight_views(s, [code], stamp)[code]}
    except UserError as exc:
        raise HTTPException(422, str(exc)) from exc
