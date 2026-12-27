import { useRef, type Ref } from "react";
import { useTranslation } from "react-i18next";
import { useReducedMotion } from "motion/react";
import { benchmarkName } from "@/lib/analysis";
import { type EventResult, type EventRow } from "@/lib/events";
import { axisOffset, eventAxes, useEventChart } from "@/components/events/eventChart";
import { TOUCH_READ } from "@/lib/chartRead";
import { fade, useChartTheme } from "@/lib/chartTheme";
import { tooltipBox } from "@/lib/chartTooltip";
import type { ChartHandle } from "@/lib/useChart";
import { bindPathPointer, type PointerPath } from "@/lib/pathPointer";
import { eventPathStyle, eventPathTooltip, pathColor } from "@/lib/eventPaths";

/**
 * Main chart B: the average path from R−n to R+n, cumulative from C(R−1). The
 * line is the median of all events, the band the middle half (25th–75th
 * percentile); the benchmark's median path is dashed.
 */
export function PathChart({
  rows, medianLabel, result, benchmark, off = [], highlight = null, title, selected,
  chosen = [], onSelect, ref,
}: {
  rows: EventRow[]; medianLabel: string; result: EventResult; benchmark: string | null;
  /** Hidden references by legend key: median, band, benchmark, sector. */
  off?: readonly string[];
  /** A path highlighted from outside the chart, such as a hovered legend item. */
  highlight?: string | null;
  chosen?: readonly string[];
  title: string; selected: string | null; onSelect: (id: string | null) => void; ref?: Ref<ChartHandle>;
}) {
  const { t, i18n } = useTranslation();
  const reduce = useReducedMotion();
  const tip = useRef({ id: null as string | null, index: 0, position: [0, 0], open: false });
  const active = [highlight, selected].find(id => rows.some(row => row.id === id)) ?? null;
  const [showMedian, showBand] = [!off.includes("median"), !off.includes("band")];
  const [showBenchmark, showSector] = [!off.includes("benchmark"), !off.includes("sector")];
  const references: PointerPath[] = [
    ...(showMedian ? [{ id: "path-median", values: result.path.map(p => p.median == null ? null : Number(p.median)) }] : []),
    ...(benchmark && showBenchmark ? [{ id: "path-market", values: result.path.map(p => p.benchmark_median == null ? null : Number(p.benchmark_median)) }] : []),
    ...(showSector && result.sector?.symbol ? [{ id: "path-sector", values: result.path.map(p => p.sector_median == null ? null : Number(p.sector_median)) }] : []),
  ];
  const referenceName = (id: string | null) => id === "path-median" ? medianLabel : id === "path-market" ? benchmarkName(benchmark) : id === "path-sector" ? result.sector?.symbol ?? null : null;
  const theme = useChartTheme();
  const tones = { up: theme.up, down: theme.down, none: theme.muted };
  const element = useEventChart({ name: title, ref, deps: [result, rows, medianLabel, benchmark, off.join(), active, chosen.join(),
    reduce, t, i18n.language, theme], option: () => {
    const points = result.path;
    const value = (text: string | null | undefined) => (text == null ? "-" : Number(text));
    // The middle half as one polygon: q75 left to right, then q25 back.
    const band = points.flatMap((point, index) => (point.q25 == null || point.q75 == null ? [] : [[index, Number(point.q25), Number(point.q75)]]));
    return {
      animation: !reduce,
      animationDuration: 250,
      tooltip: {
        ...tooltipBox(theme), trigger: "item", triggerOn: "none",
        formatter: () => eventPathTooltip(result, rows.find(row => row.id === tip.current.id), tip.current.index,
          referenceName(tip.current.id), benchmark, showBenchmark, showSector, medianLabel, theme),
      },
      ...eventAxes(theme, points.map((point) => axisOffset(point.offset)), { boundaryGap: false }),
      series: [
        ...rows.map((row) => ({
          type: "line" as const, id: row.id, name: row.name,
          data: points.map((point) => value(row.path.find(p => p.offset === point.offset)?.value)), symbol: "circle", showSymbol: false,
          symbolSize: 5, z: eventPathStyle(row.id, chosen, active).z,
          lineStyle: {
            color: pathColor(row, tones),
            ...eventPathStyle(row.id, chosen, active).lineStyle,
          },
          itemStyle: { color: pathColor(row, tones) },
          emphasis: { disabled: true },
        })),
        {
          type: "custom",
          name: t("ui.events.middle_half"),
          data: band,
          encode: { x: 0, y: [1, 2] },
          silent: true,
          z: 1,
          renderItem: (params: { dataIndex: number }, api: { coord: (value: number[]) => number[] }) => {
            if (!showBand || params.dataIndex !== 0 || band.length < 2) return null;
            const upper = band.map(([index, , high]) => api.coord([index, high]));
            const lower = band.map(([index, low]) => api.coord([index, low])).reverse();
            return { type: "polygon", shape: { points: [...upper, ...lower] }, style: { fill: fade(theme.muted, 0.18) } };
          },
        },
        {
          type: "line",
          id: "path-median", name: medianLabel,
          data: points.map((point) => value(point.median)),
          symbol: "circle",
          symbolSize: 5,
          // Hidden by its legend item; the series stays as the tooltip anchor and keeps the zero and R lines.
          lineStyle: { color: theme.ink, width: 3.5, opacity: showMedian ? 1 : 0 },
          z: 5,
          itemStyle: { color: theme.ink, opacity: showMedian ? 1 : 0 },
          markLine: {
            symbol: "none",
            silent: true,
            label: { show: false },
            data: [
              { yAxis: 0, lineStyle: { color: theme.ink, width: 1, opacity: 0.4, type: "solid" } },
              { xAxis: axisOffset(0), lineStyle: { color: theme.muted, width: 1, type: "dashed" } },
            ],
          },
        },
        ...(benchmark && showBenchmark
          ? [{
              type: "line" as const,
              id: "path-market", name: benchmarkName(benchmark),
              data: points.map((point) => value(point.benchmark_median)),
              symbol: "none",
              lineStyle: { color: theme.muted, width: 1.5, type: "dashed" as const },
            }]
          : []),
        ...(result.sector?.symbol && showSector ? [{ type: "line" as const, id: "path-sector", name: result.sector.symbol, data: points.map((point) => value(point.sector_median)), symbol: "none", lineStyle: { color: theme.ink, width: 1.5, type: "dotted" as const } }] : []),
        // Today's unfinished session on an event's path: a hollow point.
        {
          type: "scatter" as const, id: "path-provisional", silent: true, z: 6,
          symbol: "emptyCircle", symbolSize: 7,
          data: rows.flatMap((row) => row.path.filter((p) => p.provisional && p.value != null)
            .map((p) => ({
              value: [points.findIndex((point) => point.offset === p.offset), Number(p.value)],
              itemStyle: { color: pathColor(row, tones) },
            }))),
        },
      ],
    };
  }, bindPointer: (chart) => {
    let last: string | null | undefined;
    const focus = (id: string | null) => {
      if (last === id) return;
      last = id;
      const series = rows.map(row => ({ id: row.id, ...eventPathStyle(row.id, chosen, id) }));
      chart.setOption({ series });
      chart.getDom().setAttribute("data-dimmed-paths", JSON.stringify(
        series.filter(path => path.lineStyle.opacity < 0.5).map(path => path.id),
      ));
      chart.getDom().setAttribute("data-active-path", id ?? "");
    };
    const showTip = () => {
      const { id, index, position, open } = tip.current;
      if (open && id && (rows.some(row => row.id === id) || references.some(path => path.id === id)))
        chart.dispatchAction({ type: "showTip", seriesIndex: rows.length + 1, dataIndex: index, x: position[0], y: position[1] });
      else chart.dispatchAction({ type: "hideTip" });
    };
    const leave = () => { tip.current.open = false; focus(active); showTip(); };
    // A redraw can arrive without a following mousemove (a tap updating the URL selection, a
    // background refresh). Restore the tooltip and keep the line it names highlighted.
    const pointed = tip.current.open && rows.some(row => row.id === tip.current.id);
    focus(pointed ? tip.current.id : active);
    showTip();
    return bindPathPointer(chart, rows.map(row => ({ id: row.id, values: result.path.map(p => {
      const value = row.path.find(point => point.offset === p.offset)?.value;
      return value == null ? null : Number(value);
    }) })), references, result.path.length, (id, index, position) => {
      tip.current = { id, index, position, open: id != null };
      focus(rows.some(row => row.id === id) ? id : active);
      showTip();
    }, onSelect, leave);
  } });
  return <div ref={element} data-testid="event-path-chart" data-path-count={rows.length} data-pinned-path={selected ?? ""} style={TOUCH_READ} className="h-full w-full" role="img" aria-label={title} />;
}
