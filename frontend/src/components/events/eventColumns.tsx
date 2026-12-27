import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { benchmarkName, distribution, pct, share, type Basis } from "@/lib/analysis";
import {
  quarterRank, WINDOWS, windowLabel, type EventResult, type EventRow, type EventStats, type WindowKey,
} from "@/lib/events";
import { formatDay } from "@/lib/format";
import { sortNumber } from "@/lib/tableSort";
import { UpShare } from "@/components/analysis/UpShare";
import type { BoxRow } from "@/components/ui/box-chart";
import type { ListColumn, ListSort } from "@/components/ui/data-list";
import { SignedValue } from "@/components/ui/signed-value";

/** One line of a statistics list: a window, a group of events or a ticker. */
export type StatsRow = { key: string; label: string; stats: EventStats; ranks?: Record<string, number> };
export const keyOf = (row: StatsRow) => row.key;

export const Change = ({ value, digits = 1 }: { value: unknown; digits?: number }) =>
  <SignedValue as="ratio" digits={digits} value={value} />;

/** "7/10 (70%)", without the interval, where there is no room for it. */
export function useUpCount() {
  const { t } = useTranslation();
  return (stats: Pick<EventStats, "n" | "up" | "up_ratio">) =>
    stats.n ? t("ui.analysis.up_count", { up: stats.up, n: stats.n, ratio: share(stats.up_ratio) }) : "—";
}

/**
 * The statistics of a line: the median, how many rose and the rest. ``brief`` for a block beside
 * others: the first few of them, without the explanations. The measure changes the distribution;
 * how many rose, the size and the comparisons are always of the ticker itself.
 */
export function useStatsColumns({ first, benchmark, sector, basis, brief = false, ranked }: {
  first: string; benchmark: string | null; sector: boolean; basis: Basis; brief?: boolean;
  /** The server's places, for the window and the order shown. */
  ranked?: { window: WindowKey; sort: ListSort };
}): ListColumn<StatsRow>[] {
  const { t } = useTranslation();
  const count = useUpCount();
  return useMemo(() => {
    const of = (row: StatsRow) => distribution(row.stats, basis);
    const ratio = (part: number | undefined, n: number | undefined) => n ? `${part}/${n}` : "—";
    const signed = (id: string, head: string, value: (row: StatsRow) => string | number | null | undefined,
      more: Partial<ListColumn<StatsRow>> = {}): ListColumn<StatsRow> => ({
      id, head, min: 72, numeric: true, sort: (row) => sortNumber(value(row)), cell: (row) => <Change value={value(row)} />, ...more });
    const name: ListColumn<StatsRow> = { id: "name", head: first, min: 104, wrap: true,
      cell: (row) => <span className="font-medium">{row.label}</span> };
    const n: ListColumn<StatsRow> = { id: "n", head: "N", min: 36, numeric: true, sort: (row) => of(row).n, cell: (row) => of(row).n };
    const median = signed("median", t("ui.analysis.col.median"), (row) => of(row).median, { priority: 0 });
    const up: ListColumn<StatsRow> = { id: "up", head: t(basis === "absolute" ? "ui.events.col.up" : "ui.analysis.basis.absolute_up"),
      min: brief ? 100 : 230, numeric: true, info: brief ? undefined : t("ui.events.col.up_tip"),
      sort: (row) => sortNumber(row.stats.up_ratio), cell: (row) => brief ? count(row.stats) : <UpShare stats={row.stats} inline /> };
    const mean = signed("mean", t("ui.analysis.col.mean"), (row) => of(row).mean, { priority: 2 });
    const excess = signed("excess", t("ui.analysis.col.median_excess"), (row) => row.stats.median_excess,
      { min: 92, priority: 3, info: brief ? undefined : t("ui.analysis.col.excess_tip") });
    if (brief) return [name, median, up, mean, ...(benchmark ? [excess] : [])];
    return [
      name,
      ...(ranked ? [{ id: "rank", head: t("ui.analysis.col.rank"), min: 44, numeric: true,
        cell: (row: StatsRow) => quarterRank(row.ranks, ranked.window, basis, ranked.sort) ?? "—" }] : []),
      n, median, up, mean,
      { id: "quartiles", head: t("ui.analysis.col.quartiles"), min: 130, numeric: true, info: t("ui.analysis.col.quartiles_tip"),
        sort: (row) => sortNumber(of(row).q25), cell: (row) => of(row).n
          ? <><Change value={of(row).q25} /> {t("ui.analysis.range_to")} <Change value={of(row).q75} /></> : "—" },
      { id: "abs", head: t("ui.events.col.abs_median"), min: 100, numeric: true, info: t("ui.events.col.abs_median_tip"),
        sort: (row) => sortNumber(row.stats.abs_median), cell: (row) => pct(row.stats.abs_median).replace(/^\+/, "") },
      ...(benchmark ? [excess, { id: "beat", head: t("ui.analysis.col.beat", { benchmark: benchmarkName(benchmark) }), min: 108, numeric: true,
        priority: 3, sort: (row: StatsRow) => sortNumber(row.stats.beat_ratio), cell: (row: StatsRow) => ratio(row.stats.beat, row.stats.paired_n) }] : []),
      ...(sector ? [
        signed("sector_excess", t("ui.analysis.sector.col.median_excess"), (row) => row.stats.sector_median_excess, { min: 124, priority: 3 }),
        { id: "sector_beat", head: t("ui.analysis.sector.col.beat"), min: 108, numeric: true, priority: 4,
          sort: (row: StatsRow) => sortNumber(row.stats.sector_beat_ratio), cell: (row: StatsRow) => ratio(row.stats.sector_beat, row.stats.sector_paired_n) },
        signed("sector_return", t("ui.analysis.sector.col.return"), (row) => row.stats.sector_median, { min: 116, priority: 4 }),
      ] : []),
    ];
  }, [t, count, first, benchmark, sector, basis, brief, ranked]); // eslint-disable-line react-hooks/exhaustive-deps
}

