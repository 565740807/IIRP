"""Earnings and custom events: prompt templates, pasted JSON, saved sets, analyses."""

from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from iirp.access import (
    guest_post_read,
    guest_read,
    guest_request,
    guest_sandbox,
    owner_only,
)
from iirp.analysis.distributions import DistributionStatistics
from iirp.analysis.sector_benchmarks import SectorReference, validate_sector_benchmark
from iirp.api.schemas import ProvisionalToday, ResearchFreshness, TickerComparison, TickerProgress
from iirp.events import prompts as event_prompts
from iirp.events import service as event_service

router = APIRouter(prefix="/api/v1/events", tags=["event research"])

Kind = Literal["earnings", "custom"]
PromptKind = Literal["earnings", "earnings_context", "custom"]
Language = Literal["zh", "en"]
Session = Literal["before_open", "during", "after_close", "unknown"]
Category = Literal["company", "earnings", "industry", "market", "macro", "policy", "geopolitical", "other"]
Guidance = Literal["raised", "maintained", "lowered", "none"]
ContextDays = Field(None, ge=0, le=366, description="Days around the event date that context should fall within")


class EventStrict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("sector_benchmark", check_fields=False)
    @classmethod
    def validate_sector(cls, value):
        return validate_sector_benchmark(value)


class EventPromptInput(EventStrict):
    text: str = Field(min_length=1, max_length=event_prompts.MAX_TEXT)


class EventPromptOutput(BaseModel):
    kind: PromptKind
    language: Language
    text: str
    is_default: bool
    default_text: str
    default_changed: bool = Field(False, description="The built-in default changed after this template was saved")
    updated_at: str | None


class EventContextDefaults(BaseModel):
    before_days: int
    after_days: int
    presets: list[list[int]] = Field(description="[days before, days after] pairs offered on the page")
    max_days: int


class EventDefaultsOutput(BaseModel):
    window_sessions: dict[str, int]
    min: int
    max: int
    presets: list[int]
    benchmark: str
    context: EventContextDefaults


class EventValidateInput(EventStrict):
    kind: Kind
    text: str = Field(max_length=512 * 1024)
    context_before_days: int | None = ContextDays
    context_after_days: int | None = ContextDays


class EventInputIssue(BaseModel):
    index: int | None = Field(description="1-based position in events; null for the whole document")
    field: str | None
    message: str


class EventEarnings(BaseModel):
    """Actual and expected figures as the AI reported them (unverified)."""
    eps_actual: float | None = Field(None, description="USD per share")
    eps_estimate: float | None = None
    revenue_actual: float | None = Field(None, description="USD millions")
    revenue_estimate: float | None = None
    guidance: Guidance | None = None


class EventContextItem(BaseModel):
    """A dated item that may have moved the stock around the event (AI-compiled, unverified)."""
    date: str
    category: Category
    title: str
    summary: str | None = None
    source: str | None = None
    url: str | None = Field(None, description="http or https link")
    major: bool | None = Field(None, description="Moved the whole market")


class EventDateCheck(BaseModel):
    status: Literal["unchecked", "missing", "match", "near", "review"]
    reasons: list[Literal["date", "session", "session_unknown"]]
    sessions_apart: int | None = None
    sec_date: str | None = None
    sec_session: Session | None = None
    sec_announced_at: str | None = None
    sec_url: str | None = None


class EventSourceTiming(BaseModel):
    session: Session
    announced_at: str


