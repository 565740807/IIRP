import { useMemo, useRef } from "react";
import type { UseMutationResult } from "@tanstack/react-query";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { RotateCcw } from "lucide-react";
import { tm } from "@/i18n";
import type { Schemas } from "@/lib/api-client";
import { barsQuery } from "@/lib/companyReads";
import { SPANS, useChartPart, type Span } from "@/lib/entityChart";
import { formatDay, formatEt } from "@/lib/format";
import { monthsBefore, todayEt } from "@/lib/insiderPrefs";
import { keepAcross } from "@/lib/keepRead";
import { useTodayCandle } from "@/lib/priceRefresh";
import { ChartFoot, EntityChart } from "@/components/entity/EntityChart";
import { Button } from "@/components/ui/button";
import { ReadState } from "@/components/ui/read-state";
import { SourceLine } from "@/components/ui/source-line";
import { BlockSkeleton } from "@/components/ui/states";

type Detail = Schemas["MarketDetailOutput"];

/** The spans an index's page has: its read gives half a year. A stock's or a fund's prices are kept for years. */
export const INDEX_SPANS: readonly Span[] = ["1m", "3m", "6m"];
export const FUND_SPANS = Object.keys(SPANS) as Span[];

/** What the bars are and how the last one is drawn, by where they come from. */
const LEGEND: Record<string, string> = {
  long: "ui.market_detail.legend_long",
  history: "ui.market_detail.legend",
  cache: "ui.market_detail.legend_cache",
  quote: "ui.market_detail.legend_short",
};

/**
 * An instrument's chart and the line under it: half a year of daily bars from the page's own read
 * (``data``, asked again under ``keys``), a year or five of a fund's from the prices the charts of
 * stocks read. ``request`` asks for the bars of an instrument whose prices are not kept.
 */
export function useMarketChart({ symbol, name, data, broken, keys, request, mayAsk }: {
  symbol: string;
  name: string;
  data: Detail | undefined;
  /** It could not be read: the quote's block says so. */
  broken: boolean;
  keys: readonly unknown[];
  request: UseMutationResult<Detail, Error, boolean, readonly unknown[]>;
  mayAsk: boolean;
}) {
  const { t } = useTranslation();
  const chosen = useChartPart("span");
  const span = chosen === "trades" ? "6m" : chosen;
  const stock = data?.quote.kind === "stock";
  const start = monthsBefore(todayEt(), SPANS[span]);
  const longer = barsQuery(symbol, start, undefined);
  const more = useQuery({ ...longer, enabled: stock && SPANS[span] > 6, placeholderData: keepAcross(longer.queryKey, 2, 3) });
  const long = stock && SPANS[span] > 6 ? more.data?.bars : undefined;
  // Until the longer read is in, the half year stays.
  const bars = useMemo(() => long ?? (data?.bars ?? []).filter((bar) => SPANS[span] >= 6 || bar.date >= start),
    [long, data?.bars, span, start]);
  const box = useRef<HTMLDivElement>(null);
  const last = data?.bars.at(-1)?.date ?? null;
  const candle = useTodayCandle(stock ? symbol : null, last, box);
  const today = (stock ? candle : null) ?? data?.today;
  const fetching = data?.history.status === "fetching" || request.isPending;
  const failed = data?.history.status === "failed" && !fetching;
  const from = data?.chart;
  const source = fetching ? t("ui.market_detail.fetching")
    : from?.source === "long" ? t("ui.market_detail.source_long", { time: formatEt(from.fetched_at) })
      : from?.source && from.source !== "quote"
        ? t("ui.analysis.fetched", { fetched: formatEt(from.fetched_at), expires: formatEt(from.expires_at) })
        : from?.source ? t("ui.market_detail.chart_title") : null;
  return {
    chart: <EntityChart label={t("ui.entity.chart.label", { name, span: t(`ui.entity.overview.span.${span}`) })}
      bars={bars} today={today} box={box} placeholder={broken ? null : !data || fetching
        ? <BlockSkeleton height="h-full" className="self-stretch justify-self-stretch" /> : t("ui.market_detail.no_bars")} />,
    foot: <ChartFoot today={today} last={last} refresh={{ symbol, reads: [[...keys]] }}
      source={from && source && <SourceLine busy={fetching} details={<span className="flex flex-col gap-1">
        {from.start && <span>{formatDay(from.start, { year: true })} → {formatDay(from.end, { year: true })}</span>}
        <span>{t(LEGEND[from.source ?? "history"] ?? LEGEND.history, { days: from.days })}</span></span>}>{source}</SourceLine>}>
      {more.error && !more.data && SPANS[span] > 6 && <ReadState read={more}>{() => null}</ReadState>}
      {failed && data.history.reason && <span className="text-warn">{tm(data.history.reason)}</span>}
      {request.error && <span className="text-destructive">{request.error.message}</span>}
      {failed && mayAsk && <Button size="xs" variant="outline" onClick={() => request.mutate(true)}>
        <RotateCcw />{t("ui.analysis.progress.retry")}</Button>}
    </ChartFoot>,
  };
}
