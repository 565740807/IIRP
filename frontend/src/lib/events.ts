import { requireReferences } from "@/lib/tickerReview";
import { keepAcross } from "@/lib/keepRead";
import { useMaySave } from "@/lib/access";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLink } from "@/lib/link";
import i18n from "@/i18n";
import { askedFrom, nowShownAs, stillAt } from "@/lib/askedFrom";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import {
  benchmarkName, pct, refreshOf, researchPoll, share, type Basis, type RefreshAsked,
} from "@/lib/analysis";
import { followToday, holdToday, todayPoll, type Held } from "@/lib/today";
import type { StatTileItem } from "@/components/ui/stat-tiles";

/**
 * Earnings and custom events: saved sets, analyses, and the labels and
 * the key figures of their results. Every number comes from the
 * server (iirp.analysis.event_windows); this file only formats.
 */
export type EventKind = "earnings" | "custom";
export type EventAnalysis = Schemas["EventAnalysisOutput"];
export type EventResult = Schemas["EventTickerResult"];
export type EventRow = Schemas["EventRow"];
export type EventStats = Schemas["EventStatistics"];
export type EventItem = Schemas["EventItem"];
export type EventContextItem = Schemas["EventContextItem"];
export type WindowKey = "before" | "reaction" | "gap" | "after";

export const WINDOWS: WindowKey[] = ["before", "gap", "reaction", "after"];
export const SESSIONS: EventItem["session"][] = ["before_open", "during", "after_close", "unknown"];
const ACTIVE = ["QUEUED", "RUNNING", "RETRY_WAIT", "PAUSE_REQUESTED", "CANCEL_REQUESTED", "WAITING"];

/** Rankings are produced by the server for the selected statistic and pairing. */
export function quarterRank(ranks: Record<string, number> | undefined, window: WindowKey, basis: Basis, sort?: { id: string; desc: boolean }) {
  const metric = sort?.id === "up" ? "up_ratio" : sort?.id === "excess" ? "median_excess" : sort?.id === "sector_excess" ? "sector_median_excess" : sort?.id === "median" ? basis === "absolute" ? "median" : basis === "market" ? "median_excess" : "sector_median_excess" : null;
  return metric ? ranks?.[`${window}_${metric}_${sort?.desc ? "desc" : "asc"}`] : undefined;
}

/** The analysis tab of each kind. */
export const TAB = { earnings: "earnings", custom: "events" } as const;

export const defaultsQuery = {
  queryKey: ["event-defaults"],
  queryFn: () => unwrap(client.GET("/api/v1/events/defaults")),
  staleTime: Infinity,
} as const;

/** "Before 5 sessions", "Reaction day", "Opening gap", "After 5 sessions". */
export function windowLabel(key: WindowKey, n: number) {
  return i18n.t(`ui.events.window.${key}`, { n });
}

export function windowFormula(key: WindowKey) {
  return i18n.t(`ui.events.formula.${key}`);
}

/** "After close 16:05", or that an AI gave it. */
export function publicationLabel(row: EventRow) {
  const session = [sessionLabel(row.session), row.announced_at?.slice(11, 16)].filter(Boolean).join(" ");
  return row.date_source === "ai" ? i18n.t("ui.events.dates.ai_session", { session }) : session;
}

export function sessionLabel(session: string) {
  return i18n.t(`ui.events.session.${session}`);
}

/** "R−5", "R", "R+3". */
export function offsetLabel(offset: number) {
  const label = i18n.t("ui.events.window.reaction");
  return offset === 0 ? label : `${label}${offset > 0 ? "+" : "−"}${Math.abs(offset)}`;
}

/** Earliest AI-sourced date for a ticker: an explicit 8-K check reaches back this far. */
export function earliestAiDate(rows: Pick<EventItem, "ticker" | "date" | "date_source">[], ticker: string) {
  return rows.filter((row) => row.ticker === ticker && row.date_source === "ai").map((row) => row.date).sort()[0];
}

/** FY2025 Q4 for earnings, else empty. */
export function fiscalLabel(row: { fiscal_year?: number | null; fiscal_quarter?: number | null }) {
  return row.fiscal_year ? `FY${row.fiscal_year} Q${row.fiscal_quarter}` : "";
}