class EventItem(BaseModel):
    source_timing: EventSourceTiming | None = Field(None, description="Read-only comparison with the local filing header, recovered by accession")
    source_keys: list[str] = Field(default_factory=list, description="Original provider identities shared by merged rows; not editable event data")
    date_check: EventDateCheck | None = None
    header_status: Literal["pending", "verified", "review", "failed", "waiting", "unchecked"] | None = None
    timing_pending: bool = False
    date_pending: bool = False
    dropped_duplicate: bool | None = Field(
        None, description="Uncertain row with no market release left out by default:"
        " its fiscal quarter has exactly one certain row")
    source_warning: str | None = None
    announced_at: str | None = None
    date_source: str | None = None
    source_url: str | None = None
    accession: str | None = None
    yahoo_fetched_at: str | None = None
    eps_surprise: float | None = None
    ticker: str
    date: str
    session: Session
    name: str
    fiscal_year: int | None = None
    fiscal_quarter: int | None = None
    uncertain: bool | None = None
    note: str | None = None
    earnings: EventEarnings | None = None
    context: list[EventContextItem] | None = None
    reaction_date: str | None = Field(None, description="Reaction day R; null outside the exchange calendar")


class EventValidateOutput(BaseModel):
    valid: bool
    errors: list[EventInputIssue]
    warnings: list[EventInputIssue] = Field(description="Do not block saving")
    events: list[EventItem]
    tickers: list[str]


class EventSetInput(EventStrict):
    language: Language = "en"
    kind: Kind
    text: str = Field(max_length=512 * 1024)
    title: str | None = Field(None, max_length=200)
    request_id: str | None = Field(None, min_length=1, max_length=100)
    analyze: bool = False
    sector_benchmark: str | None = "auto"
    n: int | None = None
    benchmark: str | None = Field(event_service.DEFAULT_BENCHMARK, max_length=20,
                                  description="^GSPC, ^IXIC or an ETF; null for no comparison")


class EventSetUpdate(EventStrict):
    language: Language = "en"
    title: str | None = Field(None, max_length=200)
    text: str | None = Field(None, max_length=512 * 1024)


class EventAnalysisReference(BaseModel):
    id: str
    created_at: str
    n: int | None
    status: str


class EventSetSummary(BaseModel):
    id: str
    kind: Kind
    title: str
    event_count: int
    tickers: list[str]
    first_date: str | None
    last_date: str | None
    created_at: str
    updated_at: str


class EventSetOutput(EventSetSummary):
    events: list[EventItem]
    analyses: list[EventAnalysisReference]


class EventSetsOutput(BaseModel):
    items: list[EventSetSummary]


class EventDeleted(BaseModel):
    deleted: str


class EventAnalysisInput(EventStrict):
    sector_benchmark: str | None = "auto"
    request_id: str = Field(min_length=1, max_length=128)
    n: int | None = None
    benchmark: str | None = Field(event_service.DEFAULT_BENCHMARK, max_length=20)


class EventVariantInput(EventStrict):
    """Another n and/or benchmark for the same frozen events; omitted fields keep theirs."""
    request_id: str = Field(min_length=1, max_length=128)
    n: int | None = None
    sector_benchmark: str | None = None
    benchmark: str | None = Field(None, max_length=20)


class EventAnalysisCreated(BaseModel):
    analysis_id: str
    batch_id: str
    reused: bool


class EventSetCreated(BaseModel):
    set: EventSetOutput
    analysis: EventAnalysisCreated | None = None


class EventWindow(BaseModel):
    value: str | None = Field(description="Decimal ratio, e.g. -0.0123; null when pending or missing")
    start_date: str
    end_date: str
    # provisional: ends on today's unfinished session; shown, never counted.
    status: Literal["ok", "pending", "missing_price", "provisional"]
    benchmark: str | None = Field(None, description="The benchmark's change over the same dates")
    excess: str | None = Field(None, description="value - benchmark")
    sector: str | None = None
    sector_excess: str | None = None


class EventReactionCandle(BaseModel):
    """The reaction day relative to C(R-1): open is the gap, close the reaction."""
    open: str | None
    high: str | None
    low: str | None
    close: str
    provisional: bool = False


class EventPathPoint(BaseModel):
    sector: str | None = None
    offset: int
    date: str
    value: str | None = Field(description="C(t)/C(R-1) - 1")
    benchmark: str | None
    # Today's unfinished session: shown, never counted.
    provisional: bool = False


class EventCandle(BaseModel):
    offset: int
    date: str
    open: str | None
    high: str | None
    low: str | None
    close: str | None
    provisional: bool = False


