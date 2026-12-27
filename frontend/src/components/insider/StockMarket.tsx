import { useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { tm } from "@/i18n";
import type { Schemas } from "@/lib/api-client";
import { barsQuery } from "@/lib/companyReads";
import { formatDay, formatEt, formatPrice } from "@/lib/format";
import { monthsBefore, todayEt } from "@/lib/insiderPrefs";
import { keepAcross } from "@/lib/keepRead";
import { useStockToday } from "@/lib/overnight";
import { useTodayCandle } from "@/lib/priceRefresh";
import { EntityStudy } from "@/components/entity/EntityStudy";
import { Cell } from "@/components/layout/cells";
import { ChartSpace } from "@/components/layout/chart-space";
import { RefreshNow, TodayLegend } from "@/components/prices/RefreshNow";
import { Card } from "@/components/ui/card";
import { FactList } from "@/components/ui/fact-list";
import { ReadState } from "@/components/ui/read-state";
import { Segmented } from "@/components/ui/segmented";
import { SignedValue } from "@/components/ui/signed-value";
import { SourceLine } from "@/components/ui/source-line";
import { TrendChart } from "@/components/ui/trend-chart";

// The chart's spans, in months; a year by default.
const SPANS = { "3m": 3, "6m": 6, "1y": 12, "5y": 60 } as const;
type Span = keyof typeof SPANS;
const KINDS = ["candles", "line"] as const;

/**
 * "Prices: local long-term daily prices · through Oct 23 ⓘ" for the long-term
 * series and its 24-hour copies, otherwise the 24-hour cache with its deletion
 * time; the ⓘ holds the fetch time and, for a copy, when the copy is deleted.
 */
export function ChartSource({ data }: { data: Schemas["BarsOutput"] }) {
  const { t } = useTranslation();
  const day = formatDay(data.bars.at(-1)?.date ?? null);
  const expires = data.expires_at ? formatEt(data.expires_at) : null;
  const summary = data.local || !expires
    ? t("ui.entity.source.long", { day })
    : t("ui.entity.source.cache", { day, expires });
  const details = <span className="flex flex-col gap-1">
    <span>{t("ui.entity.source.fetched", { time: formatEt(data.fetched_at) })}</span>
    {data.local && expires && <span>{t("ui.entity.source.copy", { expires })}</span>}
  </span>;
  return <SourceLine details={details}>{summary}</SourceLine>;
}

/** The quote behind the price, and the latest overnight trade while there is one: when each was
 * made and read. */
function Quote({ ticker }: { ticker: string }) {
  const { t } = useTranslation();
  const read = useStockToday(ticker);
  return (
    <Card id="stock-quote" title={t("ui.entity.stock.quote.title")}>
      <ReadState read={read}>
        {(data) => {
          const { today, overnight } = data;
          return <FactList facts={[
            { key: "price", label: t("ui.entity.stock.quote.price"), value: data.price == null
              ? tm(data.reason) || null : formatPrice(data.price, data.currency) },
            { key: "change", label: t("ui.entity.stock.quote.change"),
              value: <SignedValue value={today.value} as="ratio" digits={2} /> },
            { key: "time", label: t("ui.entity.stock.quote.time"), value: today.mode === "intraday" ? formatEt(today.as_of)
              : data.quoted_at ? formatEt(data.quoted_at) : t("ui.entity.stock.close", { day: formatDay(today.end_date) }) },
            { key: "fetched", label: t("ui.entity.stock.quote.fetched"), value: data.fetched_at && formatEt(data.fetched_at) },
            ...overnight ? [{ key: "overnight", label: t("ui.overnight.label"),
              info: overnight.source && t("ui.overnight.tip", { time: formatEt(overnight.at),
                day: formatDay(overnight.session_day, { year: false }), source: overnight.source }),
              value: overnight.price == null ? t(`ui.overnight.${overnight.state}`)
                : <>{formatPrice(overnight.price, data.currency)} <SignedValue value={overnight.change} as="ratio" digits={2} /></> }] : [],
          ]} />;
        }}
      </ReadState>
    </Card>
  );
}

/**
 * A stock's prices as wide as the page: the saved daily bars of the span (local reads; the page's
 * own requests fetch them) as candles or a line, without the insider marks, with today's
 * provisional candle and "update now" for the whole span, and the quote behind the price.
 */
export function StockMarket({ ticker, version }: { ticker: string; version?: string | null }) {
  const { t } = useTranslation();
  const [span, setSpan] = useState<Span>("1y");
  const [kind, setKind] = useState<typeof KINDS[number]>("candles");
  const start = useMemo(() => monthsBefore(todayEt(), SPANS[span]), [span]);
  const query = barsQuery(ticker, start, version);
  const bars = useQuery({ ...query, placeholderData: keepAcross(query.queryKey, 2, 3) });
  const box = useRef<HTMLDivElement>(null);
  const first = bars.data?.bars[0]?.date ?? null;
  const last = bars.data?.bars.at(-1)?.date ?? null;
  const today = useTodayCandle(last ? ticker : null, last, box);
  const title = t("ui.entity.stock.market_title", { ticker });
  return (
    <div className="contents" data-testid="stock-market">
      <EntityStudy fill>
        <Cell span={9} mid={12} chart>
          <Card id="stock-prices" title={title}
            // The saved series may start later than the span (a 24-hour cache, a new listing).
            note={first && <span data-market-since={first}>{t("ui.entity.stock.market_since", { day: formatDay(first) })}</span>}
            actions={<>
              <Segmented label={t("ui.entity.stock.kind.label")} value={kind} onValue={setKind}
                options={KINDS.map((value) => ({ value, label: t(`ui.entity.stock.kind.${value}`) }))} />
              <Segmented label={t("ui.entity.overview.spans")} value={span} onValue={setSpan}
                options={(Object.keys(SPANS) as Span[]).map((value) => ({ value, label: t(`ui.entity.overview.span.${value}`) }))} />
            </>}>
            <div ref={box} className="flex flex-1 flex-col">
              <ReadState read={bars} skeleton="chart" fill
                empty={(data) => !data.bars.length && { title: t("ui.entity.stock.market_none") }}>
                {(data) => <ChartSpace size="tall">
                  <TrendChart kind={kind} label={title} bars={data.bars} zoom today={today} /></ChartSpace>}
              </ReadState>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-muted-foreground">
              <TodayLegend today={today} last={last} />
              {bars.data?.fetched_at && <ChartSource data={bars.data} />}
              <RefreshNow symbol={ticker} start={start} reads={[["insider-bars", ticker]]} className="ml-auto" />
            </div>
          </Card>
        </Cell>
        <Cell span={3} mid={12}><Quote ticker={ticker} /></Cell>
      </EntityStudy>
    </div>
  );
}