/**
 * A row of box plots with a point for each event. A window ending on today's unfinished session
 * is shown among the events, not among the points.
 */
export function boxRow(key: string, name: string, stats: EventStats, window: WindowKey, rows: EventRow[], basis: Basis, note?: string): BoxRow {
  return { key, name, note, stats: distribution(stats, basis), points: rows
    .filter((row) => row.windows[window].status !== "provisional")
    .map((row) => ({ id: row.id, name: `${row.name} · ${formatDay(row.date)}`,
      value: basis === "market" ? row.windows[window].excess
        : basis === "sector" ? row.windows[window].sector_excess : row.windows[window].value })) };
}

/** Before, gap, first session and after, for a Select. */
export const windowOptions = (n: number) => WINDOWS.map((value) => ({ value, label: windowLabel(value, n) }));

export type GroupBy = "surprise" | "guidance" | "quarter" | "ticker";
export type Group = { key: string; label: string; summary: EventResult["summary"]; rows: EventRow[]; count: number; ranks?: Record<string, number> };

/** The ways this ticker's events can be grouped. */
export const groupings = (result: EventResult, results: EventResult[]): GroupBy[] => [
  ...(result.groups ? ["surprise", "guidance"] as const : []),
  ...(result.quarters?.length ? ["quarter"] as const : []),
  ...(results.length > 1 ? ["ticker"] as const : []),
];

/** The groups with their members, as the server put them together. */
export function groupsOf(by: GroupBy, result: EventResult, results: EventResult[], label: (key: string) => string): Group[] {
  if (by === "ticker") return results.map((item) => ({ key: item.symbol, label: item.symbol, summary: item.summary, rows: item.rows, count: item.event_count }));
  if (by === "quarter") return (result.quarters ?? []).map((item) => {
    const rows = result.rows.filter((row) => row.fiscal_quarter === item.fiscal_quarter);
    return { key: `Q${item.fiscal_quarter}`, label: `Q${item.fiscal_quarter}`, summary: item.summary, rows, count: rows.length, ranks: item.ranks };
  });
  const member = (row: EventRow) => by === "surprise" ? row.expectations.surprise_group : row.expectations.guidance_group;
  return (result.groups?.[by] ?? []).map((item) => ({ key: item.key, label: label(item.key), summary: item.summary,
    rows: result.rows.filter((row) => member(row) === item.key), count: item.event_count }));
}
