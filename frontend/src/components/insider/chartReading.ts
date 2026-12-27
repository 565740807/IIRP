import { fade, type ChartTheme } from "@/lib/chartTheme";
import { dayTick, dayTickText } from "@/lib/chartTicks";
import { tooltipHtml, type TipRow } from "@/lib/chartTooltip";
import { known } from "@/lib/chartUnit";
import { formatCompact, formatFixed } from "@/lib/format";
import type { TodayCandle } from "@/lib/todayCandle";
import type { Bar } from "./PriceChart";

/** One session as it is read off the chart; ``provisional`` while it is not a saved bar. */
export type ChartRead = {
  date: string; open: number | null; high: number | null; low: number | null;
  close: number | null; volume: number | null; provisional: boolean;
};

/** Whether two readings say the same, so that a redraw reports only what has changed. */
export const sameRead = (a: ChartRead | null, b: ChartRead | null) => a === b || (!!a && !!b
  && (Object.keys(a) as (keyof ChartRead)[]).every((key) => a[key] === b[key]));

// Volumes take this share of the plot's height; prices leave the room under them free.
const VOLUME = 0.14;

/** Every session of the chart, the one not yet saved last. */
export function readings(bars: readonly Bar[], today: TodayCandle | null): ChartRead[] {
  const saved = bars.map((bar) => ({ date: bar.date, open: known(bar.open), high: known(bar.high),
    low: known(bar.low), close: known(bar.close), volume: known(bar.volume), provisional: false }));
  return today ? [...saved, { date: today.date, open: known(today.open), high: known(today.high),
    low: known(today.low), close: known(today.close), volume: null, provisional: true }] : saved;
}

/** The hover text of a session: its prices, with ``extra`` lines of markup under them. */
export function readText(read: ChartRead, note: string | null, extra: string, theme: ChartTheme,
  t: (key: string) => string) {
  const prices = (["open", "high", "low", "close"] as const).flatMap((key): TipRow[] =>
    read[key] === null ? [] : [{ label: t(`ui.chart.read.${key}`),
      value: formatFixed(read[key], Math.abs(read[key]!) < 1 ? 4 : 2),
      strong: key === "close" }]);
  const volume = read.volume === null ? []
    : [{ label: t("ui.chart.read.volume"), value: formatCompact(read.volume) }];
  return tooltipHtml({ head: note ?? "", date: read.date, rows: [...prices, ...volume] }, theme)
    + extra;
}

/** The up or down color of a stretch by its first and last close. */
export function trendTone(reads: readonly ChartRead[]): "up" | "down" {
  const closes = reads.map((read) => read.close).filter((close) => close !== null);
  return closes.length > 1 && closes.at(-1)! < closes[0]! ? "down" : "up";
}

/** The closes as a line over a fading fill, its last close as a dot: hollow while provisional. */
export function lineOf(reads: readonly ChartRead[], color: string, surface: string) {
  const last = reads.reduce((found, read, at) => read.close === null ? found : at, -1);
  return {
    type: "line" as const, name: "price", z: 3, silent: true, showSymbol: false,
    symbol: "circle", symbolSize: 10,
    data: reads.map((read) => read.close),
    lineStyle: { color, width: 2, join: "round" as const },
    itemStyle: { color, borderColor: surface, borderWidth: 2 },
    emphasis: { lineStyle: { width: 2 } },
    areaStyle: { origin: "start" as const, color: { type: "linear" as const, x: 0, y: 0, x2: 0,
      y2: 1, colorStops: [{ offset: 0, color: fade(color, 0.2) },
        { offset: 1, color: fade(color, 0) }] } },
    markPoint: last < 0 ? undefined : { silent: true, animation: false, symbol: "circle",
      symbolSize: 8, label: { show: false },
      itemStyle: { color: reads[last].provisional ? surface : color, borderColor: color,
        borderWidth: 1.5 },
      data: [{ coord: [last, reads[last].close] }] },
  };
}

/** The volumes under the prices and their own axis, or nothing without any. */
export function volumeOf(reads: readonly ChartRead[], theme: ChartTheme, yAxisIndex: number) {
  const largest = Math.max(0, ...reads.map((read) => read.volume ?? 0));
  if (!largest) return null;
  return {
    axis: { type: "value" as const, gridIndex: 0, show: false, min: 0, max: largest / VOLUME },
    series: { type: "bar" as const, id: "volume", name: "volume", yAxisIndex, z: 1, silent: true,
      barWidth: "64%", itemStyle: { color: fade(theme.muted, 0.22) },
      data: reads.map((read) => read.volume) },
  };
}

/**
 * Unseen points that keep the given levels in view, as an axis fits its data and not its level
 * lines. One further from the prices than their whole range is left out: it would flatten them.
 */
export function reachOf(reads: readonly ChartRead[], levels: readonly number[]) {
  const prices = reads.flatMap((read) => [read.low, read.high, read.close])
    .filter((price) => price !== null);
  const [low, high] = [Math.min(...prices), Math.max(...prices)];
  const near = levels.filter((level) => level >= low - (high - low) && level <= high + (high - low));
  return { type: "scatter" as const, id: "reach", name: "reach", silent: true, symbolSize: 0,
    data: near.map((level) => [reads.length - 1, level]) };
}

/** The zoom slider in the page's grays. */
export const sliderOf = (theme: ChartTheme) => ({
  backgroundColor: "transparent", fillerColor: fade(theme.muted, 0.16),
  dataBackground: { lineStyle: { color: theme.axis }, areaStyle: { color: theme.box } },
  selectedDataBackground: { lineStyle: { color: theme.muted }, areaStyle: { color: theme.box } },
  handleStyle: { color: theme.raised, borderColor: theme.muted },
  moveHandleStyle: { color: theme.axis }, brushSelect: false,
  emphasis: { handleStyle: { color: theme.raised, borderColor: theme.ink },
    moveHandleStyle: { color: theme.muted } },
});

/** Room left under the lowest price, larger where volumes are drawn, and above the highest. */
export const priceRoom = (volume: boolean) => [volume ? "20%" : "6%", "8%"];

/** Which sessions the date axis names while ``shown()`` of them are in view, and how. */
export const readTicks = (dates: readonly string[], shown: () => number,
  width: () => number) => ({
  interval: (index: number) => dayTick(dates, index, shown(), width()),
  formatter: (day: string) => dayTickText(day, shown()),
});
