import { useEffect, useRef } from "react";
import { useMaySave } from "@/lib/access";
import { keepAcross } from "@/lib/keepRead";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import i18n, { locale } from "@/i18n";
import { askedFrom, nowShownAs, stillAt } from "@/lib/askedFrom";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { formatDay, formatSignedRatio } from "@/lib/format";
import { followToday, holdToday, todayPoll, type Held } from "@/lib/today";
import type { StatTileItem } from "@/components/ui/stat-tiles";
import { dateFormat } from "@/lib/intl";

/**
 * Monthly and interval research: requests, reading and labels. Every number
 * comes from the server (iirp.analysis.research); this file only formats.
 */
export type SeasonalKind = "monthly" | "interval";
export type Analysis = Schemas["AnalysisOutput"];
export type TickerResult = Schemas["AnalysisItem"];
export type Period = Schemas["Period"];
export type Candle = Schemas["Candle"];
export type PeriodStats = Schemas["PeriodStats"];
export type AnalysisInput = Schemas["AnalysisInput"];

export type SectorReference = Schemas["SectorReference"];
export type Basis = "absolute" | "market" | "sector";
export const EMPTY_DISTRIBUTION = { n: 0, up: 0, flat: 0, median: null, mean: null, q25: null, q75: null, whisker_low: null, whisker_high: null, outliers: [] } as Schemas["DistributionStatistics"];
/** Select the server-computed distribution without calculating returns here. */
export function distribution(stats: Schemas["DistributionStatistics"] & { benchmark_excess_box?: Schemas["DistributionStatistics"]; sector_excess_box?: Schemas["DistributionStatistics"] }, basis: Basis): Schemas["DistributionStatistics"] {
  return basis === "market" ? stats.benchmark_excess_box ?? EMPTY_DISTRIBUTION : basis === "sector" ? stats.sector_excess_box ?? EMPTY_DISTRIBUTION : stats;
}
export function candleValue(candle: Candle, basis: Basis) {
  return basis === "market" ? candle.excess : basis === "sector" ? candle.sector_excess : candle.change;
}

export const MAX_TICKERS = 20;
export const DEFAULT_YEARS = 10;
export const BENCHMARKS = ["^GSPC", "^NDX"] as const;

export type ConditionValues = {
  tickers: string[];
  years: number;
  benchmark: string | null;
  sector_benchmark: string | null;
  start: string; // MM-DD (interval)
  end: string;
};

export const DEFAULT_CONDITIONS: ConditionValues = {
  tickers: [], years: DEFAULT_YEARS, benchmark: "^GSPC", sector_benchmark: "auto",
  start: "09-20", end: "10-15",
};

// The conditions each page last ran with, kept in this browser (``<prefix>.<page>``).
export const SAVED_CONDITIONS = "iirp.analysis.conditions";

/** The conditions the monthly or interval page last ran with, else the defaults. */
export function savedConditions(kind: SeasonalKind): ConditionValues {
  try {
    const value = JSON.parse(localStorage.getItem(`${SAVED_CONDITIONS}.${kind}`) ?? "null");
    if (value && Array.isArray(value.tickers)) return { ...DEFAULT_CONDITIONS, ...value };
  } catch {
    /* Defaults. */
  }
  return DEFAULT_CONDITIONS;
}

/** Whether the monthly or interval page has run before in this browser. */
export function hasSavedConditions(kind: SeasonalKind) {
  try {
    return localStorage.getItem(`${SAVED_CONDITIONS}.${kind}`) != null;
  } catch {
    return false;
  }
}

export function saveConditions(kind: SeasonalKind, values: ConditionValues) {
  try {
    localStorage.setItem(`${SAVED_CONDITIONS}.${kind}`, JSON.stringify(values));
  } catch {
    /* Optional convenience. */
  }
}
const ACTIVE = ["QUEUED", "RUNNING", "RETRY_WAIT", "PAUSE_REQUESTED", "CANCEL_REQUESTED", "WAITING"];

/** "AAPL, msft nvda" → ["AAPL", "MSFT", "NVDA"] (unique, in order). */
export function parseTickers(text: string) {
  return [...new Set(text.toUpperCase().split(/[\s,，;；]+/).map((item) => item.trim()).filter(Boolean))];
}

export function benchmarkName(symbol: string | null | undefined) {
  if (!symbol) return i18n.t("ui.analysis.benchmark.none");
  return (BENCHMARKS as readonly string[]).includes(symbol) ? i18n.t(`ui.analysis.benchmark.${symbol.slice(1)}`) : symbol;
}

