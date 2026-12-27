import { useEffect, type Ref } from "react";
import * as echarts from "echarts/core";
import { CandlestickChart, CustomChart, LineChart, ScatterChart } from "echarts/charts";
import { GridComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { pct } from "@/lib/analysis";
import type { ChartTheme } from "@/lib/chartTheme";
import { useChart, type ChartHandle } from "@/lib/useChart";

echarts.use([CandlestickChart, CustomChart, LineChart, ScatterChart, GridComponent, TooltipComponent, MarkLineComponent, CanvasRenderer]);

/**
 * A chart of the event pages: drawn again when ``deps`` change, never made anew. ``onClick`` gets
 * the place of the mark clicked; ``bindPointer`` reads the pointer over the whole plot itself.
 */
export function useEventChart({ name, ref, option, deps, onClick, bindPointer }: {
  /** Of the saved picture. */
  name: string;
  ref?: Ref<ChartHandle>;
  option: () => echarts.EChartsCoreOption;
  deps: unknown[];
  onClick?: (index: number) => void;
  bindPointer?: (chart: echarts.ECharts) => () => void;
}) {
  const { element, chart } = useChart(name.replace(/[^\p{L}\p{N}-]+/gu, "_"), ref);
  useEffect(() => {
    chart.current?.setOption(option(), { notMerge: true });
  }, deps); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const instance = chart.current;
    if (!instance || !onClick) return;
    const click = (item: unknown) => onClick((item as { dataIndex: number }).dataIndex);
    instance.on("click", click);
    return () => { instance.off("click", click); };
  }, [onClick]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (chart.current) return bindPointer?.(chart.current); }, deps); // eslint-disable-line react-hooks/exhaustive-deps
  return element;
}

export const percentAxis = (value: number) => pct(value, Math.abs(value) < 0.1 ? 1 : 0);

/** A day of the window as an axis has room for it: "−5", "0", "+5". */
export const axisOffset = (offset: number) => offset > 0 ? `+${offset}` : offset < 0 ? `−${-offset}` : "0";

/** The two axes of a chart of changes: values at the right, days or events below. */
export function eventAxes(theme: ChartTheme, labels: string[], more: object = {}) {
  const text = { color: theme.muted, fontSize: theme.font };
  return {
    textStyle: { fontFamily: theme.family },
    grid: { left: 8, right: 56, top: 12, bottom: theme.font + 14 },
    xAxis: { type: "category", data: labels, axisLine: { lineStyle: { color: theme.axis } },
      axisTick: { show: false }, axisLabel: { ...text, hideOverlap: true }, ...more },
    yAxis: { type: "value", position: "right", splitLine: { lineStyle: { color: theme.grid } },
      axisLabel: { ...text, formatter: percentAxis } },
  };
}

/** Short strokes beside each candle: the market dashed, the sector dotted. */
export function strokes(theme: ChartTheme, name: string, values: (string | null | undefined)[], sector = false) {
  return {
    type: "custom" as const, name, z: 5,
    data: values.map((value, index) => [index, value == null ? "-" : Number(value)]),
    renderItem: (_params: unknown, api: { value: (dimension: number) => number | string; coord: (value: number[]) => number[] }) => {
      const value = api.value(1);
      if (value === "-" || !Number.isFinite(Number(value))) return null;
      const [x, y] = api.coord([Number(api.value(0)), Number(value)]);
      return { type: "line" as const, shape: { x1: x - 10, x2: x + 10, y1: y, y2: y },
        style: { stroke: sector ? theme.muted : theme.ink, lineWidth: 2, lineDash: sector ? [1, 3] : [5, 3] } };
    },
  };
}
