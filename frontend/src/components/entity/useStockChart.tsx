import { useMemo, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { LoaderCircle } from "lucide-react";
import { insiderMarkers, insiderNotes } from "@/components/insider/markers";
import { ChartSource } from "@/components/insider/StockMarket";
import { ChartWait } from "@/components/prices/PriceWaitNote";
import { ReadState } from "@/components/ui/read-state";
import { useGuest } from "@/lib/access";
import { barsQuery } from "@/lib/companyReads";
import { SPANS, useChartPart } from "@/lib/entityChart";
import { historyKey, KEEP_MS, readHistory } from "@/lib/entityHistory";
import { monthsBefore, todayEt } from "@/lib/insiderPrefs";
import { keepAcross } from "@/lib/keepRead";
import { useStockToday } from "@/lib/overnight";
import { useTodayCandle } from "@/lib/priceRefresh";
import { useUpdating } from "@/lib/updating";
import type { Windows } from "@/lib/windows";
import { ChartFoot, EntityChart } from "./EntityChart";

/**
 * A stock's chart and the line under it: the daily prices of the span with its insider purchases
 * and sales. Another span keeps the chart on screen while it is read; another company starts
 * empty. The span of the trades listed zooms, as it may be years. The candles are read once the stock's price windows are known, as their version is part
 * of the read.
 */
export function useStockChart({ id, ticker, name, windows, person, selected, onSelect }: {
  id: string;
  ticker: string | null | undefined;
  name: string;
  windows: Windows;
  /** Only this insider's trades are marked. */
  person?: string | null;
  selected?: string | null;
  onSelect?: (id: string) => void;
}) {
  const { t } = useTranslation();
  const asks = !useGuest();
  const span = useChartPart("span");
  const listed = useChartPart("trades");
  const own = span === "trades" ? listed : null;
  const months = span === "trades" ? 0 : SPANS[span];
  const range = own?.range ?? { mode: "months", months } as const;
  const start = own?.start ?? monthsBefore(todayEt(), months);
  const state = windows.ticker(ticker);
  const marksKey = historyKey("company", id, range);
  // read-ok: without its trades the chart still shows the prices; the overview says the failure.
  const history = useQuery({
    queryKey: marksKey,
    queryFn: ({ signal }) => readHistory("company", id, range, signal),
    gcTime: KEEP_MS,
    placeholderData: keepAcross(marksKey, 3),
  });
  const candles = barsQuery(ticker!, start, state?.fetched_at);
  const bars = useQuery({
    ...candles,
    enabled: !!ticker && !windows.loading,
    placeholderData: keepAcross(candles.queryKey, 2, 3),
  });
  const updating = [useUpdating(bars), bars.data?.snapshotStale, useUpdating(history),
    history.data?.snapshotStale].some(Boolean);
  const box = useRef<HTMLDivElement>(null);
  const shown = useMemo(() => bars.data?.bars ?? [], [bars.data]);
  const last = shown.at(-1)?.date ?? null;
  const today = useTodayCandle(shown.length ? ticker ?? null : null, last, box);
  // The header's read (one query): the latest overnight trade as a dashed level, never a candle.
  const night = useStockToday(ticker).data?.overnight;
  const overnight = useMemo(() => night?.state === "trade" && night.price != null
    ? { price: Number(night.price), label: t("ui.overnight.chart", { price: night.price }) } : null,
  [night?.state, night?.price, t]);
  const rows = useMemo(() => (history.data?.items ?? []).filter((row) => row.ticker === ticker
    && (!person || row.owners.some((owner) => owner.id === person))), [history.data, ticker, person]);
  const markers = useMemo(() => insiderMarkers(rows, shown, t), [rows, shown, t]);
  const notes = useMemo(() => insiderNotes(rows, t), [rows, t]);

  const fetching = ["fetching", "not_fetched"].includes(state?.status ?? "");
  const placeholder = ticker === null
    // Without the company there is no code to read prices of: its failure, not a missing code.
    ? history.error && !history.data ? <ReadState read={history} fill className="h-full w-full">{() => null}</ReadState>
      : t("ui.entity.chart_none")
    : ticker === undefined || (bars.isPending && !fetching) || (bars.error && !bars.data)
      ? <ReadState read={bars} skeleton="chart" fill className="h-full w-full">{() => null}</ReadState>
      : <ChartWait ticker={ticker} status={state?.status} reason={state?.reason} windows={windows}
        asks={asks} />;
  return {
    chart: <EntityChart label={t("ui.entity.chart.label", { name, span: t(`ui.entity.overview.span.${span}`) })}
      bars={shown} markers={markers} notes={notes} today={today} overnight={overnight}
      selected={selected} onSelect={onSelect} zoom={!!own} placeholder={placeholder} box={box} />,
    foot: <ChartFoot trades today={today} last={last}
      updating={updating && <span data-block-updating className="inline-flex items-center gap-1">
        <LoaderCircle className="size-3 motion-safe:animate-spin" aria-hidden />{t("ui.wait.updating")}</span>}
      source={bars.data?.fetched_at && <ChartSource data={bars.data} />}
      refresh={{ symbol: ticker, start, reads: [["insider-bars", ticker], ["insider-windows"]] }}>
      {history.data?.truncated && <span data-chart-truncated>
        {t("ui.entity.truncated", { count: history.data.items.length })}</span>}
    </ChartFoot>,
  };
}