class EventExpectations(BaseModel):
    """Derived from the AI's figures: surprise = (actual - estimate) / |estimate|."""
    eps_surprise: str | None
    revenue_surprise: str | None
    surprise_group: Literal["beat", "inline", "miss", "no_data"]
    guidance_group: Literal["raised", "maintained", "lowered", "none", "no_data"]


class EventMacroWindow(BaseModel):
    start: str = Field(description="Session R minus the configured sessions")
    end: str
    sessions: int


class PublicationDay(EventCandle):
    volume: str | None
    value: str | None
    gap: str | None
    intraday: str | None


class PublicationWindow(BaseModel):
    zero_date: str
    shifted: bool
    days: list[PublicationDay]


class DailyStatistics(BaseModel):
    offset: int
    median: str | None
    up: int
    n: int


class DailyView(BaseModel):
    n: int
    summary: list[DailyStatistics]


class EventRow(BaseModel):
    date_source: str | None = None
    date_check: EventDateCheck | None = None
    announced_at: str | None = None
    publication: PublicationWindow | None = None
    id: str
    ranks: dict[str, int]
    uncertain: bool
    earnings: EventEarnings | None
    context: list[EventContextItem] = Field(description="AI-compiled, unverified")
    context_candles: list[EventCandle] | None = Field(
        description="Daily candles over R-1-n..R+n and every context date; null without context")
    macro_window: EventMacroWindow | None = Field(description="Null in results made before background existed")
    expectations: EventExpectations
    macro_events: list[EventContextItem] = Field(description="Major macro, policy or geopolitical context near R")
    ticker: str
    date: str
    session: Session
    name: str
    note: str | None
    fiscal_year: int | None
    fiscal_quarter: int | None
    reaction_date: str
    baseline_date: str
    windows: dict[str, EventWindow]
    reaction_candle: EventReactionCandle | None
    path: list[EventPathPoint]
    candles: list[EventCandle]
    notes: list[str]


class EventStatistics(DistributionStatistics):
    benchmark_excess_box: DistributionStatistics = Field(default_factory=lambda: DistributionStatistics(n=0))
    sector_excess_box: DistributionStatistics = Field(default_factory=lambda: DistributionStatistics(n=0))
    sector_box: DistributionStatistics = Field(default_factory=lambda: DistributionStatistics(n=0))
    sector_paired_n: int = 0
    sector_beat: int = 0
    sector_beat_ratio: str | None = None
    sector_median: str | None = None
    sector_median_excess: str | None = None
    sector_mean_excess: str | None = None
    benchmark_box: DistributionStatistics
    n: int
    median: str | None = None
    q25: str | None = None
    q75: str | None = None
    mean: str | None = None
    min: str | None = None
    max: str | None = None
    up: int
    flat: int
    up_low: str | None = Field(None, description="Wilson 95% interval of the up share")
    up_high: str | None = None
    coin_flip: bool | None = Field(None, description="The interval contains one half")
    abs_median: str | None = Field(None, description="Median of the absolute changes")
    paired_n: int = 0
    beat: int = Field(0, description="Events whose change exceeded the benchmark's")
    median_excess: str | None = None
    mean_excess: str | None = None
    benchmark_median: str | None = None


class EventPathStatistics(BaseModel):
    sector_median: str | None = None
    offset: int
    n: int
    median: str | None
    q25: str | None
    q75: str | None
    benchmark_median: str | None


class EventBenchmark(BaseModel):
    symbol: str
    status: str


class EventGroup(BaseModel):
    key: str
    event_count: int
    summary: dict[str, EventStatistics]


class EventGroups(BaseModel):
    inline_threshold: str = Field(description="|EPS surprise| below this is in line")
    surprise: list[EventGroup]
    guidance: list[EventGroup]


class EventQuarterSummary(BaseModel):
    ranks: dict[str, int] = Field(default_factory=dict)
    fiscal_quarter: int
    event_count: int
    summary: dict[str, EventStatistics]


