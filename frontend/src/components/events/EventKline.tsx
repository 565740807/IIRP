import { useTranslation } from "react-i18next";
import { pct } from "@/lib/analysis";
import { provisionalStyle } from "@/lib/candles";
import { offsetLabel, type EventRow } from "@/lib/events";
import { axisOffset, eventAxes, useEventChart } from "@/components/events/eventChart";
import { TOUCH_READ } from "@/lib/chartRead";
import { useChartTheme } from "@/lib/chartTheme";
import { tooltipBox, tooltipHtml } from "@/lib/chartTooltip";
import { formatDay, formatPrice } from "@/lib/format";

/**
 * The index of the candle each background item belongs to: its own date, or
 * the next session when it fell on a day the market was closed.
 */
function contextMarks(row: EventRow, dates: string[]) {
  const marks = new Map<number, EventRow["context"]>();
  for (const item of row.context) {
    const index = dates.findIndex((day) => day >= item.date);
    if (index < 0) continue;
    marks.set(index, [...(marks.get(index) ?? []), item]);
  }
  return marks;
}

/**
 * One event's daily candles (prices) from R−n to R+n, widened to every
 * background date; R is marked and the dashed line is C(R−1). A small pin
 * marks each day with background; hovering lists that day's items.
 */
export function EventKline({ row, height = 220, publication = false }: { row: EventRow; height?: number; publication?: boolean }) {
  const { t, i18n } = useTranslation();
  const theme = useChartTheme();
  const name = t("ui.events.kline_label", { name: row.name });
  const element = useEventChart({ name, deps: [row, publication, height, t, i18n.language, theme], option: () => {
    const candles = publication ? row.publication?.days ?? [] : row.context_candles ?? row.candles;
    const label = (offset: number) => publication ? offset === 0 ? t("ui.events.daily.zero") : offset > 0 ? `+${offset}` : `−${Math.abs(offset)}` : offsetLabel(offset);
    const base = !publication && candles.find((candle) => candle.date === row.baseline_date)?.close;
    // The server's C(t)/C(R−1) − 1 per offset; nothing is recomputed here.
    const path: Record<number, (typeof row.path)[number] | undefined> = Object.fromEntries(row.path.map((point) => [point.offset, point]));
    const marks = contextMarks(row, candles.map((candle) => candle.date));
    const top = Math.max(...candles.map((candle) => Number(candle.high ?? candle.close ?? 0)).filter(Number.isFinite));
    const axes = eventAxes(theme, candles.map((candle) => `${candle.offset === 0 && publication ? label(0) : axisOffset(candle.offset)}\n${formatDay(candle.date, { year: false })}`), {
      axisLabel: { color: theme.muted, fontSize: theme.font, hideOverlap: true,
        interval: publication && height <= 180 ? (index: number) => index === 0 || index === candles.length - 1 || candles[index].offset === 0 : "auto" },
    });
    return {
      animation: false,
      tooltip: {
        ...tooltipBox(theme),
        trigger: "axis",
        axisPointer: { type: "shadow" },
        formatter: (items: { dataIndex: number }[]) => {
          const index = items[0]?.dataIndex ?? -1;
          const candle = candles[index];
          if (!candle) return "";
          const background = (marks.get(index) ?? []).map((item) =>
            `${formatDay(item.date, { year: false })} · ${t(`ui.events.category.${item.category}`)}${item.major ? ` · ${t("ui.events.context.major")}` : ""} · ${item.title}`);
          const head = { head: label(candle.offset), date: candle.date };
          if (candle.close == null) return tooltipHtml({ ...head, notes: [t("ui.events.not_formed"), ...background] }, theme);
          const change = !publication ? path[candle.offset]?.value : null;
          return tooltipHtml({ ...head, rows: [
            ...(change != null ? [{ label: t("ui.events.from_base"), value: pct(change, 2), tone: change, strong: true }] : []),
            { label: `${t("ui.analysis.col.open")} → ${t("ui.analysis.col.close")}`, value: `${formatPrice(candle.open)} → ${formatPrice(candle.close)}` },
            { label: `${t("ui.analysis.col.high")} / ${t("ui.analysis.col.low")}`, value: `${formatPrice(candle.high)} / ${formatPrice(candle.low)}` },
          ], notes: [...(candle.provisional ? [t("ui.today.tag_tip")] : []), ...background] },
          theme);
        },
      },
      ...axes,
      grid: { ...axes.grid, bottom: 2 * theme.font + 18 },
      // Prices, not changes: the axis fits them.
      yAxis: { ...axes.yAxis, scale: true, axisLabel: { color: theme.muted, fontSize: theme.font } },
      series: [
        {
          type: "candlestick",
          barMaxWidth: 18,
          data: candles.map((candle) => {
            if (candle.open == null || candle.close == null) return ["-", "-", "-", "-"];
            const value = [Number(candle.open), Number(candle.close),
              Number(candle.low ?? candle.open), Number(candle.high ?? candle.open)];
            // Unfinished sessions keep the directional body and add dashes.
            return candle.provisional
              ? { value, itemStyle: provisionalStyle } : value;
          }),
          itemStyle: { color: theme.surface, color0: theme.down, borderColor: theme.up, borderColor0: theme.down },
          markLine: {
            symbol: "none",
            silent: true,
            label: { show: false },
            data: [
              { xAxis: candles.findIndex((candle) => candle.offset === 0), lineStyle: { color: theme.muted, type: "dashed", width: 1 } },
              ...(base ? [{ yAxis: Number(base), lineStyle: { color: theme.ink, opacity: 0.45, type: "dashed" as const, width: 1 } }] : []),
            ],
          },
        },
        ...(marks.size && Number.isFinite(top)
          ? [{
              type: "scatter" as const,
              name: t("ui.events.context.marker"),
              symbol: "triangle",
              symbolRotate: 180,
              symbolSize: 7,
              itemStyle: { color: theme.ink },
              tooltip: { show: false },
              data: [...marks.entries()].map(([index, items]) => ({
                value: [index, Number(candles[index]?.high ?? candles[index]?.close ?? top) * 1.012],
                itemStyle: { color: items.some((item) => item.major) ? theme.ink : theme.muted },
              })),
            }]
          : []),
      ],
    };
  } });
  return <div ref={element} style={{ height, ...TOUCH_READ }} className="w-full" role="img" aria-label={name} />;
}