/** The event name with its fiscal quarter, unless the name already gives it. */
export function eventHeading(row: Pick<EventRow, "name" | "fiscal_year" | "fiscal_quarter">) {
  const fiscal = fiscalLabel(row);
  return fiscal && !row.name.includes(fiscal) ? `${row.name} · ${fiscal}` : row.name;
}

/** Fewer events than this say so beside the answer: a rough picture, as for calendar events. */
export const FEW_EVENTS = 10;

/** The figures beside the answer; the other windows stand in their own block. */
export function eventFigures(result: EventResult, benchmark: string | null): StatTileItem[] {
  const t = i18n.t.bind(i18n);
  const { reaction } = result.summary;
  if (!reaction?.n) return [];
  const beaten = (key: string, label: string, beat: number, n: number, median: string | null | undefined): StatTileItem => ({
    key, label, value: `${beat} / ${n}`, detail: t("ui.analysis.tile.median_excess", { value: pct(median, 2) }),
    info: t("ui.events.method.benchmark"),
  });
  return [
    { key: "up", label: t("ui.events.tile.up_share"), value: share(reaction.up_ratio),
      detail: t("ui.events.tile.interval", { low: share(reaction.up_low), high: share(reaction.up_high) }),
      info: t("ui.events.method.up") },
    { key: "mean", label: t("ui.analysis.col.mean"), tone: reaction.mean, value: pct(reaction.mean, 2) },
    ...(benchmark && reaction.paired_n ? [beaten("beat", t("ui.events.tile.beat", { benchmark: benchmarkName(benchmark) }),
      reaction.beat, reaction.paired_n, reaction.median_excess)] : []),
    ...(benchmark && reaction.paired_n && result.sector?.symbol && reaction.sector_paired_n
      ? [beaten("beat_sector", t("ui.events.tile.beat_sector", { sector: result.sector.symbol }),
        reaction.sector_beat, reaction.sector_paired_n, reaction.sector_median_excess)] : []),
  ];
}

/** Explicit no-comparison remains null when reopening; legacy results default to auto. */
export function selectedSectorBenchmark(analysis: EventAnalysis): string | null {
  const results = analysis.tickers.flatMap((item) => item.result ? [item.result] : []);
  return results.length && !results.some((result) => result.sector_comparison_included) ? "auto" : analysis.sector_benchmark ?? null;
}

export function isActive(analysis: EventAnalysis | undefined) {
  if (!analysis) return false;
  return ACTIVE.includes(analysis.status) || analysis.progress.some((item) => !["done", "failed"].includes(item.step));
}

/**
 * One analysis by id: polled while it runs. Once its prices have expired
 * (24 hours) it is fetched again automatically and ``onReplaced`` moves
 * the page to the new analysis.
 */
export type EventFilters = { daily_n?: 3 | 5 | 10; quarter?: number; recent_years?: number; session?: EventItem["session"]; direction?: "up" | "down"; exclude_macro?: boolean };

const SIDES = [3, 5, 10] as const;
const DIRECTIONS = ["up", "down"] as const;
const oneOf = <T,>(values: readonly T[], value: unknown) => values.find((item) => item === value);

/** The filters of a link; a value the server would refuse counts as none, so the page still opens. */
export function eventFilters(params: URLSearchParams): EventFilters {
  const whole = (name: string, max: number) => {
    const value = params.get(name) ?? "";
    return /^\d{1,2}$/.test(value) && Number(value) >= 1 && Number(value) <= max
      ? Number(value) : undefined;
  };
  return {
    daily_n: oneOf(SIDES, Number(params.get("daily_n"))) ?? 5,
    quarter: whole("q", 4), recent_years: whole("years", MAX_YEARS),
    session: oneOf(SESSIONS, params.get("session")),
    direction: oneOf(DIRECTIONS, params.get("direction")),
    exclude_macro: params.get("macro") === "exclude" || undefined,
  };
}
export const MAX_YEARS = 30;

/** Whether the filters are the ones an answer without any has: every event, five sessions a side. */
export function unfiltered({ daily_n = 5, ...filters }: EventFilters) {
  return daily_n === 5 && Object.values(filters).every((value) => value === undefined);
}