class EventTickerResult(BaseModel):
    daily: DailyView | None = None
    sector: SectorReference | None = None
    sector_comparison_included: bool = False
    kind: Literal["event_windows"]
    event_kind: Kind
    symbol: str
    n: int
    cutoff_date: str
    calendar: str
    calculation_version: str
    price_fetched_at: str | None
    benchmark: EventBenchmark | None
    event_count: int
    summary: dict[str, EventStatistics] = Field(description="before, reaction, gap and after windows")
    path: list[EventPathStatistics]
    quarters: list[EventQuarterSummary] | None = None
    groups: EventGroups | None = Field(None, description="Earnings by EPS surprise and by guidance")
    macro_excluded: int = Field(description="Events left out for major macro context near R")
    macro_sessions: int
    rows: list[EventRow]


class EventTickerView(BaseModel):
    symbol: str
    status: str
    wait_reason: str | None
    price_start: str | None
    price_end: str | None
    expires_at: str | None
    result: EventTickerResult | None


class EventAnalysisOutput(BaseModel):
    sector_benchmark: str | None = None
    comparison: TickerComparison
    macro_excluded: int
    filtered_event_count: int
    id: str
    batch_id: str
    status: str
    title: str
    event_kind: Kind
    event_set_id: str | None
    n: int
    benchmark: str | None
    cutoff_date: str
    event_count: int
    date_sources: dict[str, int] = Field(
        default_factory=dict,
        description="Earnings events per date source (such as sec or ai); empty for others",
    )
    created_at: str
    tickers: list[EventTickerView]
    progress: list[TickerProgress]
    freshness: ResearchFreshness
    today: ProvisionalToday | None = None


