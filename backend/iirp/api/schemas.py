"""The single public request/response contract, exported through OpenAPI."""

import re
from datetime import date, datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from iirp.analysis.research import ResearchResult
from iirp.insider.tickers import normalized_ticker
from iirp.messages import UserError


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Output(BaseModel):
    """Response model: fields with defaults are always present in the JSON."""
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class CollectionInput(Strict):
    request_id: str = Field(min_length=1, max_length=128)
    kind: Literal[
        "market_history", "market_quotes", "sec_latest", "sec_history", "sec_filing"
    ]
    tickers: list[str] = Field(default_factory=list, max_length=20)
    historical_years: int | None = Field(default=None, ge=1)
    start_date: date | None = None
    end_date: date | None = None
    filing_url: str | None = Field(default=None, max_length=2000)
    issuer_id: str | None = None
    owner_id: str | None = None
    history_months: int | None = Field(default=None, ge=1)
    recent_count: int | None = Field(default=None, ge=1, le=500)
    date_basis: Literal["transaction", "accepted"] = "transaction"
    purpose: str = Field(default="research", max_length=64)
    intent: Literal["fetch", "fill_missing", "refresh"] = "fetch"

    @model_validator(mode="after")
    def validate_scope(self):
        self.tickers = list(dict.fromkeys(x.strip().upper() for x in self.tickers if x.strip()))
        if any(not normalized_ticker(x) or not re.fullmatch(r"[A-Z0-9^][A-Z0-9.^=\-]{0,19}", x) for x in self.tickers):
            raise UserError("input.ticker_invalid")
        if self.kind == "market_history" and not self.tickers:
            raise UserError("input.ticker_required")
        if self.kind == "sec_filing":
            from iirp.sec.parse import validate_sec_url

            if not self.filing_url:
                raise UserError("input.filing_url_required")
            validate_sec_url(self.filing_url)
            if not re.search(r"/\d{10}-\d{2}-\d{6}\.txt$", self.filing_url):
                raise UserError("input.filing_url_accession")
        elif self.filing_url:
            raise UserError("input.filing_url_unexpected")
        if bool(self.start_date) != bool(self.end_date):
            raise UserError("common.dates_together")
        if self.start_date and self.start_date > self.end_date:
            raise UserError("common.start_after_end")
        return self


class TickerReviewInput(Strict):
    text: str = Field(max_length=24000)
    limit: Literal[20, 1000] = 20


class TickerReviewItem(BaseModel):
    symbol: str
    name: str
    status: Literal["ready", "needs_prices", "unknown", "no_data", "unsupported", "invalid"]
    message: str


class TickerSuggestion(BaseModel):
    blocking: bool
    parts: str
    symbol: str
    replacement: str


class TickerReview(BaseModel):
    canonical: dict[str, str]
    items: list[TickerReviewItem]
    suggestions: list[TickerSuggestion]
    valid: bool


class AnalysisInput(Strict):
    """Monthly or interval research. Years are this year plus ``historical_years``
    complete past years; an interval end before its start crosses the year end."""
    request_id: str = Field(min_length=1, max_length=128)
    kind: Literal["monthly", "interval"] = "monthly"
    tickers: list[str] = Field(min_length=1, max_length=20)
    historical_years: int = Field(default=10, ge=1, le=30)
    # Defaults to this year (for an interval, the latest one already begun).
    current_year: int | None = Field(default=None, ge=1900, le=9998)
    start_mmdd: str = Field(default="09-20", pattern=r"^\d{2}-\d{2}$")
    end_mmdd: str = Field(default="10-15", pattern=r"^\d{2}-\d{2}$")
    # S&P 500 unless null (no comparison).
    benchmark: str | None = "^GSPC"
    sector_benchmark: str | None = "auto"

    @model_validator(mode="after")
    def validate_parameters(self):
        from iirp.analysis.benchmarks import validate_benchmark
        from iirp.analysis.sector_benchmarks import validate_sector_benchmark

        self.benchmark = validate_benchmark(self.benchmark)
        self.sector_benchmark = validate_sector_benchmark(self.sector_benchmark)
        self.tickers = list(dict.fromkeys(x.strip().upper() for x in self.tickers if x.strip()))
        if not self.tickers or any(
            not normalized_ticker(x) or not re.fullmatch(r"[A-Z0-9^][A-Z0-9.^=\-]{0,19}", x) for x in self.tickers
        ):
            raise UserError("input.ticker_enter_valid")
        for x in (self.start_mmdd, self.end_mmdd):
            date.fromisoformat("2000-" + x)
        if self.kind == "interval" and self.start_mmdd == self.end_mmdd:
            raise UserError("input.interval_empty")
        return self


