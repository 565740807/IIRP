import i18n from "@/i18n";
import { benchmarkName, pct } from "@/lib/analysis";
import {
  eventHeading, offsetLabel, sessionLabel, type EventRow, type EventResult,
} from "@/lib/events";
import type { ChartTheme } from "@/lib/chartTheme";
import { tooltipHtml, type TipRow } from "@/lib/chartTooltip";

const newestFirst = (a: EventRow, b: EventRow) =>
  b.date.localeCompare(a.date) || a.id.localeCompare(b.id);

export function visibleEventPaths(rows: EventRow[], limit: number, direction: string, selected: string[], hidden: string[], onlySelected: boolean) {
  const eligible = rows.filter(row => !hidden.includes(row.id) && (!direction || (row.windows.reaction.value != null &&
    (direction === "up" ? Number(row.windows.reaction.value) >= 0 : Number(row.windows.reaction.value) < 0))));
  const recent = [...eligible].sort(newestFirst).slice(0, limit);
  return eligible.filter(row => selected.includes(row.id) || (!onlySelected && recent.includes(row)));
}

/**
 * The drawn paths the legend names, newest first: the newest ``size`` and
 * every chosen one. ``rest`` counts the earlier paths left out.
 */
export function legendPaths(rows: EventRow[], chosen: readonly string[], size: number) {
  const newest = [...rows].sort(newestFirst);
  const listed = newest.filter((row, index) => index < size || chosen.includes(row.id));
  return { listed, rest: rows.length - listed.length };
}

export type ParamChanges = Record<string, string | string[] | null>;

/** The paths a link chooses, hides and pins. */
export function pathParams(search: URLSearchParams) {
  return { chosen: search.getAll("path_id"), hidden: search.getAll("path_hide"), active: search.get("path_active") };
}

/** A copy of the parameters with each change applied: a list repeats the key, null removes it. */
export function withParams(search: URLSearchParams, changes: ParamChanges) {
  const next = new URLSearchParams(search);
  for (const [key, value] of Object.entries(changes)) {
    next.delete(key);
    for (const item of Array.isArray(value) ? value : value == null ? [] : [value]) next.append(key, item);
  }
  return next;
}

/**
 * A legend click adds the path to the selection and pins it, or takes it
 * out of the selection and unpins it, so the pressed item, the pinned line
 * and the "only selected" count always agree.
 */
export function legendPathChange(id: string, chosen: readonly string[], active: string | null) {
  if (chosen.includes(id))
    return {
      path_id: chosen.filter(item => item !== id), path_active: active === id ? null : active,
    };
  return { path_id: [...chosen, id], path_active: id };
}

/** A chart click first pins a chosen path; clicking its pinned line removes it. */
export function chartPathChange(id: string, chosen: readonly string[], active: string | null) {
  if (chosen.includes(id) && active !== id) return { path_active: id };
  return legendPathChange(id, chosen, active);
}

/** Shared by initial rendering and pointer focus: every chosen path remains readable. */
export function eventPathStyle(id: string, chosen: readonly string[], active: string | null) {
  const emphasized = active === id;
  const included = chosen.includes(id);
  const dimmed = (active != null || chosen.length > 0) && !emphasized && !included;
  return {
    z: emphasized ? 6 : included ? 4 : 2,
    lineStyle: {
      width: emphasized ? 3 : included ? 2 : 1,
      opacity: dimmed ? 0.1 : emphasized ? 1 : 0.6,
    },
  };
}

/** All returns and quartiles are server values, aligned by offset rather than array position. */
export function eventPathTooltip(result: EventResult, row: EventRow | undefined, index: number, reference: string | null, benchmark: string | null, showBenchmark: boolean, showSector: boolean, medianLabel: string, theme: Pick<ChartTheme, "up" | "down" | "ink" | "muted">) {
  const point = result.path[index];
  if (!point) return "";
  const t = i18n.t.bind(i18n);
  const offset = offsetLabel(point.offset);
  const rows: TipRow[] = [];
  if (row) {
    const value = row.path.find(p => p.offset === point.offset)?.value;
    const end = row.path.find(p => p.offset === result.path.at(-1)?.offset)?.value;
    const color = Number(row.windows.reaction.value) >= 0 ? theme.up : theme.down;
    rows.push({ label: `${offset} · ${t("ui.events.paths.cumulative")}`, value: pct(value, 2), tone: value, swatch: color, strong: true },
      { label: t("ui.events.paths.window_end"), value: pct(end, 2), tone: end });
  }
  rows.push({ label: `${medianLabel} · ${offset}`, value: pct(point.median, 2), tone: point.median, swatch: theme.ink, strong: !row },
    { label: t("ui.events.middle_half"), value: `${pct(point.q25, 2)} ${t("ui.analysis.range_to")} ${pct(point.q75, 2)}`, swatch: theme.muted },
    { label: "N", value: String(point.n) });
  if (benchmark && showBenchmark)
    rows.push({ label: benchmarkName(benchmark), value: pct(point.benchmark_median, 2), tone: point.benchmark_median, swatch: theme.muted });
  if (result.sector?.symbol && showSector)
    rows.push({ label: result.sector.symbol, value: pct(point.sector_median, 2), tone: point.sector_median, swatch: theme.muted });
  const head = row ? eventHeading(row) : reference ?? offset;
  return tooltipHtml({ head, date: row ? row.announced_at ?? row.date : null, rows,
    notes: row ? [sessionLabel(row.session)] : [] }, theme);
}

/** A path's color: its reaction's direction, or ``none`` while the event has no reaction yet. */
export function pathColor(row: EventRow, colors: { up: string; down: string; none: string }) {
  const value = row.windows.reaction.value;
  return value == null ? colors.none : Number(value) >= 0 ? colors.up : colors.down;
}
