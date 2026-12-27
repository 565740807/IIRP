import { CHART_FONT, type ChartInks } from "@/lib/colors";
import type { ChartTheme } from "@/lib/chartTheme";
import { isDark } from "@/lib/theme";
import { formatDay, formatEt } from "@/lib/format";

/**
 * The one hover format every chart uses: a bold heading (what is under the
 * pointer), a gray date line, then one row per value with the series swatch on
 * the left and the value on the right. A day prints as a date; an instant
 * prints in US Eastern time with the zone named. A row with a tone shows its
 * value in the up or down color. Values arrive formatted; nothing is computed.
 */
export type TipRow = {
  label: string;
  value: string;
  /** The signed number behind the value; its sign picks the up or down color. */
  tone?: unknown;
  /** The series color, drawn as a small swatch before the label. */
  swatch?: string;
  strong?: boolean;
};

/** ``date`` is one day or instant, or a start and end shown as "start → end". */
export type Tip = {
  head: string;
  date?: string | readonly (string | null | undefined)[] | null;
  rows?: TipRow[];
  notes?: string[];
};

type Palette = { up: string; down: string; muted: string };

const ENTITIES: Record<string, string> = {
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
};
export const escapeHtml = (value: string) => value.replace(/[&<>"']/g, (c) => ENTITIES[c]);

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** A day as a date with the year; an instant in Eastern time. */
export function tipDate(value: string) {
  return DAY.test(value) ? formatDay(value, { year: true }) : formatEt(value);
}

function toneColor(tone: unknown, palette: Palette) {
  if (tone == null || tone === "") return null;
  const n = Number(tone);
  return !Number.isFinite(n) || n === 0 ? null : n > 0 ? palette.up : palette.down;
}

function row(item: TipRow, palette: Palette) {
  const color = toneColor(item.tone, palette);
  const swatch = item.swatch
    ? `<span style="display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:6px;`
      + `background:${item.swatch}"></span>`
    : "";
  const style = `font-variant-numeric:tabular-nums;${color ? `color:${color};` : ""}`
    + (item.strong ? "font-weight:600;" : "");
  return `<div style="display:flex;justify-content:space-between;gap:16px">`
    + `<span>${swatch}${escapeHtml(item.label)}</span>`
    + `<span style="${style}">${escapeHtml(item.value)}</span></div>`;
}

export function tooltipHtml({ head, date, rows = [], notes = [] }: Tip, palette: Palette) {
  const dates = (date == null ? [] : typeof date === "string" ? [date] : date)
    .filter((day): day is string => !!day);
  const muted = `color:${palette.muted}`;
  const note = `${muted};max-width:280px;white-space:normal`;
  return [
    `<div style="font-weight:600">${escapeHtml(head)}</div>`,
    dates.length
      ? `<div style="${muted}">${escapeHtml(dates.map(tipDate).join(" → "))}</div>` : "",
    ...rows.map((item) => row(item, palette)),
    ...notes.map((text) => `<div style="${note}">${escapeHtml(text)}</div>`),
  ].join("");
}

const SHADOW = "line-height:1.5;box-shadow:0 2px 8px rgb(15 23 42 / 0.12);";

/** Shared ECharts tooltip box: kept inside the chart, same padding, border and text. */
export const tooltipStyle = (colors: ChartInks) => ({
  confine: true,
  padding: [6, 10],
  backgroundColor: colors.raised,
  borderColor: colors.axis,
  textStyle: { color: colors.ink, fontSize: CHART_FONT },
  extraCssText: SHADOW,
});

/** For a chart whose hover text is otherwise drawn as ECharts does it. */
export const tooltipColors = (colors: ChartInks) => isDark()
  ? { backgroundColor: colors.raised, borderColor: colors.axis, textStyle: { color: colors.ink } } : {};

/** The same box in the colors and text of the page's variables. */
export const tooltipBox = (theme: ChartTheme) => ({
  confine: true,
  padding: [6, 10],
  extraCssText: SHADOW,
  backgroundColor: theme.raised,
  borderColor: theme.grid,
  textStyle: { color: theme.ink, fontSize: theme.font, fontFamily: theme.family },
});