/** "October" / "Oct"; Chinese always "10月". */
export function monthName(month: number, style: "long" | "short" = "long") {
  return dateFormat(locale(), { month: i18n.language === "zh" ? "short" : style, timeZone: "UTC" }).format(new Date(Date.UTC(2001, month - 1, 1)));
}

/** "09-20" → "Sep 20" / "9月20日". */
export function monthDay(mmdd: string) {
  const [month, day] = mmdd.split("-").map(Number);
  return dateFormat(locale(), { month: "short", day: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(2000, month - 1, day)));
}

export function periodName(period: Period) {
  return period.month ? monthName(period.month) : `${monthDay(period.start_mmdd)} → ${monthDay(period.end_mmdd)}`;
}

/** A year label: "2024", or "2024–25" for an interval that crosses the year end. */
export function yearLabel(candle: Pick<Candle, "year">, cross: boolean) {
  return cross ? `${candle.year}–${String(candle.year + 1).slice(2)}` : String(candle.year);
}

export function pct(value: unknown, digits = 1) {
  const text = formatSignedRatio(value, digits);
  const n = Number(value);
  // Even a small nonzero change rounded to 0.0% keeps its direction sign.
  return n > 0 && !text.startsWith("+") ? `+${text}` : n < 0 && !text.startsWith("−") ? `−${text}` : text;
}

/** Share 0.41 → "41%". */
export function share(value: unknown) {
  const n = Number(value);
  return value == null || !Number.isFinite(n) ? "—" : `${Math.round(n * 100)}%`;
}

/** Whether the up-ratio's interval lies above, below or across 50% (bounds from the server). */
export function upVerdict(stats: Pick<PeriodStats, "coin_flip" | "up_low">) {
  if (stats.coin_flip) return "ui.analysis.tile.coin_flip";
  const above = Number(stats.up_low) > 0.5;
  return above ? "ui.analysis.tile.above_half" : "ui.analysis.tile.below_half";
}

/** This year's tile: while it runs, "so far" covers this year's month or interval, not the year. */
function currentLabel(period: Period, current: Candle) {
  const t = i18n.t.bind(i18n);
  if (current.status !== "in_progress") {
    return t("ui.analysis.tile.current_complete", { year: current.year });
  }
  if (period.month) {
    return t("ui.analysis.tile.current_progress_month",
      { year: current.year, month: monthName(period.month), number: period.month });
  }
  return t("ui.analysis.tile.current_progress_interval", { year: yearLabel(current, period.cross_year) });
}

/**
 * The key figures beside the sentence: the years up with their interval, the market, this year.
 * A security that is the benchmark's market itself (`tracks`: SPY against the S&P 500) is not
 * counted as beating or trailing it.
 */
export function seasonalFigures(period: Period, benchmark: string | null, tracks = false) {
  const t = i18n.t.bind(i18n);
  const { stats } = period;
  const years = t("ui.analysis.tile.years_unit");
  const figures: StatTileItem[] = [];
  if (stats.n > 0) figures.push({
    key: "up", label: t("ui.analysis.col.up"), value: `${stats.up} / ${stats.n}`,
    detail: t("ui.analysis.tile.up_share", { ratio: share(stats.up_ratio), low: share(stats.up_low), high: share(stats.up_high) }),
    info: t("ui.analysis.method.interval"),
  });
  if (benchmark && tracks) figures.push({
    key: "beat", label: t("ui.analysis.tile.own_market_label", { benchmark: benchmarkName(benchmark) }),
    value: t("ui.analysis.tile.own_market"), detail: t("ui.analysis.tile.own_market_detail"),
    info: t("ui.analysis.tile.own_market_info", { benchmark: benchmarkName(benchmark) }),
  });
  if (benchmark && stats.paired_n) figures.push({
    key: "beat", label: t("ui.analysis.tile.beat", { benchmark: benchmarkName(benchmark) }),
    value: `${stats.beat} / ${stats.paired_n}`, unit: years,
    detail: t("ui.analysis.tile.median_excess", { value: pct(stats.median_excess, 2) }),
    info: t("ui.analysis.method.benchmark"),
  });
  const current = period.years.find((candle) => candle.current);
  if (current?.change != null) {
    // The gray line keeps the excess whole; the dates move to the explanation.
    const range = `${formatDay(current.start_date)} → ${formatDay(current.end_date)}`;
    figures.push({
      key: "current", tone: current.change, value: pct(current.change, 2),
      detail: benchmark && current.excess != null
        ? t("ui.analysis.tile.excess", { value: pct(current.excess, 2) }) : t("ui.analysis.tile.current_detail"),
      label: currentLabel(period, current),
      info: t("ui.analysis.tile.current_info", { range }),
    });
  }
  return figures;
}

