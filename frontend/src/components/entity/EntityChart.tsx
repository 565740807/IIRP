import { Fragment, useMemo, type ReactNode, type Ref } from "react";
import { useTranslation } from "react-i18next";
import { RefreshNow, TodayLegend } from "@/components/prices/RefreshNow";
import { Chip } from "@/components/ui/chip";
import { Segmented } from "@/components/ui/segmented";
import { TradeSide } from "@/components/ui/trade-side";
import {
  TrendChart, type Bar, type DayNote, type Marker,
} from "@/components/ui/trend-chart";
import { SPANS, useChartPart, useEntityChart, type Span } from "@/lib/entityChart";
import { useChartLayers, useChartNotes } from "@/lib/entityExtensions";
import type { QueryKey } from "@tanstack/react-query";
import type { TodayCandle } from "@/lib/todayCandle";
import { useChartKind } from "@/lib/viewPrefs";

const NONE: never[] = [];

/** A line or candles, and the span: the head's switches of the page's chart. */
export function ChartControls({ spans = Object.keys(SPANS) as Span[] }: { spans?: readonly Span[] }) {
  const { t } = useTranslation();
  const [kind, setKind] = useChartKind();
  const chart = useEntityChart();
  const span = useChartPart("span");
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-2" data-chart-controls>
      <Segmented label={t("ui.entity.chart.kind")} value={kind} onValue={setKind}
        options={(["line", "candles"] as const).map((value) =>
          ({ value, label: t(`ui.entity.chart.${value}`) }))} />
      <Segmented label={t("ui.entity.overview.spans")} value={span} onValue={chart.setSpan}
        options={spans.map((value) => ({ value, label: t(`ui.entity.overview.span.${value}`) }))} />
    </div>
  );
}

/** The chart over the stretch of the trades listed beside it, while that is not one of the spans. */
export function TradesSpan() {
  const { t } = useTranslation();
  const chart = useEntityChart();
  const span = useChartPart("span");
  if (!useChartPart("trades")) return null;
  return <Chip data-trades-span pressed={span === "trades"} label={t("ui.entity.chart.trades")}
    onClick={() => chart.setSpan("trades")} />;
}

/**
 * The one price chart of a stock's or an instrument's page, as high as its place. It stays the
 * same element for every topic: what the open topics draw on it (lib/entityChart), the features'
 * layers and another stock's prices only draw it again. ``placeholder`` stands in its place while
 * there is nothing to draw.
 */
export function EntityChart({ label, bars, markers = NONE, notes = NONE, today, overnight,
  selected, onSelect, zoom, placeholder, box }: {
  label: string;
  bars: Bar[];
  markers?: Marker[];
  notes?: readonly DayNote[];
  today?: TodayCandle | null;
  overnight?: { price: number; label: string } | null;
  selected?: string | null;
  onSelect?: (id: string) => void;
  zoom?: boolean;
  placeholder: ReactNode;
  box?: Ref<HTMLDivElement>;
}) {
  const [kind] = useChartKind();
  const chart = useEntityChart();
  const layers = useChartLayers();
  const drawings = useChartPart("drawings");
  const { lines, bands, trades } = useMemo(() => {
    const all = [...drawings.values()];
    return {
      lines: all.flatMap((item) => item.lines ?? NONE),
      // A stretch starts and ends on sessions of the chart; one outside them is not drawn.
      bands: all.flatMap((item) => item.bands ?? NONE).flatMap((band) => {
        const start = bars.find((bar) => bar.date >= band.start)?.date;
        const end = bars.filter((bar) => bar.date <= band.end).at(-1)?.date;
        return start && end && start <= end ? [{ ...band, start, end }] : [];
      }),
      trades: all.find((item) => item.trades)?.trades,
    };
  }, [drawings, bars]);
  const shown = useMemo(() => trades ? markers.filter((item) => trades.has(item.id)) : markers,
    [markers, trades]);
  return (
    <div ref={box} id="chart" tabIndex={-1} data-overview-anchor data-testid="overview-chart"
      data-markers={shown.length} className="h-full rounded-control outline-none
        data-[highlight]:ring-2 data-[highlight]:ring-primary">
      {bars.length ? (
        <TrendChart bars={bars} label={label} kind={kind} onRead={chart.setRead} markers={shown}
          notes={notes} layers={layers} lines={lines} bands={bands} today={today}
          overnight={overnight} selected={selected} onSelect={onSelect} zoom={zoom} />
      ) : (
        <div className="grid h-full place-items-center text-body text-muted-foreground">
          {placeholder}
        </div>
      )}
    </div>
  );
}

/**
 * The line under the chart: what its marks mean and the features' notes, then today's unfinished
 * session, where the prices come from and "Update now".
 */
export function ChartFoot({ trades = false, updating, today, last, source, refresh, children }: {
  /** Insider purchases and sales are among the marks. */
  trades?: boolean;
  updating?: ReactNode;
  today?: TodayCandle | null;
  last?: string | null;
  source?: ReactNode;
  refresh: { symbol: string | null | undefined; start?: string | null; reads: QueryKey[] };
  /** A remark of the page's own, such as trades left out. */
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const layers = useChartLayers().filter((layer) => layer.label);
  const notes = useChartNotes();
  return (
    <div data-chart-foot className="flex min-h-7 min-w-0 flex-wrap items-center gap-x-3.5 gap-y-0.5
      text-caption text-muted-foreground">
      {trades && <>
        <TradeSide side="buy">{t("ui.entity.legend.buy")}</TradeSide>
        <TradeSide side="sell">{t("ui.entity.legend.sell")}</TradeSide>
      </>}
      {layers.map((layer) => <span key={layer.id}>{layer.label}</span>)}
      {notes.map((note, index) => <Fragment key={index}>{note}</Fragment>)}
      {updating}
      {children}
      <span className="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-x-3.5 gap-y-0.5">
        <TodayLegend today={today} last={last} />
        {source}
        <RefreshNow {...refresh} />
      </span>
    </div>
  );
}
