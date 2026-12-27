import type { Schemas } from "@/lib/api-client";

/**
 * The data supplement page shows what the server judged: gap statuses, preview statuses,
 * row states and every count come from /api/v1/supplements. This module only chooses
 * which of them are shown, ticked and how each is labelled.
 */
export type Gap = Schemas["DividendGap"];
export type GapStatus = Gap["status"];
export type GapSummary = Schemas["DividendGapSummary"];
export type GapFilter = Schemas["DividendGapFilter"];
export type PreviewItem = Schemas["DividendPreviewItem"];
export type PreviewStatus = PreviewItem["status"];
export type SavedRow = Schemas["DividendSupplementRow"];
export type RowState = SavedRow["state"];
export type IndexChange = Schemas["IndexChange"];
export type ChangeStatus = IndexChange["status"];
export type IndexPreviewItem = Schemas["IndexPreviewItem"];
export type IndexRow = Schemas["IndexAnnouncementRow"];
export type IndexRowState = IndexRow["state"];

/** The kinds with their own tab; the saved view shows one of them at a time. */
export const KINDS = ["dividends", "index_dates"] as const;
export type Kind = (typeof KINDS)[number];

export function kindOf(params: URLSearchParams): Kind {
  return params.get("kind") === "index_dates" ? "index_dates" : "dividends";
}

export const GAP_STATUSES: GapStatus[] = [
  "suspected_missing", "possible_suspension", "supplemented", "confirmed_none",
];
export const CHANGE_STATUSES: ChangeStatus[] = ["missing", "filled"];
export const PREVIEW_STATUSES: PreviewStatus[] = ["new", "same", "conflict", "rejected"];
export const ROW_STATES: RowState[] = ["used", "covered_by_yahoo", "not_a_session", "disabled"];
export const INDEX_ROW_STATES: IndexRowState[] = ["used", "no_change", "disabled"];

/** Gaps still open are listed at first; supplemented and confirmed ones are folded away. */
export const DEFAULT_SHOWN: GapStatus[] = ["suspected_missing", "possible_suspension"];
/** Changes without an announcement day are listed at first; filled ones are folded away. */
export const DEFAULT_CHANGES_SHOWN: ChangeStatus[] = ["missing"];

type Choice = { id: string; status: string };

/**
 * Ticked at first: only the items of the open status, the gaps the rule calls suspected
 * omissions or the changes without an announcement day.
 */
export function defaultSelection(items: Choice[], open = "suspected_missing"): Set<string> {
  return tickedIds(items, RULE_TICKS, open);
}

export function shownGaps<T extends Choice>(items: T[], shown: readonly string[]): T[] {
  return items.filter((item) => shown.includes(item.status));
}

/**
 * What decides a list's ticks: a base (``open``: the open status, as at first; ``all``;
 * ``none``) and the ids flipped from it. The filled prompt sends these with the list's
 * filters instead of every ticked id, so its request stays small however long the list
 * is, and the server chooses the same items from them.
 */
export const BASES = ["open", "all", "none"] as const;
export type Base = (typeof BASES)[number];
export type Ticks = { base: Base; flipped: string[] };
export const RULE_TICKS: Ticks = { base: "open", flipped: [] };

const byBase = (item: Choice, base: Base, open: string) => base === "all" || (base === "open" && item.status === open);

/** The ids the ticks hold among the items. */
export function tickedIds(items: Choice[], ticks: Ticks, open: string): Set<string> {
  const flipped = new Set(ticks.flipped);
  return new Set(items.filter((item) => byBase(item, ticks.base, open) !== flipped.has(item.id)).map((item) => item.id));
}

/** The ticks holding a selection of the items: the base that flips the fewest, the current one first. */
export function ticksOf(items: Choice[], selection: ReadonlySet<string>, open: string, current: Base = "open"): Ticks {
  return [current, ...BASES.filter((base) => base !== current)]
    .map((base) => ({
      base, flipped: items.filter((item) => byBase(item, base, open) !== selection.has(item.id)).map((item) => item.id),
    }))
    .reduce((best, option) => option.flipped.length < best.flipped.length ? option : best);
}

/** The items the prompt names: ticked and shown, in the server's order. */
export function chosenGaps(items: Choice[], selection: ReadonlySet<string>, shown: readonly string[]) {
  return shownGaps(items, shown).filter((item) => selection.has(item.id)).map((item) => item.id);
}