/** What the sentence and its figures leave out, a line each. */
export function seasonalFacts(period: Period, benchmark: string | null, sector: string | null | undefined, tracks = false) {
  const t = i18n.t.bind(i18n);
  const { stats } = period;
  if (!stats.n) return [];
  const beat = (won: number, n: number, excess: unknown) =>
    `${won} / ${n} · ${t("ui.analysis.tile.median_excess", { value: pct(excess, 2) })}`;
  return [
    { key: "mean", label: t("ui.analysis.facts.mean"), value: pct(stats.mean, 2) },
    { key: "verdict", label: t("ui.analysis.tile.up_interval"), info: t("ui.analysis.method.interval"),
      value: `${share(stats.up_low)}–${share(stats.up_high)} · ${t(upVerdict(stats))}` },
    { key: "sample", label: t("ui.analysis.facts.sample"), value: `${stats.n} / ${stats.target_n}`, info: t("ui.analysis.col.n_tip") },
    { key: "quartiles", label: t("ui.analysis.tile.quartiles"),
      // The range breaks only before "~", never inside a figure.
      value: `${pct(stats.q25, 2)} ~\u00a0${pct(stats.q75, 2)}`, info: t("ui.analysis.method.quartiles") },
    ...(benchmark && !tracks && stats.benchmark_median != null ? [{ key: "benchmark_median",
      label: t("ui.analysis.facts.benchmark_median", { benchmark: benchmarkName(benchmark) }), value: pct(stats.benchmark_median, 2) }] : []),
    ...(benchmark && stats.paired_n && sector && stats.sector_paired_n ? [{ key: "beat_sector", label: t("ui.analysis.tile.beat_sector", { sector }),
      value: beat(stats.sector_beat, stats.sector_paired_n, stats.sector_median_excess) }] : []),
  ];
}

/** The months with the highest and the lowest median, every one of a tie; null when fewer than
 * two months have one or all are alike. Picks among the server's medians. */
export function extremeMonths(periods: readonly Pick<Period, "month" | "stats">[]) {
  const known = periods.filter(({ month, stats }) => month && stats.n && stats.median != null)
    .map(({ month, stats }) => ({ month: month!, median: Number(stats.median) }));
  if (known.length < 2) return null;
  const [low, high] = [Math.min(...known.map((item) => item.median)), Math.max(...known.map((item) => item.median))];
  if (low === high) return null;
  const at = (value: number) => known.filter((item) => item.median === value).map((item) => item.month);
  return { high: at(high), low: at(low) };
}

export function isActive(analysis: Analysis | undefined) {
  if (!analysis) return false;
  return ACTIVE.includes(analysis.status) || (analysis.progress ?? []).some((item) => !["done", "failed"].includes(item.step));
}

/** The note of a research that stops before a closed session (its bar not final yet, or the daily update). */
export function pendingNote(note: string) {
  return note.includes("freshness.daily_update_pending") || note.includes("freshness.close_settling");
}

/** How often a research is read again: while it runs, and once a minute while it waits for a session. */
export function researchPoll(active: boolean, note: string | undefined) {
  if (active) return document.hidden ? 10_000 : 1_500;
  return note && pendingNote(note) && !document.hidden ? 60_000 : false;
}

export type RefreshAsked = { id: string; force: boolean };

/** A result's own request to fetch it again: another result's progress and error are not shown. */
export function refreshOf(request: { variables: RefreshAsked | undefined; isPending: boolean;
  error: Error | null; mutate: (asked: RefreshAsked) => void }, id: string | null) {
  const own = request.variables?.id === id;
  return { isPending: own && request.isPending, error: own ? request.error : null,
    mutate: (force: boolean) => { if (id) request.mutate({ id, force }); } };
}

/**
 * One research by id: polled while it runs. Unless `fetchAgain` is off (the default research,
 * which the scheduler makes again: `useDefaultAnalysis`), once its prices have expired
 * (24 hours) or a newly saved session supersedes it (as this read or a read
 * with today says) it is fetched again automatically and ``onReplaced``
 * moves the page to the new research.
 */
