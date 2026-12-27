import { useCallback, useEffect, useRef, type Ref } from "react";
import * as echarts from "echarts/core";
import { CustomChart, LineChart } from "echarts/charts";
import { GridComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import { LabelLayout } from "echarts/features";
import { CanvasRenderer } from "echarts/renderers";
import { useReducedMotion } from "motion/react";
import { TOUCH_READ } from "@/lib/chartRead";
import {
  fade, surfaceOf, useChartTheme, widest, type ChartTheme, type ChartTone,
} from "@/lib/chartTheme";
import { axisTicks } from "@/lib/chartTicks";
import { tooltipBox, tooltipHtml, type TipRow } from "@/lib/chartTooltip";
import { SERIES, type SeriesTone } from "@/lib/colors";
import { known, unitDigits, unitFormat, type ChartUnit, type UnitFormat } from "@/lib/chartUnit";
import { formatDay } from "@/lib/format";
import { chartMotion } from "@/lib/motion";
import { bindPathPointer } from "@/lib/pathPointer";
import { ratioAxis } from "@/lib/ratioAxis";
import { useChart, type ChartHandle } from "@/lib/useChart";
import { cn } from "@/lib/utils";

// LabelLayout keeps the names at the ends of the lines off one another.
echarts.use([LineChart, CustomChart, GridComponent, MarkLineComponent, TooltipComponent,
  LabelLayout, CanvasRenderer]);

type Values = readonly (number | string | null | undefined)[];
export type CompareLine = {
  id: string;
  /** Written at the line's end; a faint line's is only in the hover text. */
  name: string;
  values: Values;
  /** What it stands for, or which one it is among a few (``series1`` …), its name then in ink. */
  tone?: ChartTone | SeriesTone;
  /** The line the chart is about, drawn thicker. */
  strong?: boolean;
  /** One of many in the background: thin and pale. */
  faint?: boolean;
  /** A stand-in or a reference. */
  dashed?: boolean;
};
export type CompareBand = { name: string; low: Values; high: Values };

// Room between the plot and the text beside it, and the most of the width the names take.
const GAP = 8;
const NAMES = 1 / 3;
const FORWARD = "forward";
// Room above the plot, for a marked position's name when it has one.
const TOP = 10;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** Cuts a name off at ``room`` pixels; without it the name is written whole. */
const cut = (room: number | undefined) => ({ width: room, overflow: room ? "truncate" as const
  : "none" as const });
const isBackground = (line: CompareLine) => !!line.faint;

/** One line as an ECharts series, with its name at its end unless it is in the background. */
function lineSeries(line: CompareLine, theme: ChartTheme, surface: string,
  room: number | undefined) {
  const color = theme[line.tone ?? (line.faint ? "muted" : "ink")];
  const width = line.faint ? 1 : line.strong ? 2.25 : 1.5;
  const values = line.values.map(known);
  // A value with none on either side has no line to be part of: it is drawn as a dot.
  const alone = values.map((value, index) => value !== null
    && (values[index - 1] ?? null) === null && (values[index + 1] ?? null) === null);
  const dots = alone.includes(true);
  return {
    type: "line" as const, id: line.id, name: line.name, data: dots
      ? values.map((value, index) => alone[index]
        ? { value, symbol: "circle", symbolSize: line.faint ? 3 : 6 } : { value, symbol: "none" })
      : values,
    symbol: line.faint ? "none" : "circle", symbolSize: 8, showSymbol: dots, showAllSymbol: true, connectNulls: false, silent: true,
    z: line.faint ? 1 : line.strong ? 5 : 4,
    itemStyle: { color, borderColor: surface, borderWidth: line.faint ? 0 : 2 },
    lineStyle: { color, width, opacity: line.faint ? 0.4 : 1,
      type: line.dashed ? "dashed" as const : "solid" as const },
    // The axis pointer emphasizes every line at once, so one in the background ignores it.
    emphasis: line.faint ? { disabled: true } : { lineStyle: { width } },
    ...(line.faint ? {} : {
      endLabel: { show: true, formatter: () => line.name,
        color: line.tone && line.tone in SERIES ? theme.ink : color, fontSize: theme.font,
        fontWeight: 600, distance: GAP, lineHeight: theme.font + 5,
        ...cut(room) },
      labelLayout: { moveOverlap: "shiftY" as const },
    }),
  };
}

/** Counts have no halves: an axis finer than 1 would write one number at two levels. */
const wholeSteps = (axis: ReturnType<typeof ratioAxis>, unit: ChartUnit) =>
  axis && unit === "count" && axis.interval < 1
    ? { ...axis, min: Math.floor(axis.min), max: Math.ceil(axis.max), interval: 1 } : axis;

/** The shaded stretch between two lines, drawn as one shape per run of known values. */
function bandSeries(band: CompareBand, color: string) {
  const rows = band.low.map((low, index) => [index, known(low), known(band.high[index])]);
  const runs: number[][][] = [];
  rows.forEach(([index, low, high], at) => {
    if (low == null || high == null) return;
    const before = rows[at - 1];
    if (!before || before[1] == null || before[2] == null) runs.push([]);
    runs.at(-1)!.push([index!, low, high]);
  });
  return {
    type: "custom" as const, id: "band", name: band.name, silent: true, z: 0,
    data: runs.map((_, index) => [index]), encode: { x: -1, y: -1 },
    renderItem: (params: { dataIndex: number },
      api: { coord: (value: number[]) => number[] }) => {
      const run = runs[params.dataIndex];
      return { type: "polygon", style: { fill: color },
        shape: { points: [...run.map(([x, , high]) => api.coord([x, high])),
          ...run.map(([x, low]) => api.coord([x, low])).reverse()] } };
    },
  };
}

/**
 * Lines on one axis, named at their ends instead of in a legend; names that would meet move apart.
 * Many lines of one kind go in as ``faint``: the one under the pointer comes forward and is named
 * in the hover text. ``base`` is a dashed level kept in view, ``mark`` a dashed position. Missing
 * values break a line. Nothing is computed from the numbers but the axis.
 */
export function CompareChart({ lines, x, label, unit = "ratio", format, formatX, base, mark, band,
  focus, onPick, readAll = false, height = "100%", className, ref }: {
  lines: readonly CompareLine[];
  /** One position a value: days, or offsets such as -10 … 60. */
  x: readonly (string | number)[];
  label: string;
  unit?: ChartUnit;
  format?: UnitFormat;
  /** A position's name in the hover text. */
  formatX?: (value: string) => string;
  base?: number;
  mark?: { x: string | number; label?: string };
  band?: CompareBand;
  /** The line to bring forward, such as the one a list beside the chart points at. */
  focus?: string | null;
  onPick?: (id: string) => void;
  /** The hover text gives every line of the background, not only the one pointed at. */
  readAll?: boolean;
  height?: number | string;
  className?: string;
  ref?: Ref<ChartHandle>;
}) {
  const theme = useChartTheme();
  const still = useReducedMotion();
  const fit = useRef<() => void>(undefined);
  const { element, chart } = useChart(label, ref, () => fit.current?.());
  const hovered = useRef<string | null>(null);
  const pick = useRef(onPick);
  pick.current = onPick;
  const forward = useRef(focus);
  forward.current = focus;
  const drawn = useRef(lines);
  drawn.current = lines;
  /** Draws one line of the background again on top of the others. */
  const bring = useCallback((id: string | null) => {
    const found = drawn.current.find((line) => line.id === id && isBackground(line));
    chart.current?.setOption({ series: [{ id: FORWARD, data: found?.values.map(known) ?? [] }] });
  }, [chart]);

  useEffect(() => {
    const instance = chart.current;
    if (!instance) return;
    const say = format ?? unitFormat(unit);
    const surface = surfaceOf(element.current, theme.surface);
    const positions = x.map(String);
    const all = [...lines.flatMap((line) => line.values),
      ...(band ? [...band.low, ...band.high] : []), base];
    const axis = wholeSteps(ratioAxis(all.map(known)), unit);
    const digits = axis ? unitDigits(unit, axis.interval) : 0;
    const named = lines.filter((line) => !isBackground(line));
    const names = widest(named.map((line) => line.name), theme, 600);
    const left = GAP + (axis
      ? widest([axis.min, axis.max].map((value) => say(value, digits)), theme) : 0);
    const text = { color: theme.muted, fontSize: theme.font };
    const room = () => Math.min(names, Math.floor(instance.getWidth() * NAMES));
    const cutAt = () => room() < names ? room() : undefined;
    const plot = () => ({ left, right: (names ? room() + GAP : 0) + GAP,
      top: TOP + (mark?.label ? theme.font + 4 : 0), bottom: theme.font + 12 });
    const line = { color: theme.muted, type: "dashed" as const, width: 1 };
    const marked = mark ? positions.indexOf(String(mark.x)) : -1;
    const marks = [
      ...(base != null ? [{ yAxis: base, label: { show: false } }] : []),
      ...(mark && marked >= 0 ? [{ xAxis: marked,
        label: { show: !!mark.label, formatter: () => mark.label ?? "", position: "end" as const,
          distance: 4, ...text } }] : []),
    ];
    const head = (index: number) => formatX ? formatX(positions[index])
      : DAY.test(positions[index]) ? formatDay(positions[index], { year: true })
        : positions[index].replace(/^-/, "−");
    const row = (item: CompareLine, index: number): TipRow[] => {
      const value = known(item.values[index]);
      return value === null ? [] : [{ label: item.name, value: say(value), strong: item.strong,
        swatch: theme[item.tone ?? (item.faint ? "muted" : "ink")] }];
    };
    const paths = lines.map((item) => ({ id: item.id, values: item.values.map(known) }));
    // Before the options are set, so the line under the pointer is known when the text is written.
    const release = bindPathPointer(instance, paths, [], positions.length, (id) => {
      const found = lines.find((item) => item.id === id);
      const next = found && isBackground(found) ? found.id : null;
      if (next === hovered.current) return;
      hovered.current = next;
      bring(next ?? forward.current ?? null);
    }, (id) => { if (id) pick.current?.(id); }, () => {
      if (!hovered.current) return;
      hovered.current = null;
      bring(forward.current ?? null);
    });
    instance.setOption({
      ...chartMotion("panel", still), textStyle: { fontFamily: theme.family },
      grid: plot(),
      tooltip: { ...tooltipBox(theme), trigger: "axis",
        axisPointer: { type: "line", animation: false, lineStyle: { color: theme.muted, width: 1 } },
        formatter: (items: { dataIndex: number }[]) => {
          const index = items[0]?.dataIndex ?? 0;
          const pointed = lines.find((item) => item.id === hovered.current);
          const [low, high] = [known(band?.low[index]), known(band?.high[index])];
          return tooltipHtml({ head: head(index), rows: [
            ...named.flatMap((item) => row(item, index)),
            ...(band && low !== null && high !== null
              ? [{ label: band.name, value: `${say(low)} – ${say(high)}` }] : []),
            ...(readAll ? lines.filter(isBackground).flatMap((item) => row(item, index))
              : pointed ? row(pointed, index) : []),
          ] }, theme);
        } },
      xAxis: { type: "category", data: positions, boundaryGap: false, axisTick: { show: false },
        axisLine: { lineStyle: { color: theme.axis } },
        axisLabel: { ...text, hideOverlap: true, ...axisTicks(x, () => {
          const { left: start, right: end } = plot();
          return instance.getWidth() - start - end;
        }) } },
      yAxis: { type: "value", min: axis?.min, max: axis?.max, interval: axis?.interval,
        splitLine: { lineStyle: { color: theme.grid } },
        axisLabel: { ...text, formatter: (value: number) => say(value, digits) } },
      series: [
        ...(band ? [bandSeries(band, fade(theme.muted, 0.18))] : []),
        ...lines.map((item) => lineSeries(item, theme, surface, cutAt())),
        { ...lineSeries({ id: FORWARD, name: "", values: [], tone: "muted", strong: true }, theme,
          surface, undefined), z: 6, endLabel: { show: false }, animation: false },
        // The dashed level and position belong to no line, so they stay when lines change.
        { type: "line", id: "marks", data: [], silent: true,
          markLine: { symbol: "none", silent: true, animation: false, lineStyle: line,
            data: marks } },
      ],
    }, { notMerge: true });
    if (forward.current) bring(forward.current);
    fit.current = () => instance.setOption({ grid: plot(),
      series: named.map((item) => ({ id: item.id, endLabel: cut(cutAt()) })) });
    return () => { release(); hovered.current = null; };
  }, [lines, x, unit, format, formatX, base, mark?.x, mark?.label, band, readAll, theme, still, chart, // eslint-disable-line react-hooks/exhaustive-deps
    element, bring]);
  useEffect(() => bring(focus ?? null), [focus, bring]);

  return <div ref={element} role="img" aria-label={label} data-compare-chart={lines.length}
    style={{ height, ...TOUCH_READ }} className={cn("w-full min-w-0", className)} />;
}
