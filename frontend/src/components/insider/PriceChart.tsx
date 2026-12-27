import { candleStyle } from "@/lib/candles";
import { useEffect, useImperativeHandle, useMemo, useRef, type Ref } from "react";
import * as echarts from "echarts/core";
import { BarChart, CandlestickChart, LineChart, ScatterChart } from "echarts/charts";
import {
  DataZoomComponent, GridComponent, MarkAreaComponent, MarkLineComponent, MarkPointComponent,
  TooltipComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { useReducedMotion } from "motion/react";
import { useTranslation } from "react-i18next";
import { locale } from "@/i18n";
import { CHART_FONT, usePalette, type ChartInks } from "@/lib/colors";
import { bindFinger, nearestMark, TOUCH_READ } from "@/lib/chartRead";
import { surfaceOf, type ChartTheme, type ChartTone } from "@/lib/chartTheme";
import { escapeHtml, tooltipBox } from "@/lib/chartTooltip";
import { insideZoom, useCoarsePointer } from "@/lib/chartTouch";
import type { ChartLayer, LayerPoint } from "@/lib/entityExtensions";
import { formatDay, formatDayRange, formatEt } from "@/lib/format";
import { withToday, type TodayCandle } from "@/lib/todayCandle";
import { saveChart, type ChartHandle } from "@/lib/useChart";
import { cn } from "@/lib/utils";
import {
  POINT_SHAPES, dayPoints, layerSeries, levelLabels, pointsText, trackMarks,
  type TrackMark,
} from "./chartLayers";
import {
  lineOf, priceRoom, reachOf, readText, readTicks, readings, sameRead, sliderOf, trendTone, volumeOf,
  type ChartRead,
} from "./chartReading";
import { groupMarks, groupSize, markMode, type MarkGroup, type MarkMode } from "./markDensity";

echarts.use([CandlestickChart, LineChart, BarChart, ScatterChart, GridComponent, TooltipComponent,
  MarkLineComponent, MarkAreaComponent, MarkPointComponent, DataZoomComponent, CanvasRenderer]);

export type Bar = { date: string; open?: string | null; high?: string | null; low?: string | null; close?: string | null; volume?: string | null };
export type Marker = { id: string; date: string; price: number; side: "buy" | "sell"; size: number; label: string };
export type DayLine = { date: string; label: string };
/** A line of the candle's hover text for a day, such as an insider trade on it. */
export type DayNote = { date: string; side: "buy" | "sell"; text: string };
// Hover lines shown per candle or merged trade mark; more are counted.
const NOTES_SHOWN = 4;
/** A shaded stretch of sessions: the n sessions before or after a day. */
export type Band = { start: string; end: string; label: string;
  tone: keyof Pick<ChartInks, "before" | "after" | "published" | "focus"> };
// Height of one day-line label row above the plot.
const LABEL_ROW = 18;
// Pixels between two levels below which their labels would overlap.
const LEVEL_ROW = CHART_FONT + 4;
// The plot's side margins; the price axis is on the right.
const GRID_LEFT = 8;
const GRID_RIGHT = 56;
// Height of the band under the candles that merged trade marks sit in, and its gap above.
const BAND = 30;
const BAND_GAP = 6;
// Heights of the purchase and sale rows in the band, from its bottom (0) to its top (1).
const BAND_ROW = { buy: 0.7, sell: 0.3 } as const;
// Room a merged mark needs across its period to print its count beside it, in pixels.
const COUNT_ROOM = 22;
// Height of the track of optional features' dated points under the candles, and its gap above.
const TRACK = 30;
const TRACK_GAP = 4;

// The one empty list an unset list prop stands for: a new one on each render would read as
// changed and redraw the whole chart, closing its hover text.
const NONE: never[] = [];

/**
 * How the chart of components/ui reads: the page's own colors, a line instead of candles, and a
 * session's prices anywhere over it, also by dragging a finger. Without it the chart is as before.
 */
export type Reading = {
  theme: ChartTheme;
  kind: "line" | "candles";
  /** The line's color; by its first and last close when not given. */
  tone?: ChartTone;
  /** Takes the session read, instead of the chart's own hover text; ``null`` once it ends. */
  onRead?: (read: ChartRead | null) => void;
  label: string;
  ref?: Ref<ChartHandle>;
};

/** The provisional candle's hover text: in the session, or a close awaiting the daily update. */
export function todayLabel(today: TodayCandle, t: (key: string, values?: Record<string, unknown>) => string) {
  const state = today.state === "intraday"
    ? t("ui.price_refresh.today.intraday", { time: formatEt(today.quoted_at ?? today.fetched_at, { date: false }) })
    : t("ui.price_refresh.today.closing", { day: formatDay(today.date, { year: false }) });
  return today.complete ? state : `${state}<br/>${t("ui.price_refresh.today.price_only")}`;
}

/**
 * Daily candles in the up/down colors with insider buys and sells on top:
 * triangles up in the up color for purchases, down in the down color for
 * sales, sized by amount. Clicking a marker reports its row. Where the marks
 * would cover the candles in view (see ``markMode``), each side's trades of a
 * day, week or month merge into one smaller triangle in a band under the
 * candles, sized by their count, listing them on hover; zooming or resizing
 * decides again. Layers' dated points sit in a track between the candles and the
 * band, shown only while a point is drawn: one mark per day and shape, the day's
 * points on hover, and a click hands them to their layers.
 */
export function PriceChart({
  bars,
  markers = NONE,
  lines = NONE,
  bands = NONE,
  layers = NONE,
  notes = NONE,
  height = 300,
  selected,
  onSelect,
  zoom = false,
  today,
  overnight,
  reading,
}: {
  bars: Bar[];
  markers?: Marker[];
  lines?: DayLine[];
  bands?: Band[];
  layers?: readonly ChartLayer[];
  notes?: readonly DayNote[];
  /** Pixels, or a CSS length such as "100%" to fill a box of known height. */
  height?: number | string;
  selected?: string | null;
  onSelect?: (id: string) => void;
  zoom?: boolean;
  /** The current session's provisional candle, drawn dashed and faint after the saved bars. */
  today?: TodayCandle | null;
  /** The latest overnight trade: a dashed level with its label, never a candle. */
  overnight?: { price: number; label: string } | null;
  reading?: Reading;
}) {
  const { t } = useTranslation();
  const element = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const reduce = useReducedMotion();
  const palette = usePalette();
  const theme = reading?.theme;
  const { up: UP, down: DOWN } = theme ?? palette;
  const INK = (theme ?? palette).ink;
  const kind = reading?.kind ?? "candles";
  const tone = reading?.tone;
  const own = !!reading?.onRead;
  const coarse = useCoarsePointer();
  const report = useRef(reading?.onRead);
  report.current = reading?.onRead;
  // The sessions a position on the axis stands for, and the one last reported.
  const reads = useRef<ChartRead[]>([]);
  const reported = useRef<ChartRead | null>(null);
  // Where the pointer or finger that reads the chart is; a redraw reads the same place again.
  const held = useRef<{ x: number; y: number } | null>(null);
  // Where the mouse stands over the chart, also on the marks under the prices; never a finger.
  const mouse = useRef<{ x: number; y: number } | null>(null);
  const select = useRef(onSelect);
  select.current = onSelect;
  // Under a finger a tap near a trade's mark picks it (below), so a hit is not reported twice.
  const tapped = useRef(false);
  tapped.current = coarse && !!theme;
  // Redraws the trade marks and level labels once the axes are laid out, resized or zoomed.
  const relayout = useRef<() => void>(undefined);
  // The zoomed stretch, in percent of the sessions.
  const zoomed = useRef({ start: 0, end: 100 });
  // Hands a clicked day of the track to its layers.
  const pickDay = useRef<(day: string) => void>(undefined);
  const dates = useMemo(() => withToday(bars, today).dates, [bars, today]);
  const levelPrice = overnight?.price ?? null;
  const levelLabel = overnight?.label ?? "";
  const marks = useMemo(() => trackMarks(layers, dates), [layers, dates]);

  useEffect(() => {
    if (!element.current) return;
    const instance = echarts.init(element.current, undefined, { renderer: "canvas" });
    chart.current = instance;
    const resize = new ResizeObserver(() => {
      // Hidden, it has no size; it keeps its layout for when it shows again.
      if (!element.current?.clientWidth) return;
      instance.resize();
      relayout.current?.();
    });
    resize.observe(element.current);
    instance.on("datazoom", (event) => {
      // The inside zoom reports in a batch, the slider directly.
      const { batch } = event as { batch?: { start?: number; end?: number }[] };
      const { start, end } = batch?.[0] ?? (event as { start?: number; end?: number });
      if (start != null && end != null) zoomed.current = { start, end };
      relayout.current?.();
    });
    // The position the axis pointer stands on; none once the pointer has left.
    instance.getZr().on("mousemove", ({ offsetX, offsetY, event }) => {
      held.current = { x: offsetX, y: offsetY };
      mouse.current = (event as { zrByTouch?: boolean } | undefined)?.zrByTouch
        ? null : { x: offsetX, y: offsetY };
    });
    instance.getZr().on("globalout", () => { mouse.current = null; });
    instance.on("updateAxisPointer", (event) => {
      const { axesInfo } = event as { axesInfo?: { axisDim: string; value: number }[] };
      const at = axesInfo?.find((axis) => axis.axisDim === "x")?.value;
      if (at == null) held.current = null;
      const read = at == null ? null : reads.current[at] ?? null;
      if (!report.current || sameRead(read, reported.current)) return;
      reported.current = read;
      report.current(read);
    });
    instance.on("click", (event) => {
      const { id, day } = (event.data as { id?: string; day?: string } | undefined) ?? {};
      if (day) pickDay.current?.(day);
      else if (id && !tapped.current) select.current?.(id);
    });
    return () => {
      resize.disconnect();
      instance.dispose();
      chart.current = null;
    };
  }, []);

  const readable = !!reading;
  useEffect(() => readable && element.current && chart.current
    ? bindFinger(element.current, chart.current) : undefined, [readable]);
  useImperativeHandle(reading?.ref, () => ({
    save: () => saveChart(chart.current, element.current, reading?.label ?? ""),
  }), [reading?.label]);

  useEffect(() => {
    const instance = chart.current;
    if (!instance) return;
    const { shown } = withToday(bars, today);
    const look = theme ?? { ...palette, font: CHART_FONT };
    const surface = theme ? surfaceOf(element.current, theme.surface) : palette.surface;
    const line = kind === "line";
    reads.current = theme ? readings(bars, shown) : [];
    const index = new Map(dates.map((day, position) => [day, position]));
    // A trade on a non-session day sits on the next session's candle.
    const place = (day: string) => dates.find((value) => value >= day) ?? dates.at(-1);
    const number = new Intl.NumberFormat(locale(), { maximumFractionDigits: 2 });
    const shownLines = lines.filter((line) => place(line.date));
    const dayNotes = new Map<string, DayNote[]>();
    for (const note of notes) {
      const day = note.date >= dates[0] ? place(note.date) : undefined;
      if (day) dayNotes.set(day, [...(dayNotes.get(day) ?? []), note]);
    }
    const sideMark = (side: DayNote["side"]) =>
      `<span style="color:${side === "buy" ? UP : DOWN}">${side === "buy" ? "▲" : "▼"}</span>`;
    const noteLine = (note: DayNote) => `<br/>${sideMark(note.side)} ${escapeHtml(note.text)}`;
    const noteText = (day: string) => {
      const found = dayNotes.get(day) ?? [];
      const more = found.length > NOTES_SHOWN ? `<br/>+${found.length - NOTES_SHOWN}` : "";
      return found.slice(0, NOTES_SHOWN).map(noteLine).join("") + more;
    };
    const layerInk = { up: UP, down: DOWN, neutral: INK };
    const layered = layerSeries(layers, dates, layerInk, look.font, undefined, surface);
    // Trade marks on the sessions they sit on.
    const placed = markers.flatMap((marker) => {
      const day = place(marker.date);
      return day ? [{ ...marker, date: day }] : [];
    });
    const banded = placed.length > 0;
    const triangle = (side: "buy" | "sell") => ({
      type: "scatter" as const,
      z: 5,
      symbol: "triangle",
      symbolRotate: side === "buy" ? 0 : 180,
      symbolSize: (_value: unknown, params: { data?: { size?: number } }) => params.data?.size ?? 10,
      itemStyle: { color: side === "buy" ? UP : DOWN, borderColor: surface, borderWidth: 1, opacity: 0.9 },
      emphasis: { scale: 1.3 },
    });
    const picked = { borderColor: INK, borderWidth: 2.5, opacity: 1 };
    // A triangle per trade at its price, unless the marks are merged into the band.
    const series = (side: "buy" | "sell", merged: boolean) => ({
      ...triangle(side),
      id: side,
      name: side,
      data: merged ? [] : placed
        .filter((marker) => marker.side === side)
        .map((marker) => ({
          id: marker.id,
          value: [marker.date, marker.price],
          size: marker.size,
          label: marker.label,
          itemStyle: marker.id === selected ? picked : undefined,
        })),
    });
    // A merged mark's hover text: its side, count and days, then its first trades.
    const groupLabel = ({ members, side }: MarkGroup) => {
      const days = members.map((item) => item.date).sort();
      const count = escapeHtml(t(`ui.chart.marks.${side}`, { count: members.length }));
      const head = `${sideMark(side)} ${count} · ${formatDayRange([days[0], days.at(-1)!])}`;
      const listed = members.slice(0, NOTES_SHOWN).map((item) => item.label).join("<br/>");
      const more = members.length > NOTES_SHOWN ? `<br/>+${members.length - NOTES_SHOWN}` : "";
      return `${head}<br/>${listed}${more}`;
    };
    // One triangle per side and period in the band under the candles, sized by its trades.
    const bandSeries = (side: "buy" | "sell", groups: readonly MarkGroup[]) => ({
      ...triangle(side),
      id: `band:${side}`,
      name: side,
      xAxisIndex: 1,
      yAxisIndex: 1,
      data: groups.filter((group) => group.side === side).map((group) => ({
        id: group.members[0].id,
        value: [group.date, BAND_ROW[side]],
        size: groupSize(group.members.length, group.slot),
        label: groupLabel(group),
        // Beside the mark when its period has room for it.
        count: group.members.length > 1 && group.slot >= COUNT_ROOM
          ? String(group.members.length) : "",
        itemStyle: group.members.some((item) => item.id === selected) ? picked : undefined,
      })),
      label: {
        show: true, position: "right" as const, distance: 1, color: look.muted,
        fontSize: look.font - 2,
        formatter: (params: { data?: { count?: string } }) => params.data?.count ?? "",
      },
    });
    const bottom = zoom ? 44 : 24;
    const tracked = marks.length > 0;
    // Up from the axis: the band of merged trade marks, the track of points, the candles.
    const trackBottom = (merged: boolean) => bottom + (merged ? BAND + BAND_GAP : 0);
    const priceBottom = (merged: boolean) =>
      trackBottom(merged) + (tracked ? TRACK + TRACK_GAP : 0);
    // The track's grid and axes follow the candles' and, when shown, the band's.
    const trackAt = banded ? 2 : 1;
    const trackGrid = (merged: boolean) => ({ left: GRID_LEFT, right: GRID_RIGHT,
      bottom: trackBottom(merged), height: TRACK });
    // The day labels go under the lowest grid shown.
    const trackAxis = (merged: boolean) => ({ axisLabel: { show: !merged } });
    // The grids, axes and mark series for a mode: merged marks take the band under the candles.
    const marking = (mode: MarkMode, bar: number) => {
      const merged = mode !== "trade";
      const groups = merged ? groupMarks(placed, mode, dates, bar) : [];
      const option = {
        grid: [
          { bottom: priceBottom(merged) },
          { left: GRID_LEFT, right: GRID_RIGHT, bottom, height: merged ? BAND : 1 },
          ...(tracked ? [trackGrid(merged)] : []),
        ],
        xAxis: [{ axisLabel: { show: !merged && !tracked } }, { show: merged },
          ...(tracked ? [trackAxis(merged)] : [])],
        series: [series("buy", merged), series("sell", merged),
          bandSeries("buy", groups), bandSeries("sell", groups)],
      };
      return { groups, option };
    };
    // One mark per day and shape in its row of the track; hovering lists the day's points.
    const heading = (day: string) => t("ui.chart.points.heading", { day: formatDay(day) });
    const trackSeries = {
      type: "scatter" as const,
      id: "points",
      name: "points",
      xAxisIndex: trackAt,
      yAxisIndex: trackAt,
      cursor: layers.some((layer) => layer.points?.length && layer.onPoint) ? "pointer" : "default",
      emphasis: { scale: 1.3 },
      data: marks.map((mark) => {
        const shape = POINT_SHAPES[mark.shape];
        return {
          value: [mark.date, shape.row],
          day: mark.date,
          symbol: shape.symbol,
          symbolSize: shape.size,
          itemStyle: { color: palette[mark.tone], borderColor: surface, borderWidth: 1 },
          label: pointsText(heading(mark.date), dayPoints(marks, mark.date), palette),
        };
      }),
    };
    pickDay.current = (day) => {
      const found = dayPoints(marks, day);
      layers.forEach((layer, at) => {
        const own: LayerPoint[] = found.filter((item) => item.layer === at).map((item) => item.point);
        if (own.length) layer.onPoint?.(day, own);
      });
    };
    // The sessions in view, as indexes of ``dates``.
    const inView = () => {
      const { start, end } = zoomed.current;
      const last = dates.length - 1;
      return [Math.round((start / 100) * last), Math.round((end / 100) * last)];
    };
    const plotWidth = () => instance.getWidth() - GRID_LEFT - GRID_RIGHT;
    const viewMode = () => {
      const [from, to] = inView();
      const shownDays = new Set(placed.map((marker) => index.get(marker.date)!)
        .filter((at) => at >= from && at <= to));
      const bars = to - from + 1;
      const bar = plotWidth() / bars;
      return { mode: markMode(shownDays.size, bars, plotWidth()), bar, bars, from, to };
    };
    // Drawn afresh below, the chart shows every session again.
    zoomed.current = { start: 0, end: 100 };
    const first = banded ? viewMode() : null;
    const initial = first ? marking(first.mode, first.bar) : null;
    const merged = !!first && first.mode !== "trade";
    const trading = theme ? volumeOf(reads.current, theme,
      1 + (initial ? 1 : 0) + (tracked ? 1 : 0)) : null;
    const viewed = () => { const [from, to] = inView(); return to - from + 1; };
    const zoomAxes = [0, ...(initial ? [1] : []), ...(tracked ? [trackAt] : [])];
    const axisLabel = { color: look.muted, fontSize: look.font, hideOverlap: true,
      formatter: (value: string) => value.slice(5),
      ...(theme ? readTicks(dates, viewed, plotWidth) : {}) };
    // Under a read chart the pointer's session is marked over the prices only; the marks in the
    // band and the track keep their own hover text.
    const unread = theme ? { tooltip: { trigger: "item" as const } } : {};
    const noPointer = theme ? { axisPointer: { show: false } } : {};
    const marksOf = (day: string) => placed.filter((marker) => marker.date === day);
    const readTip = (day: string) => {
      const read = reads.current[index.get(day) ?? -1];
      if (!read || !theme) return "";
      const listed = dayNotes.has(day) ? noteText(day) : marksOf(day).slice(0, NOTES_SHOWN)
        .map((marker) => `<br/>${sideMark(marker.side)} ${marker.label}`).join("");
      const state = shown && read.provisional ? todayLabel(shown, t).split("<br/>")[0] : null;
      return readText(read, state, listed.replace(/^<br\/>/, ""), theme, t);
    };
    instance.setOption(
      {
        ...(theme ? { textStyle: { fontFamily: theme.family } } : {}),
        animation: !reduce,
        animationDuration: 250,
        // Day-line labels sit above the plot, one row each, so none lies on a candle.
        grid: [
          { left: GRID_LEFT, right: GRID_RIGHT, top: 12 + LABEL_ROW * shownLines.length,
            bottom: priceBottom(false), containLabel: false, ...initial?.option.grid[0] },
          ...(initial ? [{ ...initial.option.grid[1], ...unread }] : []),
          ...(tracked ? [{ ...trackGrid(merged), ...unread }] : []),
        ],
        tooltip: theme ? {
          ...tooltipBox(theme),
          trigger: own ? "item" as const : "axis" as const,
          formatter: (params: { data?: { label?: string } } | { axisValue: string }[]) =>
            Array.isArray(params) ? readTip(params[0]?.axisValue ?? "") : params.data?.label ?? "",
        } : {
          trigger: "item",
          confine: true,
          formatter: (params: { seriesType?: string; data?: { label?: string; value?: unknown[] } | unknown[]; name?: string; dataIndex?: number }) => {
            if (params.seriesType === "scatter") return (params.data as { label?: string })?.label ?? "";
            const item = params.data as { value?: unknown[] } | unknown[];
            const value = (Array.isArray(item) ? item : item?.value) as (string | number)[] | undefined;
            if (!Array.isArray(value)) return "";
            const [, open, close, low, high] = value;
            const head = shown && params.dataIndex === bars.length ? `${params.name} · ${todayLabel(shown, t)}` : params.name;
            const [o, h, l, c] = [open, high, low, close]
              .map((item) => number.format(Number(item)));
            const day = noteText(String(params.name));
            return `${head}<br/>O ${o} · H ${h}<br/>L ${l} · C ${c}${day}`;
          },
        },
        xAxis: [
          {
            type: "category",
            data: dates,
            boundaryGap: true,
            axisLine: { lineStyle: { color: look.axis } },
            axisTick: { show: false },
            axisLabel: { ...axisLabel, show: !tracked, ...initial?.option.xAxis[0].axisLabel },
            ...(theme ? { axisPointer: { show: true, type: "line", snap: true, animation: false,
              triggerTooltip: !own, label: { show: false },
              lineStyle: { color: theme.muted, type: "solid", width: 1 } } } : {}),
          },
          // The band's sessions, labelled in place of the candles' while it is shown.
          ...(initial ? [{
            type: "category" as const, gridIndex: 1, data: dates, boundaryGap: true,
            ...initial.option.xAxis[1], axisLine: { lineStyle: { color: look.axis } },
            axisTick: { show: false }, axisLabel, ...noPointer,
          }] : []),
          ...(tracked ? [{
            type: "category" as const, gridIndex: trackAt, data: dates, boundaryGap: true,
            axisLine: { show: false }, axisTick: { show: false },
            axisLabel: { ...axisLabel, ...trackAxis(merged).axisLabel }, ...noPointer,
          }] : []),
        ],
        yAxis: [
          {
            type: "value",
            scale: true,
            position: "right",
            splitLine: { lineStyle: { color: look.grid } },
            axisLabel: { color: look.muted, fontSize: look.font },
            ...(theme ? { splitNumber: 4, boundaryGap: priceRoom(!!trading) } : {}),
          },
          // The band's two rows, purchases above sales.
          ...(initial ? [{ type: "value" as const, gridIndex: 1, min: 0, max: 1, show: false }]
            : []),
          // The track's rows, squares on top.
          ...(tracked ? [{ type: "value" as const, gridIndex: trackAt, min: 0, max: 1, show: false }]
            : []),
          ...(trading ? [trading.axis] : []),
        ],
        dataZoom: zoom ? [
          { ...insideZoom(coarse), xAxisIndex: zoomAxes },
          { type: "slider", xAxisIndex: zoomAxes, height: 18, bottom: 6,
            borderColor: "transparent", showDetail: false, ...(theme ? sliderOf(theme) : {}) },
        ] : [],
        series: [
          {
            ...(line ? lineOf(reads.current, theme![tone ?? trendTone(reads.current)], surface) : {
            type: "candlestick" as const,
            name: "price",
            data: [
              ...bars.map((bar) => [Number(bar.open), Number(bar.close), Number(bar.low), Number(bar.high)]),
              // The session not yet saved as a daily bar: dashed and faint, display only.
              ...(shown ? [shown.complete ? {
                value: [Number(shown.open), Number(shown.close), Number(shown.low), Number(shown.high)],
                itemStyle: { opacity: 0.55, borderType: "dashed" as const, borderWidth: 1.5 },
              } : "-"] : []),
            ],
            itemStyle: candleStyle({ up: UP, down: DOWN, surface }),
            }),
            markLine: shownLines.length || levelPrice != null
              ? {
                  symbol: "none",
                  silent: true,
                  animation: false,
                  lineStyle: { color: INK, type: "dashed", width: 1 },
                  data: [...(levelPrice != null ? [{
                    name: levelLabel,
                    yAxis: levelPrice,
                    lineStyle: { color: look.muted, type: "dashed" as const, width: 1 },
                    label: {
                      formatter: "{b}", color: INK, fontSize: look.font, position: "insideEndTop" as const,
                      backgroundColor: surface, padding: [1, 4], borderRadius: 3,
                    },
                  }] : []), ...shownLines.map((line, row) => ({
                    name: line.label,
                    xAxis: index.get(place(line.date)!),
                    // Horizontal, at the top end of the line; a later line's label one row higher.
                    label: {
                      formatter: "{b}", color: INK, fontSize: look.font, position: "end", distance: 4 + LABEL_ROW * row,
                      backgroundColor: surface, padding: [1, 4], borderRadius: 3,
                    },
                  }))],
                }
              : undefined,
            // Shaded windows sit behind the candles; their names are in the legend under the chart.
            markArea: bands.length
              ? {
                  silent: true,
                  data: bands.filter((band) => place(band.start) && place(band.end)).map((band) => [
                    { name: band.label, xAxis: index.get(place(band.start)!), itemStyle: { color: palette[band.tone] } },
                    { xAxis: index.get(place(band.end)!) },
                  ]),
                  label: { show: false },
                }
              : undefined,
          },
          ...(initial ? initial.option.series : [series("buy", false), series("sell", false)]),
          ...layered,
          ...(tracked ? [trackSeries] : []),
          ...(trading ? [trading.series] : []),
          ...(theme ? [reachOf(reads.current, [...(levelPrice != null ? [levelPrice] : []),
            ...layers.flatMap((layer) => (layer.levels ?? []).map((level) => level.price))])] : []),
          // Without an open, high and low, only the latest price is marked.
          ...(shown && !shown.complete && !line ? [{
            type: "scatter" as const,
            name: "today",
            z: 4,
            symbol: "circle",
            symbolSize: 9,
            itemStyle: { color: surface, borderColor: INK, borderWidth: 1.5, borderType: "dashed" as const },
            data: [{ value: [shown.date, Number(shown.close)], label: `${shown.date} · ${todayLabel(shown, t)}<br/>C ${number.format(Number(shown.close))}` }],
          }] : []),
        ],
      },
      { notMerge: true },
    );
    // The browser suite's build counts full redraws, so its tests can tell one from a rerender.
    if (import.meta.env.VITE_E2E_FEATURES === "1" && element.current) {
      element.current.dataset.draws = String(Number(element.current.dataset.draws ?? 0) + 1);
    }
    // Where two levels' labels would overlap depends on the drawn price scale.
    const relabel = layers.some((layer) => layer.levels?.length) ? () => {
      const y = (price: number) => Number(instance.convertToPixel({ yAxisIndex: 0 }, price));
      const labels = levelLabels(layers, y, LEVEL_ROW, layerInk);
      instance.setOption({ series: layerSeries(layers, dates, layerInk, look.font, labels, surface) });
    } : undefined;
    // Whether the trade marks in view cover the candles depends on the drawn width and zoom;
    // they are redrawn when the mode changes or merged marks gain or lose room for their counts.
    const keyOf = (mode: MarkMode, groups: readonly MarkGroup[]) =>
      `${mode}:${(groups[0]?.slot ?? 0) >= COUNT_ROOM}`;
    let drawn = first && initial && keyOf(first.mode, initial.groups);
    const remark = () => {
      const view = viewMode();
      const next = marking(view.mode, view.bar);
      const key = keyOf(view.mode, next.groups);
      if (key !== drawn) {
        drawn = key;
        instance.setOption(next.option);
      }
      // The marks and candles in view, for tests and readers of the page.
      const node = element.current;
      if (!node) return;
      const seen = ({ date }: { date: string }) =>
        index.get(date)! >= view.from && index.get(date)! <= view.to;
      const count = (view.mode === "trade" ? placed : next.groups).filter(seen).length;
      Object.assign(node.dataset, { markMode: view.mode, marks: `${count}`, bars: `${view.bars}`,
        plotBottom: `${priceBottom(view.mode !== "trade")}` });
    };
    if (!banded) {
      for (const name of ["markMode", "marks", "bars"]) delete element.current?.dataset[name];
      // The candles' distance from the chart's bottom edge, for tests and readers of the page.
      if (element.current) element.current.dataset.plotBottom = `${priceBottom(false)}`;
    }
    relayout.current = () => {
      if (banded) remark();
      relabel?.();
    };
    relayout.current();
    // A redraw drops the pointer's line and text: another stock or a new quote is read in place.
    if (theme && held.current) instance.dispatchAction({ type: "updateAxisPointer",
      currTrigger: "mousemove", ...held.current });
    // The text of a mark under a mouse that stands still goes with a redraw too: read it again.
    if (mouse.current) {
      const { x, y } = mouse.current;
      instance.getZr().handler.dispatch("mousemove", { zrX: x, zrY: y, offsetX: x, offsetY: y });
    }
    if (!theme || !coarse || !banded) return;
    const tap = ({ offsetX, offsetY }: { offsetX: number; offsetY: number }) => {
      const { mode, bar } = viewMode();
      const drawnAt = (id: string, axis: number, value: [string, number]) => {
        const [x, y] = instance.convertToPixel({ xAxisIndex: axis, yAxisIndex: axis }, value);
        return { id, x, y };
      };
      const found = nearestMark(mode === "trade"
        ? placed.map((marker) => drawnAt(marker.id, 0, [marker.date, marker.price]))
        : groupMarks(placed, mode, dates, bar).map((group) =>
          drawnAt(group.members[0].id, 1, [group.date, BAND_ROW[group.side]])), offsetX, offsetY);
      if (found) select.current?.(found.id);
    };
    instance.getZr().on("click", tap);
    return () => { instance.getZr()?.off("click", tap); };
  }, [bars, markers, lines, bands, layers, notes, selected, reduce, zoom, today, t, UP, DOWN, INK, palette,
    dates, marks, levelPrice, levelLabel, theme, kind, tone, own, coarse]);

  return <>
    <div ref={element} style={{ height, ...(reading ? TOUCH_READ : {}) }} className="w-full"
      role="img" aria-label={reading?.label} data-kind={reading?.kind}
      data-today-candle={today && withToday(bars, today).shown ? today.state : undefined}
      data-points={marks.length || undefined} />
    {marks.length > 0 && <PointList marks={marks} />}
  </>;
}

/** The names of the shaded windows, one swatch each, under the chart. */
export function BandLegend({ bands, className }: { bands: Band[]; className?: string }) {
  const palette = usePalette();
  if (!bands.length) return null;
  return (
    <ul className={cn("flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground", className)} data-band-legend>
      {bands.map((band) => (
        <li key={`${band.tone}-${band.start}`} className="inline-flex items-center gap-1.5">
          <span className="inline-block size-3 rounded-sm border border-black/10 dark:border-white/20" style={{ background: palette[band.tone] }} aria-hidden />
          {band.label}
        </li>
      ))}
    </ul>
  );
}

/** The track's points as text, one line per day, for readers that cannot see the chart. */
function PointList({ marks }: { marks: readonly TrackMark[] }) {
  const { t } = useTranslation();
  const days = [...new Set(marks.map((mark) => mark.date))];
  return (
    <ul className="sr-only" aria-label={t("ui.chart.points.track")} data-point-list>
      {days.map((day) => (
        <li key={day}>
          {t("ui.chart.points.heading", { day: formatDay(day) })}:{" "}
          {dayPoints(marks, day).map(({ point }) => point.label).join("; ")}
        </li>
      ))}
    </ul>
  );
}
