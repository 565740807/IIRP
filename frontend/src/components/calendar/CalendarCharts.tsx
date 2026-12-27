import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import * as echarts from "echarts/core";
import { MarkAreaComponent } from "echarts/components";
import { pct } from "@/lib/analysis";
import type { CalendarResult, CalendarWindow } from "@/lib/calendarEvents";
import { TOUCH_READ } from "@/lib/chartRead";
import { fade, useChartTheme } from "@/lib/chartTheme";
import { tooltipBox, tooltipHtml } from "@/lib/chartTooltip";
import { formatDay } from "@/lib/format";
import { eventAxes, useEventChart } from "@/components/events/eventChart";
import { CompareChart, type CompareLine } from "@/components/ui/compare-chart";

echarts.use([MarkAreaComponent]);

/**
 * Every complete window's path from the close before it (thin), the server's median (thick) and
 * middle half (band), and a running window apart. Offset 0 is the close before the window; offset
 * n is its n-th session.
 */
export function CalendarPathChart({ result, title }: { result: CalendarResult; title: string }) {
  const { t } = useTranslation();
  const { x, lines, band } = useMemo(() => {
    const points = result.path;
    const whole = (values: (number | null)[]) => [0, ...values];
    const drawn: CompareLine[] = result.windows.map((window) => ({
      id: window.label, values: whole(window.path.slice(0, points.length)),
      ...(window.running ? { name: t("ui.analysis.calendar.detail.path_running", { label: window.label }), tone: "accent" as const, dashed: true }
        : { name: window.label, faint: true }) }));
    drawn.push({ id: "median", name: t("ui.analysis.calendar.detail.path_median"), tone: "ink", strong: true,
      values: whole(points.map((point) => point.median)) });
    return { x: [0, ...points.map((point) => point.offset)], lines: drawn, band: { name: t("ui.analysis.calendar.detail.path_band"),
      low: whole(points.map((point) => point.q25)), high: whole(points.map((point) => point.q75)) } };
  }, [result, t]);
  return <div data-calendar-path data-path-count={result.windows.length} className="flex h-72 flex-col">
    <CompareChart label={title} x={x} lines={lines} band={band} base={0} unit="ratio"
      formatX={(offset) => t("ui.analysis.calendar.detail.offset", { offset })} /></div>;
}

/**
 * One window's daily candles with three sessions on each side, as changes from the close before
 * the window (the dashed zero line). The window is shaded; closed weekdays and the options
 * expiration are marked above the candles.
 */
export function CalendarKline({ window }: { window: CalendarWindow }) {
  const { t, i18n } = useTranslation();
  const theme = useChartTheme();
  const name = t("ui.analysis.calendar.detail.kline", { label: window.label });
  const element = useEventChart({ name, deps: [window, t, i18n.language, theme], option: () => {
    const bars = window.bars;
    const candles = bars?.candles ?? [];
    const dates = candles.map((candle) => candle.date);
    const first = bars?.lead ?? 0;
    const last = first + window.sessions - 1;
    const top = Math.max(...candles.map((candle) => candle.high ?? candle.close ?? 0));
    // A mark's candle: its own day, or the next session when the market was closed that day.
    const marks = (bars?.marks ?? []).flatMap((mark) => {
      const index = dates.findIndex((day) => day >= mark.date);
      return index < 0 ? [] : [{ index, mark }];
    });
    const axes = eventAxes(theme, dates.map((day) => formatDay(day, { year: false })));
    return {
      ...axes,
      animation: false,
      yAxis: { ...axes.yAxis, scale: true },
      tooltip: {
        ...tooltipBox(theme), trigger: "axis", axisPointer: { type: "shadow" },
        formatter: (items: { dataIndex: number }[]) => {
          const index = items[0]?.dataIndex ?? -1;
          const candle = candles[index];
          if (!candle) return "";
          const notes = marks.filter((item) => item.index === index).map((item) =>
            `${formatDay(item.mark.date, { year: false })} · ${t(`ui.analysis.calendar.detail.mark.${item.mark.kind}`)}`);
          return tooltipHtml({ head: index < first || index > last ? t("ui.analysis.calendar.detail.outside")
            : t("ui.analysis.calendar.detail.offset", { offset: index - first + 1 }), date: candle.date, rows: [
            { label: t("ui.analysis.calendar.detail.close"), value: pct(candle.close, 2), tone: candle.close, strong: true },
            { label: `${t("ui.analysis.col.high")} / ${t("ui.analysis.col.low")}`, value: `${pct(candle.high, 2)} / ${pct(candle.low, 2)}` },
          ], notes }, theme);
        },
      },
      series: [
        {
          type: "candlestick", barMaxWidth: 16,
          data: candles.map((candle) => candle.close == null ? ["-", "-", "-", "-"]
            : [candle.open ?? candle.close, candle.close, candle.low ?? candle.close, candle.high ?? candle.close]),
          itemStyle: { color: theme.surface, color0: theme.down, borderColor: theme.up, borderColor0: theme.down },
          markArea: { silent: true, itemStyle: { color: fade(theme.neutral, 0.16) }, data: [[{ xAxis: first }, { xAxis: last }]] },
          markLine: { symbol: "none", silent: true, label: { show: false },
            data: [{ yAxis: 0, lineStyle: { color: theme.ink, opacity: 0.45, type: "dashed" as const, width: 1 } }] },
        },
        ...(marks.length ? [{
          type: "scatter" as const, symbol: "triangle", symbolRotate: 180, symbolSize: 7, silent: true,
          itemStyle: { color: theme.muted },
          data: marks.map(({ index }) => [index, top + Math.abs(top) * 0.08 + 0.002]),
        }] : []),
      ],
    };
  } });
  return <div ref={element} data-calendar-kline={window.label} style={TOUCH_READ} className="h-64 w-full" role="img" aria-label={name} />;
}
