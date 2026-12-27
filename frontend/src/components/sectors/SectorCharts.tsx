import { candleStyle } from "@/lib/candles";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import * as echarts from "echarts/core";
import { CandlestickChart } from "echarts/charts";
import { AxisPointerComponent, DataZoomComponent, GridComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { useReducedMotion } from "motion/react";
import { locale } from "@/i18n";
import { tooltipColors } from "@/lib/chartTooltip";
import { CHART_FONT, usePalette } from "@/lib/colors";
import { insideZoom, useCoarsePointer } from "@/lib/chartTouch";
import { formatDay } from "@/lib/format";
import type { UseQueryResult } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { ReadState } from "@/components/ui/read-state";
import type { PricedRow, SectorCandles } from "@/lib/sectors";
import { Skeleton } from "@/components/ui/skeleton";

echarts.use([CandlestickChart, GridComponent, TooltipComponent, AxisPointerComponent, DataZoomComponent, CanvasRenderer]);

const GROUP = "sector-candles";

type Candle = SectorCandles["items"][number]["candles"][number];

/** Starts rendering once the element comes near the viewport, and stays rendered. */
function useNearViewport() {
  const element = useRef<HTMLDivElement>(null);
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    if (seen || !element.current) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) setSeen(true);
    }, { rootMargin: "200px 0px" });
    observer.observe(element.current);
    return () => observer.disconnect();
  }, [seen]);
  return { element, seen };
}

function CandleChart({ dates, candles, label }: { dates: string[]; candles: Candle[]; label: string }) {
  const element = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const reduce = useReducedMotion();
  const colors = usePalette();
  const coarse = useCoarsePointer();

  useEffect(() => {
    if (!element.current) return;
    const instance = echarts.init(element.current, undefined, { renderer: "canvas" });
    instance.group = GROUP;
    echarts.connect(GROUP);
    chart.current = instance;
    const resize = new ResizeObserver(() => instance.resize());
    resize.observe(element.current);
    return () => { resize.disconnect(); instance.dispose(); chart.current = null; };
  }, []);

  useEffect(() => {
    const instance = chart.current;
    if (!instance) return;
    // Every chart shares the same date axis, so zoom and crosshair line up.
    const byDate = new Map(candles.map((candle) => [candle.date, candle]));
    const number = new Intl.NumberFormat(locale(), { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    instance.setOption({
      animation: !reduce,
      animationDuration: 250,
      grid: { left: 8, right: 56, top: 8, bottom: 22 },
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      tooltip: {
        ...tooltipColors(colors),
        trigger: "axis",
        axisPointer: { type: "cross" },
        confine: true,
        formatter: (params: { dataIndex: number }[]) => {
          const candle = byDate.get(dates[params[0]?.dataIndex]);
          if (!candle) return "";
          const range = candle.end_date !== candle.date ? `${formatDay(candle.date, { year: true })} – ${formatDay(candle.end_date, { year: true })}` : formatDay(candle.date, { year: true });
          return `${label}<br/>${range}<br/>O ${number.format(Number(candle.open))} · H ${number.format(Number(candle.high))}<br/>L ${number.format(Number(candle.low))} · C ${number.format(Number(candle.close))}`;
        },
      },
      xAxis: {
        type: "category",
        data: dates,
        boundaryGap: true,
        axisLine: { lineStyle: { color: colors.axis } },
        axisTick: { show: false },
        axisLabel: { color: colors.muted, fontSize: CHART_FONT, hideOverlap: true, formatter: (value: string) => value.slice(5) },
      },
      yAxis: {
        type: "value",
        scale: true,
        position: "right",
        splitNumber: 3,
        splitLine: { lineStyle: { color: colors.grid } },
        axisLabel: { color: colors.muted, fontSize: CHART_FONT },
      },
      dataZoom: [insideZoom(coarse)],
      series: [{
        type: "candlestick",
        data: dates.map((day) => {
          const candle = byDate.get(day);
          return candle ? [Number(candle.open), Number(candle.close), Number(candle.low), Number(candle.high)] : "-";
        }),
        itemStyle: candleStyle(colors),
      }],
    }, { notMerge: true });
  }, [dates, candles, label, reduce, coarse, colors]);

  return <div ref={element} className="h-44 w-full"/>;
}

function SectorChartRow({ item, dates, candles, name, chosen, onSelect }: {
  item: PricedRow; dates: string[]; candles: Candle[]; name: string; chosen: boolean; onSelect: (id: string) => void;
}) {
  const { t } = useTranslation();
  const { element, seen } = useNearViewport();
  return (
    <div ref={element} className="border-b py-1 last:border-b-0" data-sector-chart={item.etf}>
      <div className="flex flex-wrap items-center gap-x-2">
        <Button variant="ghost" size="control" aria-pressed={chosen} onClick={() => onSelect(item.id)}
          className="-ml-1 aria-pressed:bg-accent">{name}
          <span className="font-normal text-muted-foreground">{item.etf}</span></Button>
        {item.first_date && candles.length > 0 && candles[0].date > dates[0] && (
          <span className="text-caption text-muted-foreground">{t("ui.sectors.chart_since", { day: formatDay(item.first_date) })}</span>
        )}
      </div>
      {!seen && <Skeleton className="h-44" />}
      {seen && candles.length > 0 && <CandleChart dates={dates} candles={candles} label={`${name} · ${item.etf}`} />}
      {seen && !candles.length
        && <p className="flex h-44 items-center justify-center text-caption text-muted-foreground">{t("ui.sectors.no_chart")}</p>}
    </div>
  );
}

/** One daily, weekly or monthly K-line per sector or group, stacked, on one shared range and axis;
 * a name chooses its row. */
export function SectorCharts({ items, read, name, chosen, onSelect }: {
  items: PricedRow[]; read: UseQueryResult<SectorCandles, Error>; name: (id: string) => string;
  chosen: string | null; onSelect: (id: string) => void;
}) {
  const { data } = read;
  const byEtf = useMemo(() => new Map((data?.items ?? []).map((item) => [item.etf, item.candles])), [data]);
  const dates = useMemo(() => [...new Set((data?.items ?? []).flatMap((item) => item.candles.map((candle) => candle.date)))].sort(), [data]);
  return (
    <ReadState read={read} skeleton="chart" fill>
      {() => <div className="min-h-0 flex-1 overflow-auto [scrollbar-width:thin]">
        {items.map((item) => <SectorChartRow key={item.id} item={item} dates={dates} candles={byEtf.get(item.etf) ?? []}
          name={name(item.id)} chosen={chosen === item.id} onSelect={onSelect} />)}
      </div>}
    </ReadState>
  );
}
