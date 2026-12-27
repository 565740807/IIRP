import { useMemo, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useGuest } from "@/lib/access";
import { client, unwrap } from "@/lib/api-client";
import { keepAcross } from "@/lib/keepRead";
import { useTodayCandle } from "@/lib/priceRefresh";
import type { EntityHistoryRead } from "@/components/entity/useEntityHistory";
import { ChartSpace } from "@/components/layout/chart-space";
import { insiderMarkers } from "@/components/insider/markers";
import { ChartSource } from "@/components/insider/StockMarket";
import { ChartWait } from "@/components/prices/PriceWaitNote";
import { RefreshNow, TodayLegend } from "@/components/prices/RefreshNow";
import { Card } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { TradeSide } from "@/components/ui/trade-side";
import { TrendChart } from "@/components/ui/trend-chart";

const DAY_MS = 86_400_000;
/** The companies offered over the chart. */
const COMPANIES = 8;

/**
 * The daily candles of one of the companies the person traded, with their trades in the range as
 * marks: a mark chosen is handed to ``onSelect``. Most trades first.
 */
export function PersonChart({ read, ticker, onTicker, selected, onSelect }: {
  read: EntityHistoryRead; ticker: string | null; onTicker: (ticker: string) => void;
  selected: string | null; onSelect: (id: string) => void;
}) {
  const { t } = useTranslation();
  const guest = useGuest();
  const { rows, windows, companies, n, data } = read;
  // Kept while the rows and ticker are the same, so the chart's marks do not redraw it.
  const own = useMemo(() => rows.filter((row) => row.ticker === ticker), [rows, ticker]);
  const first = own.map((row) => row.transaction_date).filter(Boolean).sort()[0];
  const start = first ? new Date(Date.parse(`${first}T00:00:00Z`) - (n * 2 + 14) * DAY_MS).toISOString().slice(0, 10) : null;
  const state = windows.ticker(ticker);
  // Read once the price windows are known: their version is part of the read, so an earlier one
  // would be dropped halfway and read again.
  const key = ["insider-bars", ticker, start, state?.fetched_at];
  const bars = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/insider/bars", { params: { query: { ticker: ticker!, start_date: start! } }, signal })),
    enabled: !!ticker && !!start && !windows.loading,
    placeholderData: keepAcross(key, 2, 3),
  });
  const box = useRef<HTMLDivElement>(null);
  const shown = bars.data?.bars ?? [];
  const last = shown.at(-1)?.date ?? null;
  const today = useTodayCandle(shown.length ? ticker : null, last, box);
  const markers = useMemo(() => insiderMarkers(own, bars.data?.bars ?? [], t), [own, bars.data, t]);
  const waiting = !data ? <Skeleton className="h-full w-full" />
    : !ticker ? t("ui.entity.chart_none")
      // The candles start before the first trade shown: without one there are none to read.
      : !start ? t(data.status === "NOT_FETCHED" ? "ui.entity.empty_not_fetched" : "ui.entity.empty")
        : bars.error ? <ErrorState compact error={bars.error} retry={() => void bars.refetch()} retrying={bars.isFetching} />
          : bars.isPending && !["fetching", "not_fetched"].includes(state?.status ?? "") ? <Skeleton className="h-full w-full" />
            : <ChartWait ticker={ticker} status={state?.status} reason={state?.reason} windows={windows} asks={!guest} />;
  return (
    <Card title={!data ? <Skeleton className="h-4 w-24" /> : ticker ? t("ui.entity.chart_title", { ticker }) : t("ui.entity.chart_none")}
      note={ticker && t("ui.window.unit")}
      actions={companies.length > 1 && <span className="flex flex-wrap gap-1.5" data-person-companies>
        {companies.slice(0, COMPANIES).map((company) => <Chip key={company.ticker}
          label={<>{company.ticker} <span className="font-normal tabular-nums">{company.count}</span></>} title={company.name} pressed={company.ticker === ticker} onClick={() => onTicker(company.ticker)} />)}
      </span>}>
      <div ref={box} data-testid="entity-chart" className="flex min-w-0 flex-1 flex-col gap-2">
        <ChartSpace size="tall">
          {shown.length ? <TrendChart bars={shown} kind="candles" markers={markers} selected={selected} onSelect={onSelect} zoom
            today={today} label={t("ui.entity.chart_title", { ticker })} />
            : <div className="grid h-full place-items-center px-4 text-center text-table text-muted-foreground">{waiting}</div>}
        </ChartSpace>
        <div className="flex min-h-control flex-wrap items-center gap-x-4 gap-y-1 text-caption text-muted-foreground">
          <TradeSide side="buy">{t("ui.entity.legend.buy")}</TradeSide>
          <TradeSide side="sell">{t("ui.entity.legend.sell")}</TradeSide>
          <TodayLegend today={today} last={last} />
          {bars.data?.fetched_at && <ChartSource data={bars.data} />}
          <RefreshNow className="ml-auto" symbol={ticker} start={start} reads={[["insider-bars", ticker], ["insider-windows"]]} />
        </div>
      </div>
    </Card>
  );
}