export function useEventAnalysis(id: string | null, onReplaced: (id: string) => void, filters: EventFilters = {}) {
  const queryClient = useQueryClient();
  // A guest without an identity reads it as it is; fetching again is a save of its own.
  const saves = useMaySave();
  const queryKey = ["event-analysis", id, filters];
  const query = useQuery({
    queryKey,
    enabled: !!id,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/events/analyses/{analysis_id}", { params: { path: { analysis_id: id! }, query: filters }, signal })),
    refetchInterval: (state) => researchPoll(isActive(state.state.data), state.state.data?.freshness?.note),
    // Another analysis names itself from its answer: the last one stays whole until then.
    placeholderData: keepAcross(queryKey, 1, 2),
  });
  const replace = useRef(onReplaced);
  replace.current = onReplaced;
  const shown = useRef(filters);
  shown.current = filters;
  const request = useMutation({
    mutationFn: (asked: RefreshAsked) =>
      unwrap(client.POST("/api/v1/events/analyses/{analysis_id}/refresh",
        { params: { path: { analysis_id: asked.id }, query: { force: asked.force } } })),
    onMutate: askedFrom,
    onSuccess: (data, asked, from) => {
      // The answer is unfiltered: in place before the page moves to it when the page is too.
      if (unfiltered(shown.current))
        // read-ok: the filters now on the page, which this answer is put in place for.
        queryClient.setQueryData(["event-analysis", data.id, shown.current], data);
      if (data.id !== asked.id && stillAt(from)) {
        nowShownAs(asked.id, data.id);
        replace.current(data.id);
      }
    },
  });
  const refresh = refreshOf(request, id);
  const fresh = query.data?.freshness as { expired?: boolean; superseded?: boolean } | undefined;
  const expired = !!(fresh?.expired || fresh?.superseded) && query.data?.id === id;
  const legacy = query.data?.id === id && query.data.tickers.some((item) => item.result && !item.result.sector_comparison_included);
  const asked = useRef<string | null>(null);
  useEffect(() => {
    if (saves && (expired || legacy) && id && asked.current !== id && !request.isPending) {
      asked.current = id;
      request.mutate({ id, force: false });
    }
  }, [saves, expired, legacy, id, request]);
  return { query, refresh };
}

/**
 * The analysis with today's unfinished session as a provisional bar where an event's window
 * reaches it, while the reader includes it: read again as new quotes arrive, not saved.
 */
export function useEventAnalysisToday(
  analysis: EventAnalysis | undefined, include: boolean, filters: EventFilters,
) {
  const queryClient = useQueryClient();
  const queryKey = ["event-analysis-today", analysis?.id, filters];
  const query = useQuery({
    queryKey,
    enabled: include && !!analysis && analysis.today?.status === "excluded" && !isActive(analysis),
    // While a new quote is on its way, the last read with today stays (``holdToday``).
    queryFn: async ({ signal }) => holdToday(
      queryClient.getQueryData<Held<EventAnalysis>>(queryKey),
      await unwrap(client.POST("/api/v1/events/analyses/{analysis_id}/today",
        { params: { path: { analysis_id: analysis!.id }, query: filters }, signal }))),
    refetchInterval: (state) => todayPoll(state.state.data, document.hidden),
  });
  // A read finding the analysis superseded or expired: ``useEventAnalysis`` fetches it again once.
  useEffect(() => {
    const key = ["event-analysis", query.data?.id, filters];
    const saved = followToday(queryClient.getQueryData<EventAnalysis>(key), query.data);
    if (saved) queryClient.setQueryData(key, saved);
  }, [queryClient, query.data, filters]);
  return query;
}

type VariantChange = { id: string; n?: number; benchmark?: string | null; sector_benchmark?: string | null };

/**
 * Another n or benchmark for the analysis shown; the server reuses one made today. Only the last
 * one asked for opens: an earlier one answered later does not bring its choice back.
 */
export function useVariant(onCreated: (id: string) => void) {
  const queryClient = useQueryClient();
  const last = useRef(0);
  return useMutation({
    mutationFn: async ({ id, ...body }: VariantChange) => {
      const references = await requireReferences(queryClient, body.benchmark ?? null,
        body.sector_benchmark ?? null);
      if (body.benchmark !== undefined) body.benchmark = references.benchmark;
      if (body.sector_benchmark !== undefined) body.sector_benchmark = references.sector_benchmark;
      return unwrap(client.POST("/api/v1/events/analyses/{analysis_id}/variant", {
        params: { path: { analysis_id: id } },
        body: { request_id: crypto.randomUUID(), ...body },
      }));
    },
    onMutate: () => ({ turn: ++last.current, from: askedFrom() }),
    onSuccess: (data, _change, { turn, from }) => {
      if (turn === last.current && stillAt(from)) onCreated(data.analysis_id);
    },
  });
}