class BatchAction(Strict):
    action: Literal["pause", "resume", "cancel", "retry_failed", "continue_remaining"]


class DismissedBatch(Strict):
    batch_id: str = Field(max_length=36)
    # The change the reader saw; a later change shows the batch again.
    updated_at: AwareDatetime


class BatchDismissal(Strict):
    items: list[DismissedBatch] = Field(min_length=1, max_length=100)


class BatchDismissalOutput(BaseModel):
    dismissed: int


class CoverageView(BaseModel):
    start_date: str | None = None
    end_date: str | None = None
    expected_sessions: int = 0
    available_sessions: int = 0
    valid_sessions: int = 0
    missing_dates: list[str] = Field(default_factory=list)
    status: str = "NOT_FETCHED"
    basis: str = "UNVERIFIED_PROVIDER_RECORDS"
    cache_id: str | None = None
    as_of: str | None = None
    expires_at: str | None = None
    first_valid_date: str | None = None
    last_valid_date: str | None = None
    reasons: list[str] = Field(default_factory=list)


class ScopeView(BaseModel):
    id: str
    symbol: str
    security_id: str | None = None
    status: str
    wait_reason: str | None = None
    coverage: CoverageView
    jobs_done: int = 0
    jobs_total: int = 0
    progress: dict[str, Any] = Field(default_factory=dict)


class PriceRangeView(BaseModel):
    target_start_date: str
    target_end_date: str
    collection_start_date: str
    collection_end_date: str
    completed_through: str
    historical_years: int
    basis: Literal["complete_natural_years", "research_conditions", "explicit_dates", "legacy_scope"]
    explanation: str
    buffer_explanation: str | None = None


class PriceRangeInput(Strict):
    historical_years: int | None = Field(default=None, ge=1)
    start_date: date | None = None
    end_date: date | None = None
    analysis: AnalysisInput | None = None

    @model_validator(mode="after")
    def dates(self):
        if bool(self.start_date) != bool(self.end_date):
            raise UserError("common.dates_together")
        return self


class BatchView(BaseModel):
    analysis_id: str | None = None
    id: str
    kind: str
    title: str
    status: str
    params: dict[str, Any]
    price_range: PriceRangeView | None = None
    items: list[ScopeView]
    created_at: datetime
    updated_at: datetime
    parent_id: str | None = None
    requested_action: str | None = None
    trigger: str = "manual"
    policy_key: str | None = None
    history_count: int = 1
    activity_status: str | None = None


class CollectionOutput(BaseModel):
    batch_id: str
    reused: bool
    batch: BatchView


class BatchSummary(BaseModel):
    """A task-list row: the batch with totals and its current step, without per-ticker detail.

    ``GET /batches/{batch_id}`` returns the batch with each ticker's coverage and progress.
    """
    analysis_id: str | None = None
    id: str
    kind: str
    title: str
    status: str
    activity_status: str | None = None
    params: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    parent_id: str | None = None
    requested_action: str | None = None
    trigger: str = "manual"
    policy_key: str | None = None
    history_count: int = 1
    scopes_total: int = 0
    scopes_ready: int = 0
    jobs_done: int = 0
    jobs_total: int = 0
    # The step of the first ticker with a running job (else the first ticker), as in its detail.
    stage: str | None = None
    # The first ticker's wait reason, by symbol.
    wait_reason: str | None = None
    # Removed from "needs attention" by the reader; it stays in history.
    dismissed: bool = False


class BatchesOutput(BaseModel):
    items: list[BatchSummary]
    next_cursor: str | None = None
    counts: dict[str, int] = Field(default_factory=dict)