/** One filter per gap status, each with the server's count of gaps. */
export function gapFilters(summary: GapSummary, shown: readonly GapStatus[]) {
  return GAP_STATUSES.map((status) => ({
    status, count: summary.by_status[status]?.gaps ?? 0, on: shown.includes(status),
  }));
}

/** One filter per change status, each with the server's count of changes. */
export function changeFilters(summary: Schemas["IndexChangeSummary"], shown: readonly ChangeStatus[]) {
  return CHANGE_STATUSES.map((status) => ({
    status, count: summary.by_status[status]?.changes ?? 0, on: shown.includes(status),
  }));
}

/** The index, action and year a change list is narrowed to, as the link keeps them. */
export type ChangeQuery = { index?: "sp500" | "nasdaq100"; action?: "add" | "remove"; year?: number };

export function changeQuery(params: URLSearchParams): ChangeQuery {
  const index = params.get("index");
  const action = params.get("action");
  const year = Number(params.get("year"));
  return {
    ...(index === "sp500" || index === "nasdaq100" ? { index } : {}),
    ...(action === "add" || action === "remove" ? { action } : {}),
    ...(Number.isInteger(year) && year > 0 ? { year } : {}),
  };
}

/** The codes a link asks for, as written; the server compares them in its own form. */
export function linkedSymbols(params: URLSearchParams): string | null {
  return params.get("symbols")?.trim() || null;
}

/** The same search without the codes: "show all" keeps the other parameters. */
export function withoutSymbols(params: URLSearchParams): URLSearchParams {
  const next = new URLSearchParams(params);
  next.delete("symbols");
  return next;
}

export const TAG_SYMBOLS = 4;

/** The filter tag names the first codes the server read, then an ellipsis; all on hover. */
export function symbolTag(filter: GapFilter, separator: string) {
  const first = filter.symbols.slice(0, TAG_SYMBOLS).join(separator);
  return {
    codes: filter.symbols.length > TAG_SYMBOLS ? `${first}…` : first,
    all: filter.symbols.join(separator),
    count: filter.symbols.length,
    without: filter.without_gaps.length,
  };
}

/** Preview counts in their fixed order, with the accepted none ranges last. */
export function previewCounts(counts: Schemas["DividendPreviewCounts"]) {
  return [...PREVIEW_STATUSES, "none" as const].map((status) => ({ status, count: counts[status] }));
}

/** Preview counts of a kind without none ranges, in the fixed order. */
export function statusCounts(counts: Record<PreviewStatus, number>) {
  return PREVIEW_STATUSES.map((status) => ({ status, count: counts[status] }));
}

/** Saved row counts per state; a state the server did not list has none. */
export function rowCounts<T extends string>(counts: Partial<Record<T, number>>, states: readonly T[] = ROW_STATES as T[]) {
  return states.map((state) => ({ state, count: counts[state] ?? 0 }));
}

export const gapLabel = (status: GapStatus) => `ui.supplement.gap.${status}`;
export const changeLabel = (status: ChangeStatus) => `ui.supplement.index.status.${status}`;
export const previewLabel = (status: PreviewStatus | "none") => `ui.supplement.preview.${status}`;
/** "Same" is judged against Yahoo for dividends and against the saved day for index dates. */
export const sameLabel = (kind: Kind) => kind === "index_dates" ? "ui.supplement.index.same" : previewLabel("same");
export const rowLabel = (state: RowState | IndexRowState) => `ui.supplement.state.${state}`;

/** How a status stands out (Tag's tones): the words carry it, and nothing is red or green. */
export type StatusTone = "strong" | "warn" | "neutral";

/** What will be saved stands out; a conflict is marked, and a rejection is struck through where it is drawn. */
export function previewTone(status: PreviewStatus | "none"): StatusTone {
  return status === "new" ? "strong" : status === "conflict" ? "warn" : "neutral";
}

/** What is missing is marked. */
export function gapTone(status: GapStatus | ChangeStatus): StatusTone {
  return status === "suspected_missing" || status === "missing" ? "warn" : "neutral";
}

/** The rows that count stand out. */
export function rowTone(state: RowState | IndexRowState): StatusTone {
  return state === "used" ? "strong" : "neutral";
}
