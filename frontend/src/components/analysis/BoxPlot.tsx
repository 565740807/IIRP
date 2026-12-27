import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import * as echarts from "echarts/core";
import { BoxplotChart, ScatterChart } from "echarts/charts";
import { GridComponent, TooltipComponent, ToolboxComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { pct } from "@/lib/analysis";
import { CHART_FONT, usePalette } from "@/lib/colors";
import { tooltipStyle, tooltipHtml } from "@/lib/chartTooltip";
import type { Schemas } from "@/lib/api-client";
import type { LegendItem } from "@/components/ui/chart-frame";

echarts.use([BoxplotChart, ScatterChart, GridComponent, TooltipComponent, ToolboxComponent, CanvasRenderer]);
export type BoxGroup = {
  key: string;
  label: string;
  stats: Schemas["DistributionStatistics"];
  benchmark?: Schemas["DistributionStatistics"];
  points: { id: string; label: string; value: string | null | undefined; current?: boolean }[];
};

/**
 * The legend of every box chart: the box, up and down points, the current
 * year (a diamond in the up or down color, so its swatch shows both) and the
 * benchmark box when drawn.
 */
export function boxLegend(t: (key: string) => string,
  { current = false, benchmark }: { current?: boolean; benchmark?: string } = {}): LegendItem[] {
  return [
    { key: "box", label: t("ui.chart.middle_half"), mark: "box" },
    { key: "up", label: t("ui.chart.up"), mark: "point", color: "var(--up)" },
    { key: "down", label: t("ui.chart.down"), mark: "point", color: "var(--down)" },
    ...(current
      ? [{ key: "current", label: t("ui.chart.current_year"), mark: "diamond" as const }] : []),
    ...(benchmark
      ? [{ key: "benchmark", label: benchmark, mark: "box" as const, color: "var(--muted-foreground)" }] : []),
  ];
}

/** Whiskers, quartiles and outliers come from Python; points retain their identity. */
export function BoxPlot({ groups, title, selected, onSelect, onGroup, height = 250, compact = false, benchmarkLabel }: {
  groups: BoxGroup[]; title: string; selected?: string | null; onSelect?: (id: string) => void;
  onGroup?: (key: string) => void; height?: number; compact?: boolean; benchmarkLabel?: string;
}) {
  const { t, i18n } = useTranslation();
  const element = useRef<HTMLDivElement>(null);
  const colors = usePalette();
  useEffect(() => {
    if (!element.current) return;
    const chart = echarts.init(element.current);
    const box = (s: BoxGroup["stats"]) => s.n ? [s.whisker_low, s.q25, s.median, s.q75, s.whisker_high].map(Number) : ["-", "-", "-", "-", "-"];
    chart.setOption({
      animation: false,
      grid: { left: compact ? 4 : 12, right: compact ? 4 : 64, top: compact ? 5 : 30, bottom: compact ? 6 : 32 },
      toolbox: compact ? undefined : { left: 4, top: 0, feature: { saveAsImage: { title: t("ui.analysis.save_png"), name: title, pixelRatio: 2 } } },
      tooltip: { ...tooltipStyle(colors), trigger: "item", formatter: (item: { seriesType: string; seriesName: string; dataIndex: number; data: { label?: string; group?: string; value: number[] } }) => {
        if (item.seriesType === "scatter") {
          const value = item.data.value[1];
          const owner = groups.find((g) => g.key === item.data.group)?.label ?? title;
          return tooltipHtml({ head: item.data.label ?? "", rows: [{ label: owner, value: pct(value, 2), tone: value, strong: true }] }, colors);
        }
        const g = groups[item.dataIndex];
        const s = item.seriesName === benchmarkLabel ? g.benchmark! : g.stats;
        return tooltipHtml({ head: `${g.label} · ${item.seriesName}`, rows: [
          { label: t("ui.analysis.col.median"), value: pct(s.median, 2), tone: s.median, strong: true },
          { label: t("ui.analysis.col.quartiles"), value: `${pct(s.q25, 2)} – ${pct(s.q75, 2)}` },
          { label: t("ui.analysis.box.whiskers"), value: `${pct(s.whisker_low, 2)} – ${pct(s.whisker_high, 2)}` },
          { label: "N", value: String(s.n) },
        ] }, colors);
      } },
      xAxis: { type: "category", data: groups.map((g) => g.label), show: !compact, axisTick: { show: false }, axisLabel: { color: colors.muted, fontSize: CHART_FONT, hideOverlap: true } },
      yAxis: { type: "value", position: "right", show: !compact, axisLabel: { color: colors.muted, formatter: (v: number) => pct(v) }, splitLine: { lineStyle: { color: colors.grid } } },
      series: [
        { type: "boxplot", name: t("ui.analysis.box.sample"), data: groups.map((g) => ({ value: box(g.stats), itemStyle: { color: colors.box, borderColor: colors.ink, borderWidth: 1.5 } })), boxWidth: compact ? [12, 24] : [16, 45] },
        ...(benchmarkLabel ? [{ type: "boxplot", name: benchmarkLabel, data: groups.map((g) => box(g.benchmark ?? { n: 0 } as BoxGroup["stats"])), boxWidth: [10, 30], itemStyle: { color: colors.surface, borderColor: colors.muted, opacity: 0.65 } }] : []),
        { type: "scatter", name: t("ui.analysis.box.observations"), z: 5, data: groups.flatMap((g, index) => g.points.filter((p) => p.value != null).map((p, i) => ({
          value: [index, Number(p.value)], id: p.id, label: p.label, group: g.key,
          symbolOffset: [((i % 7) - 3) * (compact ? 2 : 4), 0],
          symbol: p.current ? "diamond" : "circle",
          symbolSize: selected === p.id ? 12 : compact ? 4 : 6,
          itemStyle: { color: Number(p.value) >= 0 ? colors.up : colors.down, opacity: selected && selected !== p.id ? 0.2 : 0.8, borderColor: colors.ink, borderWidth: selected === p.id || (!p.current && g.stats.outliers?.some((v) => Number(v) === Number(p.value))) ? 1.5 : 0 },
        }))) },
      ],
    });
    chart.on("click", (raw) => {
      const item = raw as unknown as { seriesType: string; dataIndex: number; data: { id: string; group: string } };
      if (item.seriesType === "scatter") { onSelect?.(item.data.id); onGroup?.(item.data.group); }
      else onGroup?.(groups[item.dataIndex].key);
    });
    const observer = new ResizeObserver(() => chart.resize()); observer.observe(element.current);
    return () => { observer.disconnect(); chart.dispose(); };
  }, [groups, title, selected, onSelect, onGroup, compact, benchmarkLabel, t, i18n.language, colors]);
  return <div ref={element} style={{ height }} className="w-full" role="img" aria-label={title} />;
}