class AnalysisItem(Output):
    symbol: str
    security_id: str
    result_id: str
    created_at: datetime | None = None
    # When the prices behind this result were fetched; it expires with them.
    data_published_at: datetime | None = None
    expires_at: datetime | None = None
    # The security is the benchmark's market itself (SPY against the S&P 500): no excess.
    tracks_benchmark: bool = False
    data: ResearchResult


class TickerProgress(Output):
    """One ticker's step: download prices → compute → done (or failed / waiting)."""
    symbol: str
    step: Literal["queued", "download", "compute", "done", "failed"]
    reason: str | None = None


class CacheSource(BaseModel):
    symbol: str
    fetched_at: str
    expires_at: str
    # Built from the local long-term daily prices rather than fetched for this research.
    local: bool = False


class ResearchFreshness(BaseModel):
    sources: list[CacheSource] = Field(default_factory=list)
    origin_id: str
    latest_id: str
    latest_completed_session: str
    research_cutoff: str | None = None
    price_fetched_at: datetime | None = None
    price_expires_at: datetime | None = None
    expired: bool = False
    # The session it stopped before (daily_update_pending) is final now: fetch again.
    superseded: bool = False
    refresh_checked_at: datetime | None = None
    note: str


class AnalysisRefreshOutput(BaseModel):
    """Command receipt shared by native and custom-event research kinds."""
    id: str
    batch_id: str
    status: str
    freshness: ResearchFreshness | None = None