def _call(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/defaults", response_model=EventDefaultsOutput)
@guest_read
def defaults():
    values = event_service.window_defaults()
    return {"window_sessions": {k: values[k] for k in ("insider", "earnings", "custom")},
            "min": values["min"], "max": values["max"], "presets": event_service.PRESETS,
            "benchmark": event_service.DEFAULT_BENCHMARK, "context": event_service.context_defaults()}


@router.get("/prompts/{kind}", response_model=EventPromptOutput)
@guest_read
def prompt(kind: PromptKind, language: Language = "zh"):
    return _call(event_prompts.get_prompt, kind, language)


@router.put("/prompts/{kind}", response_model=EventPromptOutput)
def save_prompt(kind: PromptKind, body: EventPromptInput, language: Language = "zh"):
    return _call(event_prompts.save_prompt, kind, language, body.text)


@router.delete("/prompts/{kind}", response_model=EventPromptOutput)
def reset_prompt(kind: PromptKind, language: Language = "zh"):
    return _call(event_prompts.reset_prompt, kind, language)


@router.post("/validate", response_model=EventValidateOutput)
@guest_post_read("checks pasted events against the local codes and earnings dates; saves nothing")
def validate(body: EventValidateInput):
    return _call(event_service.validate, body.kind, body.text, body.context_before_days, body.context_after_days)


@router.get("/sets", response_model=EventSetsOutput)
@guest_read
def sets(kind: Kind | None = None):
    return _call(event_service.list_sets, kind)


@router.post("/sets", response_model=EventSetCreated, status_code=201)
@guest_sandbox
def create_set(body: EventSetInput):
    return _call(event_service.create_set, body.model_dump())


@router.get("/sets/{set_id}", response_model=EventSetOutput)
@guest_read
def get_set(set_id: str):
    return _call(event_service.get_set, set_id)


@router.put("/sets/{set_id}", response_model=EventSetOutput)
@guest_sandbox
def update_set(set_id: str, body: EventSetUpdate):
    return _call(event_service.update_set, set_id, body.model_dump())


@router.delete("/sets/{set_id}", response_model=EventDeleted)
@guest_sandbox
def delete_set(set_id: str):
    return _call(event_service.delete_set, set_id)


@router.post("/sets/{set_id}/analyses", response_model=EventAnalysisCreated, status_code=202)
@guest_request("event_analysis")
def create_analysis(set_id: str, body: EventAnalysisInput):
    return _call(event_service.create_analysis, set_id, body.model_dump())


@router.get("/analyses/{analysis_id}", response_model=EventAnalysisOutput)
@guest_read
def analysis(analysis_id: str, quarter: int | None = Query(None, ge=1, le=4),
             recent_years: int | None = Query(None, ge=1, le=30), session: Session | None = None,
             direction: Literal["up", "down"] | None = None, exclude_macro: bool = False,
             daily_n: int = Query(5, ge=3, le=10)):
    return _call(event_service.get_analysis, analysis_id, quarter=quarter, recent_years=recent_years,
                 session=session, direction=direction, exclude_macro=exclude_macro, daily_n=daily_n)


@router.post("/analyses/{analysis_id}/today", response_model=EventAnalysisOutput)
@guest_post_read("a saved event analysis with today's provisional bar; saves no research")
def analysis_today(analysis_id: str, quarter: int | None = Query(None, ge=1, le=4),
                   recent_years: int | None = Query(None, ge=1, le=30),
                   session: Session | None = None, direction: Literal["up", "down"] | None = None,
                   exclude_macro: bool = False, daily_n: int = Query(5, ge=3, le=10)):
    """The analysis with today's session as a provisional bar where a window reaches it; asks for
    due quotes, saves nothing."""
    return _call(event_service.today_analysis, analysis_id, quarter=quarter,
                 recent_years=recent_years, session=session, direction=direction,
                 exclude_macro=exclude_macro, daily_n=daily_n)


@router.post("/analyses/{analysis_id}/refresh", response_model=EventAnalysisOutput)
@guest_request("event_refresh")
def refresh(analysis_id: str, force: bool = False):
    return _call(event_service.refresh_analysis, analysis_id, force)


@router.post("/analyses/{analysis_id}/variant", response_model=EventAnalysisCreated, status_code=202)
@guest_request("event_variant", exclude_unset=True)
def variant(analysis_id: str, body: EventVariantInput):
    return _call(event_service.analysis_variant, analysis_id, body.model_dump(exclude_unset=True))


@router.get("/analyses/{analysis_id}/export")
@guest_read
def export(analysis_id: str, table: str = Query(default="detail", pattern="^(stats|detail)$"),
           quarter: int | None = Query(None, ge=1, le=4), recent_years: int | None = Query(None, ge=1, le=30),
           session: Session | None = None, direction: Literal["up", "down"] | None = None,
           exclude_macro: bool = False):
    content = _call(event_service.export_analysis, analysis_id, table, quarter=quarter,
                    recent_years=recent_years, session=session, direction=direction,
                    exclude_macro=exclude_macro)
    return Response(
        content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="iirp-events-{analysis_id}-{table}.csv"'},
    )


class EarningsDatesInput(EventStrict):
    symbol: str = Field(min_length=1, max_length=20)
    years: int = Field(8, ge=1, le=30)
    since: date | None = Field(None, description="Earliest date to cover; replaces years when given.")


class EarningsDatesCreated(BaseModel):
    batch_id: str


class EarningsDatesProgress(BaseModel):
    checked: int
    total: int
    failed: int
    discovering: bool
    discovery_incomplete: bool = False
    waiting_retry: bool = False
    remaining_seconds: int | None
    pending_remaining_seconds: int | None


class EarningsDatesOutput(EarningsDatesCreated):
    progress: EarningsDatesProgress
    status: str
    events: list[EventItem]
    errors: list[str]
    fetched_at: str | None


@router.post("/earnings-dates", response_model=EarningsDatesCreated, status_code=202)
def request_earnings_dates(body: EarningsDatesInput):
    from iirp.events.collection import request_dates
    return _call(request_dates, body.symbol, body.years, body.since)


@router.get("/earnings-dates/{batch_id}", response_model=EarningsDatesOutput)
@owner_only
def earnings_dates(batch_id: str):
    from iirp.events.collection import get_dates
    return _call(get_dates, batch_id)
