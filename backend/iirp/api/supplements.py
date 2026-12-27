"""Supplements: gaps in the downloaded data filled from checked AI answers.

Prompt templates, imports and the use setting are shared by every kind
(``/api/v1/supplements/{kind}/…``); the dividends and index_dates routes are each kind's
own. Only local data is read: nothing is fetched and no job is queued.
"""
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from iirp.access import owner_only
from iirp.db import session
from iirp.supplement import choice, dividends, gaps, imports, index_dates, kinds, prompts

router = APIRouter(prefix="/api/v1/supplements", tags=["supplements"])

Language = Literal["zh", "en"]
GapStatus = Literal["suspected_missing", "possible_suspension", "supplemented", "confirmed_none"]
RowState = Literal["used", "covered_by_yahoo", "not_a_session", "disabled"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _call(function, *args, write=False):
    try:
        if write:
            with session() as s, s.begin():
                return function(s, *args)
        with session() as s:
            return function(s, *args)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _codes(symbols):
    return symbols.split(",") if symbols else None


class SupplementPromptInput(Strict):
    text: str = Field(min_length=1, max_length=prompts.MAX_TEXT)


class SupplementPromptOutput(BaseModel):
    kind: str
    language: Language
    text: str
    is_default: bool
    default_text: str
    default_changed: bool = Field(description="The built-in default changed after this was saved")
    updated_at: str | None


class SupplementImportOutput(BaseModel):
    id: str
    kind: str
    language: str
    created_at: datetime
    counts: dict[str, int] = Field(description="Previewed items per status when it was saved")
    rows: dict[str, int] = Field(description="Rows it still holds, per table")


class SupplementSettingInput(Strict):
    used: bool


class SupplementSettingOutput(BaseModel):
    kind: str
    used: bool = Field(description="Whether calculations read this kind's saved rows")


def _prompt(function, kind, *args):
    try:
        return function(kind, *args)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/{kind}/prompt", response_model=SupplementPromptOutput)
@owner_only
def prompt(kind: str, language: Language = "zh"):
    return _prompt(prompts.get_prompt, kind, language)


@router.put("/{kind}/prompt", response_model=SupplementPromptOutput)
def save_prompt(kind: str, body: SupplementPromptInput, language: Language = "zh"):
    return _prompt(prompts.save_prompt, kind, language, body.text)


@router.delete("/{kind}/prompt", response_model=SupplementPromptOutput)
def reset_prompt(kind: str, language: Language = "zh"):
    return _prompt(prompts.reset_prompt, kind, language)


@router.get("/{kind}/imports", response_model=list[SupplementImportOutput])
@owner_only
def import_list(kind: str):
    return _call(imports.list_imports, kind)


@router.delete("/{kind}/imports/{import_id}", response_model=SupplementImportOutput)
def delete_import(kind: str, import_id: str):
    """Delete a saved paste and every row it saved."""
    return _call(imports.delete_import, kind, import_id, write=True)


def _setting(s, kind, value=None):
    kinds.kind(kind)
    if value is not None:
        kinds.set_used(s, kind, value)
    return {"kind": kind, "used": kinds.used(s, kind)}


@router.get("/{kind}/setting", response_model=SupplementSettingOutput)
@owner_only
def setting(kind: str):
    return _call(_setting, kind)


@router.put("/{kind}/setting", response_model=SupplementSettingOutput)
def save_setting(kind: str, body: SupplementSettingInput):
    return _call(_setting, kind, body.used, write=True)


class DividendGap(BaseModel):
    id: str = Field(description="Code and earlier ex-date, as chosen for the prompt")
    symbol: str
    name: str
    active: bool
    after: date
    after_amount: float = Field(description="Split-adjusted, as saved from Yahoo")
    before: date
    before_amount: float
    cadence_days: float = Field(description="Median of the 3-4 intervals before the gap")
    missing: int
    expected: list[date]
    resumed: bool = Field(description="The next payment is at least 95% of the one before")
    supplemented: int = Field(description="Supplement rows counted inside the gap")
    status: GapStatus


class DividendGapCounts(BaseModel):
    gaps: int
    missing: int
    symbols: int


class DividendGapSummary(DividendGapCounts):
    by_status: dict[GapStatus, DividendGapCounts]


class DividendGapFilter(BaseModel):
    symbols: list[str] = Field(description="The asked codes in their compared form, once each")
    without_gaps: list[str] = Field(description="Asked codes with no gap listed")


class DividendGapsOutput(BaseModel):
    summary: DividendGapSummary
    gaps: list[DividendGap]
    filter: DividendGapFilter | None = Field(description="Set when codes were asked for")


@router.get("/dividends/gaps", response_model=DividendGapsOutput)
@owner_only
def dividend_gaps(symbols: str | None = Query(None, max_length=4000)):
    """Saved Yahoo dividends that skip payments their own rhythm expects, all years.

    ``symbols`` (comma separated, compared upper case with "." read as "-") keeps only
    those codes' gaps; the summary then counts only them.
    """
    return _call(gaps.report, _codes(symbols))


class PromptChoiceInput(Strict):
    """What decides the ticks of a list, not the ticked items: the request stays small
    however many are ticked (see ``iirp.supplement.choice``)."""
    language: Language = "zh"
    base: Literal[choice.BASES] = Field(
        "open", description="open: the kind's open status ticked, as the list opens; all; none")
    flipped: list[str] = Field(
        [], description=f"Ids ticked otherwise than by base, at most {choice.MAX_FLIPPED}")
    batch: int = Field(1, ge=1, le=100_000, description="From 1; past the last, the last")
    symbols: str | None = Field(None, max_length=4000, description="As the list's link gives them")


class DividendPromptFillInput(PromptChoiceInput):
    statuses: list[GapStatus] = Field(min_length=1, description="The statuses the list shows")


class PromptBatch(BaseModel):
    batch: int = Field(description="This prompt's batch, from 1")
    batches: int
    batch_size: int = Field(description="The most items one prompt names")
    chosen: int = Field(description="Ticked items over every batch")


class DividendPromptFillOutput(PromptBatch):
    language: Language
    text: str
    gaps: int = Field(description="Gaps this batch names")
    missing: int
    symbols: int = Field(description="Codes among this batch's gaps")
    placeholder_missing: bool = Field(description="The template has no {{gaps}} to fill")


@router.post("/dividends/prompt/filled", response_model=DividendPromptFillOutput)
def dividend_prompt(body: DividendPromptFillInput):
    """The dividends template filled with one batch of the ticked gaps: codes, names and
    ranges. The gaps are listed as ``gaps`` lists them for ``symbols``."""
    return _call(dividends.filled_prompt, body.language,
                 {**body.model_dump(exclude={"language"}), "symbols": _codes(body.symbols)})


class DividendPasteInput(Strict):
    text: str = Field(max_length=dividends.MAX_TEXT)


class DividendSaveInput(DividendPasteInput):
    language: Language = "zh"


class SupplementIssue(BaseModel):
    index: int | None = None
    field: str | None
    message: str


class YahooDividend(BaseModel):
    date: date
    amount: float


class DividendPreviewItem(BaseModel):
    index: int
    status: Literal["new", "same", "conflict", "rejected"]
    ticker: str | None = None
    symbol: str | None = None
    ex_date: date | None = None
    amount: float | None = Field(None, description="Per share at the time, as pasted")
    currency: str | None = None
    pay_date: date | None = None
    kind: Literal["regular", "special"] | None = None
    source: str | None = None
    url: str | None = None
    uncertain: bool = False
    note: str | None = None
    adjusted_amount: float | None = Field(None, description="Divided by the later splits")
    split_factor: float | None = None
    yahoo_amount: float | None = Field(None, description="Yahoo's on the same day")
    yahoo_nearby: list[YahooDividend] = Field([], description="Yahoo's within 5 sessions")
    close: float | None = None
    in_gap: bool | None = None
    conflict: str | None = None
    replaces: str | None = Field(None, description="The saved row a save would replace")
    issues: list[SupplementIssue]
    warnings: list[SupplementIssue]


class DividendPreviewNone(BaseModel):
    index: int
    status: Literal["accepted", "rejected"]
    ticker: str | None = None
    symbol: str | None = None
    from_: date | None = Field(None, alias="from")
    to: date | None = None
    source: str | None = None
    url: str | None = None
    note: str | None = None
    issues: list[SupplementIssue]

    model_config = ConfigDict(populate_by_name=True)


class DividendPreviewCounts(BaseModel):
    new: int
    same: int
    conflict: int
    rejected: int
    none: int


class DividendPreviewOutput(BaseModel):
    valid: bool = Field(description="False when the whole document could not be read")
    errors: list[SupplementIssue]
    warnings: list[SupplementIssue]
    counts: DividendPreviewCounts
    items: list[DividendPreviewItem]
    none: list[DividendPreviewNone]


@router.post("/dividends/validate", response_model=DividendPreviewOutput)
def dividend_validate(body: DividendPasteInput):
    """Check a pasted answer against Yahoo's dividends; nothing is saved."""
    return _call(dividends.preview, body.text)


class DividendSavedOutput(BaseModel):
    import_: SupplementImportOutput = Field(alias="import")
    saved: int
    replaced: int
    none: int

    model_config = ConfigDict(populate_by_name=True)


@router.post("/dividends/imports", response_model=DividendSavedOutput, status_code=201)
def dividend_save(body: DividendSaveInput):
    """Save the new dividends and none ranges of a paste as one import."""
    return _call(dividends.save, body.text, body.language, write=True)


class DividendSupplementRow(BaseModel):
    id: str
    import_id: str
    symbol: str
    ex_date: date
    amount: float = Field(description="Per share at the time")
    adjusted_amount: float | None = Field(description="Divided by the later splits")
    currency: str
    pay_date: date | None
    kind: Literal["regular", "special"]
    source: str
    url: str
    uncertain: bool
    note: str | None
    enabled: bool
    created_at: datetime
    state: RowState


class DividendSupplementRows(BaseModel):
    used: bool
    rows: list[DividendSupplementRow]
    counts: dict[RowState, int]


@router.get("/dividends/rows", response_model=DividendSupplementRows)
@owner_only
def dividend_rows(symbol: str | None = None):
    return _call(dividends.saved_rows, symbol)


class DividendRowInput(Strict):
    enabled: bool


class DividendRowChanged(BaseModel):
    id: str
    enabled: bool | None = None
    deleted: bool = False


@router.patch("/dividends/rows/{row_id}", response_model=DividendRowChanged)
def dividend_row(row_id: str, body: DividendRowInput):
    return _call(dividends.set_row_enabled, row_id, body.enabled, write=True)


@router.delete("/dividends/rows/{row_id}", response_model=DividendRowChanged)
def dividend_row_delete(row_id: str):
    return _call(dividends.delete_row, row_id, write=True)


IndexName = Literal["sp500", "nasdaq100"]
IndexAction = Literal["add", "remove"]
IndexDateKind = Literal["effective", "observed"]
IndexSession = Literal["pre", "intraday", "post", "unknown"]
IndexChangeStatus = Literal["missing", "filled"]
IndexRowState = Literal["used", "disabled", "no_change"]


class IndexChange(BaseModel):
    id: str = Field(description="Membership interval id and action, as chosen for the prompt")
    membership_id: str
    index_name: IndexName
    ticker: str
    action: IndexAction
    list_date: date = Field(description="joined_on for an addition, removed_on for a removal")
    list_date_kind: IndexDateKind = Field(
        description="effective: the dataset's effective day; observed: the day a saved weekly "
                    "list showed it, up to a week after it took effect")
    year: int
    name: str | None
    status: IndexChangeStatus
    announced_on: date | None = Field(description="The saved announcement day")
    saved_id: str | None


class IndexChangeCounts(BaseModel):
    changes: int
    symbols: int


class IndexChangeSummary(IndexChangeCounts):
    by_status: dict[IndexChangeStatus, IndexChangeCounts]


class IndexChangesOutput(BaseModel):
    summary: IndexChangeSummary
    gaps: list[IndexChange]
    years: list[int] = Field(description="Years with any change, whatever the filters")
    filter: DividendGapFilter | None = Field(description="Set when codes were asked for")


@router.get("/index_dates/gaps", response_model=IndexChangesOutput)
@owner_only
def index_changes(index: IndexName | None = None, action: IndexAction | None = None,
                  year: int | None = Query(None, ge=1900, le=2200),
                  symbols: str | None = Query(None, max_length=4000)):
    """Every index addition and removal of the saved membership, with or without a saved
    announcement day, all years.

    ``symbols`` (comma separated, compared upper case with "." read as "-") keeps only those
    tickers; the summary counts only the changes listed.
    """
    return _call(index_dates.report, index, action, year, _codes(symbols))


class IndexPromptFillInput(PromptChoiceInput):
    statuses: list[IndexChangeStatus] = Field(min_length=1,
                                              description="The statuses the list shows")
    index: IndexName | None = None
    action: IndexAction | None = None
    year: int | None = Field(None, ge=1900, le=2200)


class IndexPromptFillOutput(PromptBatch):
    language: Language
    text: str
    gaps: int = Field(description="Changes this batch names")
    symbols: int = Field(description="Tickers among this batch's changes")
    placeholder_missing: bool = Field(description="The template has no {{gaps}} to fill")


@router.post("/index_dates/prompt/filled", response_model=IndexPromptFillOutput)
def index_prompt(body: IndexPromptFillInput):
    """The index dates template filled with one batch of the ticked changes and their list
    dates. The changes are listed as ``gaps`` lists them for the same filters."""
    return _call(index_dates.filled_prompt, body.language,
                 {**body.model_dump(exclude={"language"}), "symbols": _codes(body.symbols)})


class IndexPreviewItem(BaseModel):
    index: int
    status: Literal["new", "same", "conflict", "rejected"]
    index_name: IndexName | None = None
    ticker: str | None = None
    symbol: str | None = None
    name: str | None = None
    action: IndexAction | None = None
    announced_on: date | None = None
    announced_session: IndexSession | None = None
    effective_on: date | None = Field(None, description="As the source gives it")
    source: str | None = None
    url: str | None = None
    uncertain: bool = False
    note: str | None = None
    change_id: str | None = None
    membership_id: str | None = None
    list_date: date | None = Field(None, description="The matched change's date")
    list_date_kind: IndexDateKind | None = None
    saved_announced_on: date | None = None
    conflict: str | None = None
    replaces: str | None = Field(None, description="The saved row a save would replace")
    issues: list[SupplementIssue]
    warnings: list[SupplementIssue]


class IndexPreviewCounts(BaseModel):
    new: int
    same: int
    conflict: int
    rejected: int


class IndexPreviewOutput(BaseModel):
    valid: bool = Field(description="False when the whole document could not be read")
    errors: list[SupplementIssue]
    warnings: list[SupplementIssue]
    counts: IndexPreviewCounts
    items: list[IndexPreviewItem]


@router.post("/index_dates/validate", response_model=IndexPreviewOutput)
def index_validate(body: DividendPasteInput):
    """Match a pasted answer to the saved membership changes; nothing is saved."""
    return _call(index_dates.preview, body.text)


class IndexSavedOutput(BaseModel):
    import_: SupplementImportOutput = Field(alias="import")
    saved: int
    replaced: int

    model_config = ConfigDict(populate_by_name=True)


@router.post("/index_dates/imports", response_model=IndexSavedOutput, status_code=201)
def index_save(body: DividendSaveInput):
    """Save the new and conflicting announcement days of a paste as one import."""
    return _call(index_dates.save, body.text, body.language, write=True)


class IndexAnnouncementRow(BaseModel):
    id: str
    import_id: str
    index_name: IndexName
    ticker: str
    action: IndexAction
    membership_id: str
    list_date: date | None = Field(description="The change's date; None once it is gone")
    list_date_kind: IndexDateKind | None
    announced_on: date
    announced_session: IndexSession
    effective_on: date
    source: str
    url: str
    uncertain: bool
    note: str | None
    enabled: bool
    created_at: datetime
    state: IndexRowState


class IndexAnnouncementRows(BaseModel):
    used: bool
    rows: list[IndexAnnouncementRow]
    counts: dict[IndexRowState, int]


@router.get("/index_dates/rows", response_model=IndexAnnouncementRows)
@owner_only
def index_rows():
    return _call(index_dates.saved_rows)


@router.patch("/index_dates/rows/{row_id}", response_model=DividendRowChanged)
def index_row(row_id: str, body: DividendRowInput):
    return _call(index_dates.set_row_enabled, row_id, body.enabled, write=True)


@router.delete("/index_dates/rows/{row_id}", response_model=DividendRowChanged)
def index_row_delete(row_id: str):
    return _call(index_dates.delete_row, row_id, write=True)
