import { candleStyle, provisionalStyle } from "@/lib/candles";
import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import * as echarts from "echarts/core";
import { CandlestickChart, CustomChart, ScatterChart } from "echarts/charts";
import { GridComponent, MarkLineComponent, ToolboxComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { useReducedMotion } from "motion/react";
import { benchmarkName, pct, yearLabel, type Candle } from "@/lib/analysis";
import { referenceMarks } from "@/components/analysis/ReferenceMarks";
import { CHART_FONT, usePalette } from "@/lib/colors";
import { formatPrice } from "@/lib/format";
import { saveChart } from "@/lib/useChart";
import { tooltipStyle, tooltipHtml, type TipRow } from "@/lib/chartTooltip";

echarts.use([CandlestickChart, CustomChart, ScatterChart, GridComponent, TooltipComponent, MarkLineComponent, ToolboxComponent, CanvasRenderer]);

/** The fields of a year's candle the chart draws; the sector's are optional. */
export type YearCandle = Pick<Candle, "year" | "current" | "status" | "start_date" | "end_date" | "change"
  | "high_change" | "low_change" | "open" | "close" | "benchmark_change" | "excess">
  & Partial<Pick<Candle, "sector_change" | "sector_excess">>;

/** The icon of ECharts' own save button, which would save the dark theme's colors. */
const SAVE_ICON = "path://M4.7,22.9L29.3,45.5L54.7,23.4M4.6,43.6L4.6,58L53.8,58L53.8,43.6M29.2,45.1L29.2,0";

/**
 * One candle per year for the chosen month or interval, drawn from a common
 * zero: the open is 0%, the close is the change, the wicks are the period's
 * high and low relative to the open (all computed by the server). The
 * benchmark's change over the same dates is a gray dash. The year in progress
 * is hollow and labelled. The toolbox saves the chart as PNG.
 */
export function YearCandles({
  candles,
  cross,
  benchmark,
  sector,
  title,
  height = 300,
}: {
  candles: YearCandle[];
  cross: boolean;
  benchmark: string | null;
  sector?: string | null;
  title: string;
  height?: number;
}) {
  const { t, i18n } = useTranslation();
  const element = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const reduce = useReducedMotion();
  const palette = usePalette();
  const { up: UP, down: DOWN, ink: INK, muted: MUTED } = palette;

  useEffect(() => {
    if (!element.current) return;
    const instance = echarts.init(element.current, undefined, { renderer: "canvas" });
    chart.current = instance;
    const resize = new ResizeObserver(() => instance.resize());
    resize.observe(element.current);
    return () => {
      resize.disconnect();
      instance.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    const instance = chart.current;
    if (!instance) return;
    const shown = candles.filter((candle) => candle.change != null || !candle.current);
    const labels = shown.map((candle) => yearLabel(candle, cross) + (candle.status === "in_progress" ? "*" : ""));
    const percent = (value: number) => pct(value, Math.abs(value) < 0.1 ? 1 : 0);
    const data = shown.map((candle) => {
      if (candle.change == null) return { value: ["-", "-", "-", "-"] };
      const close = Number(candle.change);
      const value = [0, close, Number(candle.low_change ?? Math.min(0, close)), Number(candle.high_change ?? Math.max(0, close))];
      return candle.status === "in_progress"
        ? { value, itemStyle: provisionalStyle }
        : { value };
    });
    instance.setOption(
      {
        animation: !reduce,
        animationDuration: 250,
        grid: { left: 8, right: 56, top: 30, bottom: 28, containLabel: false },
        toolbox: {
          left: 4,
          top: 0,
          itemSize: 14,
          iconStyle: { borderColor: MUTED },
          feature: { mySave: { show: true, title: t("ui.analysis.save_png"), icon: SAVE_ICON,
            onclick: () => saveChart(instance, element.current, title.replace(/[^\w\-]+/g, "_")) } },
        },
        tooltip: {
          ...tooltipStyle(palette),
          trigger: "axis",
          axisPointer: { type: "shadow" },
          formatter: (items: { dataIndex: number }[]) => {
            const candle = shown[items[0]?.dataIndex ?? -1];
            if (!candle) return "";
            const head = yearLabel(candle, cross) + (candle.status === "in_progress" ? ` · ${t("ui.analysis.status.in_progress")}` : "");
            if (candle.change == null) return tooltipHtml({ head, notes: [t(`ui.analysis.status.${candle.status}`)] }, palette);
            const rows: TipRow[] = [
              { label: title, value: pct(candle.change, 2), tone: candle.change, swatch: Number(candle.change) >= 0 ? UP : DOWN, strong: true },
              { label: `${t("ui.analysis.col.open")} → ${t("ui.analysis.col.close")}`, value: `${formatPrice(candle.open)} → ${formatPrice(candle.close)}` },
              { label: `${t("ui.analysis.col.high")} / ${t("ui.analysis.col.low")}`, value: `${pct(candle.high_change, 1)} / ${pct(candle.low_change, 1)}` },
            ];
            if (benchmark && candle.benchmark_change != null)
              rows.push({ label: benchmarkName(benchmark), value: pct(candle.benchmark_change, 2), tone: candle.benchmark_change, swatch: INK },
                { label: t("ui.analysis.col.excess"), value: pct(candle.excess, 2), tone: candle.excess });
            if (sector && candle.sector_change != null)
              rows.push({ label: sector, value: pct(candle.sector_change, 2), tone: candle.sector_change, swatch: MUTED },
                { label: t("ui.analysis.sector.col.excess"), value: pct(candle.sector_excess, 2), tone: candle.sector_excess });
            return tooltipHtml({ head, date: [candle.start_date, candle.end_date], rows }, palette);
          },
        },
        xAxis: {
          type: "category",
          data: labels,
          axisLine: { lineStyle: { color: palette.axis } },
          axisTick: { show: false },
          axisLabel: { color: MUTED, fontSize: CHART_FONT },
        },
        yAxis: {
          type: "value",
          position: "right",
          splitLine: { lineStyle: { color: palette.grid } },
          axisLabel: { color: MUTED, fontSize: CHART_FONT, formatter: percent },
        },
        series: [
          {
            type: "candlestick",
            name: title,
            barMaxWidth: 28,
            data,
            itemStyle: candleStyle(palette),
            markLine: { symbol: "none", silent: true, label: { show: false }, lineStyle: { color: INK, width: 1, opacity: 0.5 }, data: [{ yAxis: 0 }] },
          },
          ...(benchmark ? [referenceMarks(benchmarkName(benchmark), shown.map((candle) => candle.benchmark_change), palette)] : []),
          ...(sector ? [referenceMarks(sector, shown.map((candle) => candle.sector_change), palette, true)] : []),
        ],
      },
      { notMerge: true },
    );
  }, [candles, cross, benchmark, sector, title, reduce, t, i18n.language, palette]);

  return <div ref={element} style={{ height }} className="w-full" role="img" aria-label={title} />;
}