export function useAnalysis(id: string | null, onReplaced: (id: string) => void,
  { fetchAgain = true }: { fetchAgain?: boolean } = {}) {
  const queryClient = useQueryClient();
  // A guest without an identity reads it as it is; fetching again is a save of its own.
  const saves = useMaySave();
  const queryKey = ["analysis", id];
  const query = useQuery({
    queryKey,
    enabled: !!id,
    // Not read again at once when the default research has just put it here.
    staleTime: 5_000,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/analyses/{analysis_id}", { params: { path: { analysis_id: id! } }, signal })),
    refetchInterval: (state) => researchPoll(isActive(state.state.data), state.state.data?.freshness?.note),
    // Another study's page names itself from its answer: the last one stays whole until then.
    placeholderData: keepAcross(queryKey, 1),
  });
  const replace = useRef(onReplaced);
  replace.current = onReplaced;
  const request = useMutation({
    mutationFn: (asked: RefreshAsked) =>
      unwrap(client.POST("/api/v1/analyses/{analysis_id}/refresh",
        { params: { path: { analysis_id: asked.id }, query: { force: asked.force } } })),
    onMutate: askedFrom,
    onSuccess: (data, asked, from) => {
      // In place before the page moves to it: a gap would reset what the reader is typing.
      if (data.id !== asked.id) queryClient.setQueryData(["analysis", data.id], data);
      void queryClient.invalidateQueries({ queryKey: ["analysis"] });
      if (data.id !== asked.id && stillAt(from)) {
        nowShownAs(asked.id, data.id);
        replace.current(data.id);
      }
    },
  });
  const refresh = refreshOf(request, id);
  const expired = !!(query.data?.freshness?.expired || query.data?.freshness?.superseded) && query.data.id === id;
  const legacy = query.data?.id === id && query.data.results.some((item) => !item.data.metadata.sector_comparison_included);
  const asked = useRef<string | null>(null);
  useEffect(() => {
    if (fetchAgain && saves && (expired || legacy) && id && asked.current !== id && !request.isPending) {
      asked.current = id;
      request.mutate({ id, force: false });
    }
  }, [fetchAgain, saves, expired, legacy, id, request]);
  return { query, refresh };
}

/**
 * The research with today's unfinished session as a provisional bar, while the reader
 * includes it and today can be added: read again as new quotes arrive, not saved. A read
 * finding the research superseded or expired hands that to ``useAnalysis``, which fetches it
 * again once.
 */
export function useAnalysisToday(analysis: Analysis | undefined, include: boolean) {
  const queryClient = useQueryClient();
  const queryKey = ["analysis-today", analysis?.id];
  const query = useQuery({
    queryKey,
    enabled: include && !!analysis && analysis.today?.status === "excluded" && !isActive(analysis),
    // While a new quote is on its way, the last read with today stays (``holdToday``).
    queryFn: async ({ signal }) => holdToday(queryClient.getQueryData<Held<Analysis>>(queryKey),
      await unwrap(client.POST("/api/v1/analyses/{analysis_id}/today",
        { params: { path: { analysis_id: analysis!.id } }, signal }))),
    refetchInterval: (state) => todayPoll(state.state.data, document.hidden),
  });
  useEffect(() => {
    const key = ["analysis", query.data?.id];
    const saved = followToday(queryClient.getQueryData<Analysis>(key), query.data);
    if (saved) queryClient.setQueryData(key, saved);
  }, [queryClient, query.data]);
  return query;
}

/** How often the default research is read again while a newer one is due. */
const DEFAULT_RECHECK = 60_000;

/**
 * The research the page opens with when its link names none: SPY and QQQ under the default
 * conditions, made after each daily update (null until the first is made). It is put where
 * `useAnalysis` reads it, so the page shows it without asking again. The scheduler makes the
 * next one itself: while this one is superseded or expired it is read again every minute rather
 * than fetched again from the page.
 */
export function useDefaultAnalysis(kind: SeasonalKind, enabled: boolean) {
  const queryClient = useQueryClient();
  return useQuery<Analysis | null>({
    queryKey: ["analysis-default", kind],
    enabled,
    refetchInterval: (state) => {
      const fresh = state.state.data?.freshness;
      return (fresh?.superseded || fresh?.expired) && !document.hidden ? DEFAULT_RECHECK : false;
    },
    queryFn: async ({ signal }) => {
      const { analysis } = await unwrap(client.GET("/api/v1/analyses/default",
        { params: { query: { kind } }, signal }));
      if (analysis) queryClient.setQueryData(["analysis", analysis.id], analysis);
      return analysis ?? null;
    },
  });
}

export function useCreateAnalysis(onCreated: (id: string) => void) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: AnalysisInput) => unwrap(client.POST("/api/v1/analyses", { body })),
    onMutate: askedFrom,
    onSuccess: (data, _body, from) => {
      queryClient.setQueryData(["analysis", data.id], data);
      if (stillAt(from)) onCreated(data.id);
    },
  });
}

export function exportHref(id: string, table: "stats" | "detail") {
  return `/api/v1/analyses/${encodeURIComponent(id)}/export?table=${table}`;
}
