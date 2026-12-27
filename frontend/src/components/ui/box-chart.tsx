import { useEffect, useRef, type Ref } from "react";
import * as echarts from "echarts/core";
import { CustomChart, ScatterChart } from "echarts/charts";
import { GridComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { useTranslation } from "react-i18next";
import type { Schemas } from "@/lib/api-client";
import { nearestMark, TOUCH_READ } from "@/lib/chartRead";
import { fade, surfaceOf, useChartTheme, widest } from "@/lib/chartTheme";
import { tooltipBox, tooltipHtml } from "@/lib/chartTooltip";
import { known, unitFormat, type ChartUnit, type UnitFormat } from "@/lib/chartUnit";
import { useChart, type ChartHandle } from "@/lib/useChart";
import { cn } from "@/lib/utils";

echarts.use([CustomChart, ScatterChart, GridComponent, MarkLineComponent, TooltipComponent,
  CanvasRenderer]);

export type BoxStats = Pick<Schemas["DistributionStatistics"],
  "n" | "whisker_low" | "q25" | "median" | "q75" | "whisker_high">;
export type BoxRow = {
  key: string;
  name: string;
  /** A second, smaller line under the name: how many rose, the mean. Give the rows its height. */
  note?: string;
  stats: BoxStats;
  /** Each observation, drawn as a point on its row; ``current`` is the one still running. */
  points?: readonly { id: string; name: string; value: number | string | null | undefined;
    current?: boolean }[];
};

const BOX = 16;
const MEDIAN = [3, 20] as const;
const EDGE = 10;
// The most of the width the names take; a longer one wraps.
const NAMES = 0.34;
// With a second line under them they may take a little more before they wrap.
const NOTED = 0.42;
// Points of one row are spread over this many lines, this far apart, so equal ones stay apart.
const SPREAD = 5;
const SPREAD_PX = 3;

/**
 * Distributions as one row each: the middle half as a box, the median as a thick line and the
 * whiskers as a thin one, all from the server, with the median's number at the right and a dashed
 * zero. The chart is as tall as its rows.
 */
export function BoxChart({ groups, label, unit = "ratio", format, rowHeight = 34, selected,
  onSelect, onGroup, className, ref }: {
  groups: readonly BoxRow[];
  label: string;
  unit?: ChartUnit;
  format?: UnitFormat;
  rowHeight?: number;
  /** The chosen point. */
  selected?: string | null;
  onSelect?: (id: string) => void;
  onGroup?: (key: string) => void;
  className?: string;
  ref?: Ref<ChartHandle>;
}) {
  const { t } = useTranslation();
  const theme = useChartTheme();
  const fit = useRef<() => void>(undefined);
  const { element, chart } = useChart(label, ref, () => fit.current?.());
  const picks = useRef({ onSelect, onGroup });
  picks.current = { onSelect, onGroup };

  useEffect(() => {
    const instance = chart.current;
    if (!instance) return;
    const say = format ?? unitFormat(unit);
    const surface = surfaceOf(element.current, theme.surface);
    const text = { color: theme.muted, fontSize: theme.font };
    const rows = groups.map(({ stats }) => stats.n ? [stats.whisker_low, stats.q25, stats.median,
      stats.q75, stats.whisker_high].map(known) : null);
    const points = groups.flatMap((group, row) => (group.points ?? []).flatMap((point, at) => {
      const value = known(point.value);
      return value === null ? [] : [{ ...point, value, row, group: group.key,
        shift: ((at % SPREAD) - (SPREAD - 1) / 2) * SPREAD_PX }];
    }));
    const medianOf = (row: number) => rows[row]?.[2] ?? null;
    const shown = (row: number) => {
      const median = medianOf(row);
      return median === null ? "—" : say(median, 1);
    };
    const values = [0, ...points.map((point) => point.value),
      ...rows.flatMap((row) => row ?? [])].filter((value): value is number => value !== null);
    const [low, high] = [Math.min(...values), Math.max(...values)];
    const pad = (high - low) * 0.03 || 1;
    const widestName = widest(groups.flatMap((group) => [group.name, group.note ?? ""]), theme);
    // The names start at the left edge, in a column as wide as the longest up to its share.
    const names = () => {
      const most = Math.floor(instance.getWidth() * (groups.some((group) => group.note) ? NOTED : NAMES));
      const wraps = widestName + 1 > most;
      const width = Math.min(widestName + 1, most);
      return { width: wraps ? width : undefined, overflow: wraps ? "break" as const : "none" as const, margin: width + EDGE };
    };
    const boxTip = (row: number) => {
      const { name, stats } = groups[row];
      const pair = (from: BoxStats["q25"], to: BoxStats["q75"]) => {
        const [start, end] = [known(from), known(to)];
        return start === null || end === null ? "—" : `${say(start)} – ${say(end)}`;
      };
      const median = medianOf(row);
      return tooltipHtml({ head: name, rows: [
        { label: t("ui.chart.box.median"), value: median === null ? "—" : say(median),
          tone: median, strong: true },
        { label: t("ui.chart.box.quartiles"), value: pair(stats.q25, stats.q75) },
        { label: t("ui.chart.box.whiskers"), value: pair(stats.whisker_low, stats.whisker_high) },
        { label: "N", value: String(stats.n) },
      ] }, theme);
    };
    const category = { type: "category" as const, inverse: true, axisLine: { show: false },
      axisTick: { show: false }, splitLine: { show: false },
      data: groups.map((group) => group.key) };
    instance.setOption({
      animation: false, textStyle: { fontFamily: theme.family },
      grid: { left: 0, right: 0, top: 0, bottom: 0, containLabel: true },
      tooltip: { ...tooltipBox(theme), trigger: "item", formatter: (item: {
        seriesId: string; dataIndex: number }) => {
        if (item.seriesId !== "points") return boxTip(item.dataIndex);
        const point = points[item.dataIndex];
        return tooltipHtml({ head: point.name, rows: [{ label: groups[point.row].name,
          value: say(point.value), tone: point.value, strong: true }] }, theme);
      } },
      xAxis: { type: "value", show: false, min: low - pad, max: high + pad },
      yAxis: [
        { ...category, axisLabel: { ...text, color: theme.ink, align: "left", ...names(),
          rich: { note: { color: theme.muted, fontSize: theme.font, fontFamily: theme.family, lineHeight: theme.font * 1.4 } },
          formatter: (_key: string, row: number) => {
            const group = groups[row];
            return group?.note ? `${group.name}{note|\n${group.note}}` : group?.name ?? "";
          } } },
        { ...category, position: "right", axisLabel: { ...text, margin: EDGE,
          formatter: (_key: string, row: number) => groups[row] ? shown(row) : "",
          color: (_key: unknown, row: number) => {
            const median = medianOf(row) ?? 0;
            return median > 0 ? theme.up : median < 0 ? theme.down : theme.ink;
          } } },
      ],
      series: [
        { type: "custom", id: "boxes", z: 2, data: groups.map((_, row) => [0, row]),
          cursor: onGroup ? "pointer" : "default",
          renderItem: (params: { dataIndex: number; coordSys: { x: number; width: number } },
            api: { coord: (value: number[]) => number[] }) => {
            const row = rows[params.dataIndex];
            const middle = api.coord([0, params.dataIndex])[1];
            const at = (value: number) => api.coord([value, params.dataIndex])[0];
            // The whole row answers the pointer, not only the box.
            const target = { type: "rect", style: { fill: "transparent" }, shape: {
              x: params.coordSys.x, y: middle - rowHeight / 2,
              width: params.coordSys.width, height: rowHeight } };
            if (!row || row.some((value) => value === null)) return target;
            const [start, q25, median, q75, end] = (row as number[]).map(at);
            const bar = (x: number, width: number, height: number, r: number, fill: string) => ({
              type: "rect", style: { fill },
              shape: { x, y: middle - height / 2, width, height, r } });
            return { type: "group", children: [target,
              bar(start, end - start, 2, 0, fade(theme.muted, 0.6)),
              bar(q25, Math.max(1, q75 - q25), BOX, 4, fade(theme.muted, 0.35)),
              bar(median - MEDIAN[0] / 2, MEDIAN[0], MEDIAN[1], 1.5, theme.ink)] };
          },
          markLine: { symbol: "none", silent: true, animation: false, label: { show: false },
            lineStyle: { color: theme.muted, type: "dashed", width: 1 }, data: [{ xAxis: 0 }] } },
        { type: "scatter", id: "points", z: 5, cursor: onSelect ? "pointer" : "default",
          data: points.map((point) => ({
            value: [point.value, point.row], symbolOffset: [0, point.shift],
            symbol: point.current ? "diamond" : "circle",
            symbolSize: point.id === selected ? 12 : point.current ? 9 : 6,
            itemStyle: { color: point.value < 0 ? theme.down : theme.up,
              opacity: selected && point.id !== selected ? 0.25 : 0.8,
              borderColor: point.id === selected ? theme.ink : surface,
              borderWidth: point.id === selected ? 2 : 0.5 },
          })) },
      ],
    }, { notMerge: true });
    fit.current = () => instance.setOption({ yAxis: [{ axisLabel: names() }, {}] });
    // A click anywhere on a row: the point nearest to it, else the row.
    const click = ({ offsetX, offsetY }: { offsetX: number; offsetY: number }) => {
      const near = nearestMark(points.map((point) => {
        const [x, y] = instance.convertToPixel({ xAxisIndex: 0, yAxisIndex: 0 },
          [point.value, point.row]) as number[];
        return { point, x, y: y + point.shift };
      }), offsetX, offsetY, rowHeight / 2);
      const group = near?.point.group ?? groups[Math.floor(offsetY / rowHeight)]?.key;
      if (near) picks.current.onSelect?.(near.point.id);
      if (group) picks.current.onGroup?.(group);
    };
    instance.getZr().on("click", click);
    return () => { instance.getZr()?.off("click", click); };
  }, [groups, unit, format, rowHeight, selected, !!onSelect, !!onGroup, theme, t, chart, element]); // eslint-disable-line react-hooks/exhaustive-deps

  return <div ref={element} role="img" aria-label={label} data-box-chart={groups.length}
    style={{ height: groups.length * rowHeight, ...TOUCH_READ }}
    className={cn("w-full min-w-0", className)} />;
}