class RecentAnalysisView(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    params: dict[str, Any]
    created_at: str
    status: str


class RecentAnalysesOutput(BaseModel):
    data: dict[str, Any]
    items: list[RecentAnalysisView]


class TickerComparison(BaseModel):
    count: int
    positive: int
    high: str | None
    high_ticker: str | None
    low: str | None
    low_ticker: str | None


class ProvisionalToday(BaseModel):
    """Today's session in a study as a provisional bar (``iirp.analysis.provisional``)."""
    # excluded: read without today, which could be added (completed sessions only).
    status: Literal["included", "excluded", "waiting", "unavailable", "none"]
    date: str
    # "intraday": in the session; "closing": closed, the daily bar not saved yet.
    state: Literal["intraday", "closing"] | None = None
    # The oldest quote time among the included stocks.
    quoted_at: str | None = None
    # A page keeps this view while a newer quote is on its way only until then.
    hold_until: str | None = None
    # included: a benchmark or sector quote is on its way; today's comparisons with it are
    # empty until it comes, and a page keeps its last view that had them meanwhile.
    references_pending: bool = False
    # unavailable: no_quote | incomplete | stale | gap
    reason: str | None = None
    # How often a page showing it reads it again ([today_candle] cache_seconds).
    refresh_seconds: int


class AnalysisOutput(BaseModel):
    comparisons: dict[str, TickerComparison] = Field(default_factory=dict)
    id: str
    batch_id: str
    status: str
    params: dict[str, Any]
    results: list[AnalysisItem]
    progress: list[TickerProgress] = Field(default_factory=list)
    batch: BatchView
    freshness: ResearchFreshness | None = None
    today: ProvisionalToday | None = None


class DefaultAnalysisOutput(BaseModel):
    """The research a monthly or interval page opens with; null before the first is made."""
    analysis: AnalysisOutput | None = None


class StrategyView(BaseModel):
    key: str
    enabled: bool
    version: int
    options: dict[str, Any]
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None
    # Enabled but unable to run, e.g. SEC without a real contact User-Agent.
    blocked_reason: str | None = None


class StrategyInput(Strict):
    key: Literal["sec", "market", "backup", "maintenance"]
    enabled: bool


class StrategyOutput(BaseModel):
    items: list[StrategyView]


class PreferenceInput(Strict):
    automatic_history: bool = True
    historical_years: int = Field(default=10, ge=1)
    history_months: int = Field(default=3, ge=1)
    comparison: Literal["same_progress", "complete"] = "same_progress"


class PreferenceOutput(BaseModel):
    values: PreferenceInput
    version: int


class GenericOutput(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)


class TransactionSecurityInput(Strict):
    security_id: str = Field(min_length=1, max_length=36)
    evidence: str = Field(min_length=5, max_length=2000)


class RequestIdentity(Strict):
    request_id: str = Field(min_length=1, max_length=128)


class QuoteSession(Output):
    start: str
    end: str
    timezone: str | None = None


class QuoteTrend(Output):
    """An instrument's last daily closes (up to 40) for a small line; display only."""
    # Oldest first, rounded for display; at least two.
    closes: list[str]
    start_date: str
    end_date: str


class HomeQuote(Output):
    """One strip instrument's quote as saved from its latest fetch (or, on the detail page,
    a watched or long-term kept stock's price and today's change as its company page shows).

    ``kind`` says how to show it: a ``yield`` (^TNX) is a percent whose change is
    given in basis points (``change_bp``); the others are prices or index points
    in ``unit``.

    ``freshness`` is judged at read time: ``live`` in session and on time,
    ``closed`` outside the session (``as_of`` is the last trading day),
    ``delayed`` when overdue, stale at the source or the last refresh failed
    (``reason`` says which), ``missing`` before the first fetch.
    """
    symbol: str
    name: str
    value: float | None = None
    change: float | None = None
    change_percent: float | None = None
    previous_close: str | None = None
    baseline_date: str | None = None
    as_of: str | None = None
    source_time: str | None = None
    fetched_at: str | None = None
    next_refresh_at: str | None = None
    market_open: bool | None = None
    session: QuoteSession | None = None
    status: str
    unit: str | None = None
    # ``stock``: a watched or long-term kept stock or fund on the detail page, not on the strip.
    kind: Literal["index", "yield", "currency_index", "futures", "crypto", "stock"] = "index"
    # Name for the narrow strip tile; ``name`` is the full name.
    short_name: str | None = None
    change_bp: float | None = None
    baseline: str | None = None
    freshness: Literal["live", "closed", "delayed", "missing"]
    reason: str | None = None
    # On the home strip: null when the quote was saved with fewer than two closes.
    trend: QuoteTrend | None = None


class MarketBar(Output):
    date: str
    open: str | None = None
    high: str | None = None
    low: str | None = None
    close: str | None = None


class MarketChart(Output):
    """Where the daily bars come from: ``long`` (the local long-term daily prices,
    kept and updated after each session), ``history`` (the six-month fetch, 24 hours),
    ``cache`` (a cached price range), ``quote`` (the quote's last 40 days) or none.
    ``long_series``: long-term daily prices are kept, whichever bars the chart shows."""
    source: Literal["long", "history", "cache", "quote"] | None = None
    long_series: bool = False
    start: str | None = None
    end: str | None = None
    fetched_at: str | None = None
    expires_at: str | None = None
    days: int


class MarketHistoryState(Output):
    """``missing``: the page should ask for six months; ``fetching``; ``failed`` today; ``fresh``."""
    status: Literal["fresh", "fetching", "failed", "missing"]
    reason: str | None = None


class TodayCandle(Output):
    """The provisional candle of the current session: display only, never saved or calculated with."""
    date: date
    open: str | None = None
    high: str | None = None
    low: str | None = None
    close: str
    # False when the source gave no open, high and low: only the latest price is drawn.
    complete: bool
    # ``intraday`` in the session; ``closing`` after the close until the daily update saves the bar.
    state: Literal["intraday", "closing"]
    quoted_at: datetime | None = None
    fetched_at: datetime | None = None
    previous_close: str | None = None
    change_percent: float | None = None


class MarketDetailOutput(Output):
    symbol: str
    quote: HomeQuote
    instrument: str | None = None
    delay: str | None = None
    source: str | None = None
    bars: list[MarketBar]
    chart: MarketChart
    history: MarketHistoryState
    today: TodayCandle | None = None
    issuer_id: str | None = Field(None, description="The company of a stock's code: its page "
                                  "shows the stock. Empty for an index, a fund or a future.")


class NextEarningsOutput(Output):
    """A stock's next known earnings: ``at`` and ``session`` (pre, during or post) unless only
    the day is ``expected``; all empty without a known date."""
    symbol: str
    day: date | None = None
    at: datetime | None = None
    session: Literal["pre", "during", "post"] | None = None
    expected: bool = False


class PastEarnings(Output):
    """One past earnings release: its day and time (US Eastern), the session its move counts on
    and that session's change against the close before it (a ratio; empty without both closes or
    when the release's session is not known), and the EPS figures when they are saved."""
    day: date
    at: datetime | None
    session: Literal["pre", "during", "post"] | None
    reaction_day: date | None
    change: str | None
    eps_actual: float | None
    eps_estimate: float | None
    surprise: Literal["beat", "inline", "miss"] | None = Field(
        description="The reported EPS against the estimate; empty without both.")
    source_url: str | None = Field(description="The 8-K filing, when the release has one.")


class PastEarningsOutput(Output):
    """A stock's past earnings releases, newest first, from the records already saved."""
    symbol: str
    items: list[PastEarnings]
    typical_move: str | None = Field(
        description="The median size of the moves as a ratio; empty for fewer than four.")
    moves: int = Field(description="How many of the releases have a move.")


class BrowserRefresh(Output):
    """How often an open page re-reads and asks for fresh data (config/refresh.toml)."""
    home_poll_seconds: int
    feed_poll_seconds: int
    ensure_seconds: int
    overview_poll_seconds: int


class GuestSandboxOutput(Output):
    """When the guest's saved data is removed (``iirp.guest``)."""
    expires_at: datetime


class GuestLimitsOutput(Output):
    """A guest's limits on requests for work (``iirp.guest``): ``at_once`` waiting or running,
    and each US Eastern day ``daily`` in all, ``new_tickers`` stock codes and ``sec`` SEC
    searches or fetches among them."""
    at_once: int
    daily: int
    new_tickers: int
    sec: int


class AccessOutput(Output):
    """``guest``: this process serves the guest entry (``iirp.access``). ``identity``: the
    request names a guest who may save; ``sandbox``: their saved data, null before the first
    save; ``limits``: what they may ask for; ``paused``: the owner has paused guests' saving.
    The owner's entry has none of them."""
    guest: bool
    identity: bool = False
    paused: bool = False
    sandbox: GuestSandboxOutput | None = None
    limits: GuestLimitsOutput | None = None


class GuestRequestOutput(Output):
    """A guest's request for work (``iirp.guest.requests``). ``message``: why it was refused or
    failed. ``reply``: once done, what the owner's route answers."""
    id: str
    kind: str
    status: Literal["queued", "running", "done", "refused", "failed"]
    message: dict[str, Any] | None = None
    reply: Any = None
    created_at: datetime
    finished_at: datetime | None = None


class HomeOutput(Output):
    observed_at: datetime
    market: list[HomeQuote]
    refresh: BrowserRefresh


class SecUserAgentState(Output):
    configured: bool
    status: Literal["CONFIGURED", "NEEDS_CONFIG"]
    message: str
    source: Literal["config_file", "web", "none"]


class SecContactInput(Strict):
    name: str = Field(max_length=200)
    email: str = Field(max_length=254)


class SecContactOutput(Output):
    """SEC contact for the User-Agent; ``config_file`` (deploy/.env) wins and is read-only here."""
    configured: bool
    source: Literal["config_file", "web", "none"]
    editable: bool
    name: str | None
    email: str | None


class ColorSettings(Strict):
    """Up/down colors: a preset, or ``custom`` with both colors as ``#rrggbb``."""
    preset: Literal["us", "colorblind", "asia", "custom"] = "us"
    up: str | None = Field(default=None, max_length=7)
    down: str | None = Field(default=None, max_length=7)


class MarketStripSettings(Strict):
    """Home-strip instruments to show (symbols from ``instruments``)."""
    symbols: list[str] = Field(max_length=32)


Theme = Literal["light", "dark", "system"]
Font = Literal["device", "plex", "hanken", "serif"]


class DisplayInput(Strict):
    """Sections to change; a section left out keeps its saved value."""
    colors: ColorSettings | None = None
    theme: Theme | None = None
    font: Font | None = None
    market_strip: MarketStripSettings | None = None


class StripInstrument(Output):
    symbol: str
    name: str
    kind: Literal["index", "yield", "currency_index", "futures", "crypto"]
    default: bool
    # Index futures: shown only outside the US regular session while they trade.
    off_hours_only: bool


class DisplayOutput(Output):
    """Display settings shared by every browser of this instance."""
    colors: ColorSettings
    # ``system`` follows the browser's own setting.
    theme: Theme
    # ``device`` downloads none.
    font: Font
    market_strip: MarketStripSettings
    instruments: list[StripInstrument]
    version: int


class WorkerState(Output):
    """Worker liveness from its heartbeat; online is null when the read failed."""
    online: bool | None
    last_seen: datetime | None = None
    error: str | None = None


class BackupEntry(Output):
    model_config = ConfigDict(extra="allow")
    name: str
    completed_at: str | None = None
    restore_verified_at: str | None = None
    object_count: int | None = None
    object_bytes: int | None = None
    dump_bytes: int | None = None


class StoragePath(Output):
    path: str
    logical_bytes: int | None = None
    allocated_bytes: int | None = None
    files: int | None = None


class MaintenanceRecord(Output):
    kind: str
    status: str
    created_at: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class StorageState(Output):
    """Recorded sizes (no directory walk); capacity verdicts are null when unknown."""
    model_config = ConfigDict(extra="allow")
    objects: int | None = None
    bytes: int | None = None
    evidence: int | None = None
    cache: int | None = None
    logs: int | None = None
    backups: int | None = None
    restores: int | None = None
    database: int | None = None
    database_server: int | None = None
    expiring_objects: int | None = None
    expiring_bytes: int | None = None
    analysis_cache_bytes: int | None = None
    backup_list: list[BackupEntry] = Field(default_factory=list)
    restore_list: list[dict[str, Any]] = Field(default_factory=list)
    recent_maintenance: list[MaintenanceRecord] = Field(default_factory=list)
    paths: dict[str, StoragePath] = Field(default_factory=dict)
    backup_estimated_temporary_bytes: int | None = None
    restore_estimated_temporary_bytes: int | None = None
    estimate_scope: str | None = None
    inventory_status: str | None = None
    inventory_measured_at: str | None = None
    inventory_attempted_at: str | None = None
    inventory_error: str | None = None
    inventory_age_seconds: float | None = None
    exact_status: str | None = None
    exact_measured_at: str | None = None
    exact_error: str | None = None
    exact_seconds: float | None = None
    free_bytes: int | None = None
    min_free_bytes: int | None = None
    disk_pressure: bool | None = None
    backup_capacity_sufficient: bool | None = None
    restore_capacity_sufficient: bool | None = None


class JobRetentionRun(Output):
    """The latest pass that deleted old finished automatic jobs."""
    ran_at: datetime
    deleted: int


class SecFactsState(Output):
    """The companies whose SEC company facts are kept (``iirp.sec.xbrl_fetch.summary``)."""
    covered: int
    ok: int
    new: int
    failed: int
    partial: int
    none: int = Field(description="SEC has no company facts for these.")
    overdue: int = Field(description="Not read in full for over ``overdue_days``.")
    overdue_days: int
    overdue_warn_share: float
    latest_read: datetime | None = None
    overdue_warning: bool = Field(description="Overdue companies are a health warning.")


class SystemOutput(Output):
    version: str
    mode: str
    worker: WorkerState
    migration: str
    automatic_collection_scope: str
    sec_user_agent: SecUserAgentState
    storage: StorageState
    job_retention: JobRetentionRun | None = None
    sec_facts: SecFactsState | None = None


class SearchItem(Output):
    id: str
    kind: Literal["company", "person", "security"]
    name: str
    href: str
    ticker: str | None = None
    security_id: str | None = None
    issuer_id: str | None = None
    # The other name (config/aliases.toml) that found this item, as written there.
    alias: str | None = None
    # Additional local context supplied by the source.
    detail: str | None = None


class SearchData(Output):
    message: str


class SearchOutput(Output):
    """Local matches only; searching never starts a download."""
    items: list[SearchItem]
    data: SearchData


class FreshnessInput(Strict):
    reason: Literal["open", "resume", "manual", "visible"] = "open"
    sources: list[Literal["sec", "market"]] = Field(
        default_factory=lambda: ["sec", "market"], min_length=1, max_length=2
    )
    force: bool = False
    market_visible: bool = False


class FreshnessOutput(BaseModel):
    observed_at: str | None = None
    sources: dict[str, Any]
    batch_ids: list[str] = Field(default_factory=list)
