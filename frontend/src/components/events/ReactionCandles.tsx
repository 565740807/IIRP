import type { Ref } from "react";
import { useTranslation } from "react-i18next";
import { useReducedMotion } from "motion/react";
import { benchmarkName, pct } from "@/lib/analysis";
import { provisionalStyle } from "@/lib/candles";
import { eventHeading, sessionLabel, type EventResult } from "@/lib/events";
import { eventAxes, strokes, useEventChart } from "@/components/events/eventChart";
import { TOUCH_READ } from "@/lib/chartRead";
import { useChartTheme } from "@/lib/chartTheme";
import { tooltipBox, tooltipHtml, type TipRow } from "@/lib/chartTooltip";
import type { ChartHandle } from "@/lib/useChart";
import { formatDay } from "@/lib/format";

/**
 * Main chart A: one candle per event, the reaction day R drawn from the
 * previous close C(R−1) = 0. The open is the gap, the body runs open → close,
 * the wicks are the day's high and low. The color is the reaction (up or
 * down against C(R−1)). Ordered by date; the benchmark's reaction day is a gray dash.
 */
export function ReactionCandles({ result, benchmark, showSector = true, title, selected, onSelect, ref }: { result: EventResult; benchmark: string | null; showSector?: boolean; title: string; selected: string | null; onSelect: (id: string) => void; ref?: Ref<ChartHandle> }) {
  const { t, i18n } = useTranslation();
  const reduce = useReducedMotion();
  const theme = useChartTheme();
  const { up: UP, down: DOWN } = theme;
  const element = useEventChart({ name: title, ref, deps: [result, benchmark, showSector, selected, reduce, t, i18n.language, theme], option: () => {
    const rows = result.rows;
    const labels = rows.map((row) => (row.fiscal_year ? `${String(row.fiscal_year).slice(2)}Q${row.fiscal_quarter}` : row.date.slice(0, 7)));
    const data = rows.map((row) => {
      const candle = row.reaction_candle;
      if (!candle) return { value: ["-", "-", "-", "-"] };
      const open = Number(candle.open ?? 0);
      const close = Number(candle.close);
      // Color uses only the reaction against the previous close.
      const color = close >= 0 ? UP : DOWN;
      // Body shape follows the reaction direction; unfinished sessions add dashes.
      const body = close >= 0 ? theme.surface : color;
      return {
        value: [open, close, Number(candle.low ?? Math.min(open, close)), Number(candle.high ?? Math.max(open, close))],
        itemStyle: { color: body, color0: body, borderColor: color, borderColor0: color,
          ...(candle.provisional ? provisionalStyle : {}),
          borderWidth: selected === row.id ? 3 : 1.5, opacity: selected && selected !== row.id ? 0.2 : 1 },
      };
    });
    return {
      animation: !reduce,
      animationDuration: 250,
      tooltip: {
        ...tooltipBox(theme),
        trigger: "axis",
        axisPointer: { type: "shadow" },
        formatter: (items: { dataIndex: number }[]) => {
          const row = rows[items[0]?.dataIndex ?? -1];
          if (!row) return "";
          const head = eventHeading(row);
          const date = row.announced_at ?? row.date;
          const session = `${sessionLabel(row.session)} · ${t("ui.events.window.reaction")} ${formatDay(row.reaction_date)}`;
          const candle = row.reaction_candle;
          if (!candle) return tooltipHtml({ head, date, notes: [session, t("ui.events.no_reaction_yet")] }, theme);
          const lines: TipRow[] = [
            { label: t("ui.events.window.reaction"), value: pct(candle.close, 2), tone: candle.close, swatch: Number(candle.close) >= 0 ? UP : DOWN, strong: true },
            { label: t("ui.events.window.gap"), value: pct(candle.open, 2), tone: candle.open },
            { label: `${t("ui.analysis.col.high")} / ${t("ui.analysis.col.low")}`, value: `${pct(candle.high, 2)} / ${pct(candle.low, 2)}` },
          ];
          const paired = row.windows.reaction?.benchmark;
          if (benchmark && paired != null) lines.push({ label: benchmarkName(benchmark), value: pct(paired, 2), tone: paired, swatch: theme.ink });
          const sector = showSector ? result.sector?.symbol : null;
          if (sector && row.windows.reaction?.sector != null)
            lines.push({ label: sector, value: pct(row.windows.reaction.sector, 2), tone: row.windows.reaction.sector, swatch: theme.muted },
              { label: t("ui.analysis.sector.col.excess"), value: pct(row.windows.reaction.sector_excess, 2), tone: row.windows.reaction.sector_excess });
          const notes = candle.provisional ? [session, t("ui.today.tag_tip")] : [session];
          return tooltipHtml({ head, date, rows: lines, notes }, theme);
        },
      },
      ...eventAxes(theme, labels),
      series: [
        {
          type: "candlestick",
          name: title,
          barMaxWidth: 22,
          data,
          markLine: { symbol: "none", silent: true, label: { show: false }, lineStyle: { color: theme.ink, width: 1, opacity: 0.5 }, data: [{ yAxis: 0 }] },
        },
        ...(benchmark ? [strokes(theme, benchmarkName(benchmark), rows.map((row) => row.windows.reaction?.benchmark))] : []),
        ...(showSector && result.sector?.symbol ? [strokes(theme, result.sector.symbol, rows.map((row) => row.windows.reaction?.sector), true)] : []),
      ],
    };
  }, onClick: (index) => { const row = result.rows[index]; if (row) onSelect(row.id); } });
  return <div ref={element} className="h-full w-full" style={TOUCH_READ} role="img" aria-label={title} />;
}