export function useEventSets(kind: EventKind) {
  return useQuery({
    queryKey: ["event-sets", kind],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/events/sets", { params: { query: { kind } }, signal })),
  });
}

export function exportHref(id: string, table: "stats" | "detail", filters: EventFilters = {}) {
  const params = new URLSearchParams({ table });
  Object.entries(filters).forEach(([key, value]) => { if (value != null) params.set(key, String(value)); });
  return `/api/v1/events/analyses/${encodeURIComponent(id)}/export?${params}`;
}

/** The pasted JSON for a list of events (reaction dates dropped, empty fields left out). */
export function eventsJson(events: EventItem[]) {
  return JSON.stringify(
    {
      events: events.map(({
        source_timing: _sourceTiming, source_keys: _sources, reaction_date: _reaction,
        date_check: _check, header_status: _header, timing_pending: _timing,
        date_pending: _datePending, dropped_duplicate: _dropped, ...rest
      }) =>
        Object.fromEntries(Object.entries(rest).filter(([, value]) => value != null && value !== "")),
      ),
    },
    null,
    1,
  );
}

function read(key: string) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function write(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    /* Optional: the link still carries the choice. */
  }
}

/**
 * The background window (days before and after each event) the prompt asks
 * for and pasted context is checked against; remembered per kind.
 */
export function useContextWindow(kind: EventKind) {
  const defaults = useQuery(defaultsQuery).data?.context;
  const presets = defaults?.presets ?? [[7, 7], [30, 14], [90, 30]];
  const key = `iirp.events.context.${kind}`;
  const [stored, setStored] = useState(() => read(key));
  const parsed = stored?.split(",").map(Number);
  const valid = parsed?.length === 2 && parsed.every((days) => Number.isInteger(days) && days >= 0 && days <= (defaults?.max_days ?? 366));
  const [before, after] = valid ? parsed : [defaults?.before_days ?? 30, defaults?.after_days ?? 14];
  const set = (value: [number, number] | null) => {
    const next = value && (value[0] !== defaults?.before_days || value[1] !== defaults?.after_days) ? value.join(",") : null;
    write(key, next);
    setStored(next);
  };
  return { before, after, presets, set };
}

/**
 * n per feature: from the link (?n=), else the remembered choice, else the
 * configured default; the benchmark is remembered the same way (default S&P 500).
 */
export function useEventChoices(kind: EventKind) {
  const [params, changeLink] = useLink();
  const defaults = useQuery(defaultsQuery).data;
  const defaultN = defaults?.window_sessions[kind] ?? 5;
  const min = defaults?.min ?? 1;
  const max = defaults?.max ?? 60;
  const parse = (value: string | null) => {
    const n = Number(value);
    return value && Number.isInteger(n) && n >= min && n <= max ? n : null;
  };
  const n = parse(params.get("n")) ?? parse(read(`iirp.events.n.${kind}`)) ?? defaultN;
  const stored = read(`iirp.events.benchmark.${kind}`);
  const benchmark = stored === null ? (defaults?.benchmark ?? "^GSPC") : stored === "" ? null : stored;
  const storedSector = read(`iirp.events.sector.${kind}`);
  const sectorBenchmark = storedSector === null ? "auto" : storedSector === "" ? null : storedSector;
  const setSectorBenchmark = (value: string | null) => write(`iirp.events.sector.${kind}`, value ?? "");
  const setN = (value: number | null) => {
    write(`iirp.events.n.${kind}`, value === null || value === defaultN ? null : String(value));
    changeLink((previous) => {
      const next = new URLSearchParams(previous);
      if (value === null || value === defaultN) next.delete("n");
      else next.set("n", String(value));
      return next;
    }, { replace: true });
  };
  const setBenchmark = (value: string | null) => write(`iirp.events.benchmark.${kind}`, value ?? "");
  return { n, setN, defaultN, min, max, presets: defaults?.presets ?? [3, 5, 10, 20], benchmark, setBenchmark, sectorBenchmark, setSectorBenchmark };
}
