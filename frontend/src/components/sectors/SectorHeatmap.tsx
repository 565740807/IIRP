import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import * as echarts from "echarts/core";
import { TreemapChart } from "echarts/charts";
import { TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { useReducedMotion } from "motion/react";
import { tooltipColors } from "@/lib/chartTooltip";
import { CHART_FONT, labelOn, mix, usePalette } from "@/lib/colors";
import { formatDay, formatSignedRatio } from "@/lib/format";
import { isDark } from "@/lib/theme";
import { periodChange, periodWeight, type Period, type PricedRow } from "@/lib/sectors";

echarts.use([TreemapChart, TooltipComponent, CanvasRenderer]);

/**
 * Treemap of the sectors or industry groups for one period. Tile area is the
 * backend's weight; color is the direction (the up or down color, mixed from
 * a neutral tile) and, by depth, the size of the change relative to the
 * largest one shown. Labels take white or dark text, whichever reads better.
 * A tile chooses its row; the chosen one has a border.
 */
export function SectorHeatmap({ items, period, chosen, onSelect, name, label }: {
  items: PricedRow[]; period: Period; chosen: string | null; onSelect: (id: string) => void; name: (id: string) => string; label: string;
}) {
  const { t } = useTranslation();
  const element = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const reduce = useReducedMotion();
  const colors = usePalette();
  const select = useRef(onSelect);
  select.current = onSelect;

  useEffect(() => {
    if (!element.current) return;
    const instance = echarts.init(element.current, undefined, { renderer: "canvas" });
    chart.current = instance;
    const resize = new ResizeObserver(() => instance.resize());
    resize.observe(element.current);
    instance.on("click", (event) => {
      const id = (event.data as { row?: string } | undefined)?.row;
      if (id) select.current(id);
    });
    return () => { resize.disconnect(); instance.dispose(); chart.current = null; };
  }, []);

  useEffect(() => {
    const instance = chart.current;
    if (!instance) return;
    const values = items.map((item) => periodChange(item, period).value).filter((value): value is string => value != null).map(Number);
    const largest = Math.max(...values.map(Math.abs), 0);
    const data = items.map((item) => {
      const change = periodChange(item, period);
      const value = change.value == null ? null : Number(change.value);
      const weight = periodWeight(item, period);
      const share = value == null || largest === 0 ? 0 : 0.3 + 0.7 * Math.abs(value) / largest;
      const color = value == null || value === 0 ? colors.tile : mix(colors.tile, value > 0 ? colors.up : colors.down, share);
      return {
        name: name(item.id),
        etf: item.etf,
        row: item.id,
        // Tiles without a change keep the smallest area.
        value: weight ?? 0.2,
        change: value,
        start: change.start_date,
        end: change.end_date,
        itemStyle: { color, borderColor: item.id === chosen ? colors.ink : colors.surface, borderWidth: 2, gapWidth: 2 },
        label: { color: labelOn(color, colors) },
      };
    });
    instance.setOption({
      animation: !reduce,
      animationDurationUpdate: reduce ? 0 : 400,
      tooltip: {
        ...tooltipColors(colors),
        confine: true,
        formatter: (params: { data?: { name: string; etf: string; change: number | null; start?: string | null; end?: string | null } }) => {
          const item = params.data;
          if (!item) return "";
          const basis = item.start && item.end ? `<br/>${t("ui.sectors.basis_close", { start: formatDay(item.start, { year: true }), end: formatDay(item.end, { year: true }) })}` : "";
          return `${item.name} · ${item.etf}<br/><b>${item.change == null ? "—" : formatSignedRatio(item.change, 2)}</b>${basis}`;
        },
      },
      series: [{
        type: "treemap",
        roam: false,
        nodeClick: false,
        breadcrumb: { show: false },
        width: "100%",
        height: "100%",
        top: 0,
        left: 0,
        squareRatio: 1,
        label: {
          show: true,
          formatter: (params: { data?: { name: string; etf: string; change: number | null } }) => {
            const item = params.data;
            return item ? `{name|${item.name}}\n{etf|${item.etf}}\n{change|${item.change == null ? "—" : formatSignedRatio(item.change, 2)}}` : "";
          },
          rich: {
            name: { fontSize: 13, fontWeight: 600, lineHeight: 18 },
            // On the dark theme's middle tones a fainter line could not be read.
            etf: { fontSize: CHART_FONT, lineHeight: 16, opacity: isDark() ? 1 : 0.85 },
            change: { fontSize: 15, fontWeight: 700, lineHeight: 22 },
          },
        },
        upperLabel: { show: false },
        data,
      }],
    }, { notMerge: false });
  }, [items, period, chosen, reduce, t, name, colors]);

  return <div ref={element} data-sector-heatmap className="min-h-105 w-full flex-1" role="img" aria-label={t("ui.sectors.heatmap_label", { level: label, period: t(`ui.sectors.period.${period}`) })}/>;
}
