import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Navigate, useLocation, useParams, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { tm } from "@/i18n";
import { ENTITY_EXTENSIONS, MARKET_NOTES } from "@/features";
import { useMaySave } from "@/lib/access";
import { client, unwrap } from "@/lib/api-client";
import { createChartState, EntityChartProvider } from "@/lib/entityChart";
import { EntityExtensions, EntitySlot, useEntityTabs } from "@/lib/entityExtensions";
import { readableCase } from "@/lib/insider";
import { MarketNotes } from "@/lib/marketNotes";
import { sourceContext } from "@/lib/navigation";
import { withChoice } from "@/lib/urlChoice";
import { MonthHeat, useSeasonality } from "@/components/company/Seasonality";
import { OpenPages } from "@/components/entity/OpenPages";
import { useMonthMark } from "@/components/entity/useMonthMark";
import { EntityLayout } from "@/components/layout/entity-layout";
import { MarketHead } from "@/components/market/MarketHead";
import { QUOTE_SHAPE, QuoteFacts } from "@/components/market/QuoteFacts";
import { FUND_SPANS, INDEX_SPANS, useMarketChart } from "@/components/market/useMarketChart";
import { Card } from "@/components/ui/card";
import { ReadState } from "@/components/ui/read-state";
import { SegmentedLinks } from "@/components/ui/segmented";

/** The saved quote and bars, read again as they change, and the one request for half a year of bars
 * that an instrument without kept prices starts on opening. */
function useMarket(symbol: string) {
  const queryClient = useQueryClient();
  const keys = ["market", symbol];
  const read = useQuery({
    queryKey: keys,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/market/{symbol}", { params: { path: { symbol } }, signal })),
    refetchInterval: (state) => (document.hidden ? false : state.state.data?.history.status === "fetching" ? 2_000 : 15_000),
  });
  const request = useMutation({
    mutationFn: (force: boolean) => unwrap(client.POST("/api/v1/market/{symbol}/history", { params: { path: { symbol }, query: { force } } })),
    // The key as it was when asked: the page may be about another by the time this answers.
    onMutate: (): readonly unknown[] => keys,
    onSuccess: (data, _asked, key) => queryClient.setQueryData(key, data),
  });
  // A guest without an identity cannot ask (the server refuses them): they see what is saved.
  const mayAsk = useMaySave();
  const asked = useRef(false);
  const missing = read.data?.history.status === "missing" && !read.data.issuer_id;
  useEffect(() => {
    if (!mayAsk || !missing || asked.current) return;
    asked.current = true;
    request.mutate(false);
  }, [missing, mayAsk]); // eslint-disable-line react-hooks/exhaustive-deps
  return { read, request, mayAsk, keys };
}

type Topic = { key: string; label: ReactNode; node: ReactNode };

function Page({ symbol, name, market }: { symbol: string; name: string; market: ReturnType<typeof useMarket> }) {
  const { t } = useTranslation();
  const location = useLocation();
  const [params] = useSearchParams();
  const { read, request, mayAsk, keys } = market;
  const data = read.data;
  const spans = data?.quote.kind === "stock" ? FUND_SPANS : INDEX_SPANS;
  const chart = useMarketChart({ symbol, name, data, broken: !!read.error && !data, keys, request, mayAsk });
  // The heat is of the prices kept here for years, whichever the chart draws; the others have none to read.
  // Until that is known its place is kept, as most instruments have one.
  const kept = data ? data.chart.long_series : read.error ? false : undefined;
  const season = useSeasonality(kept === undefined ? undefined : kept ? symbol : null);
  const month = useMonthMark(symbol, spans);
  const symbols = useMemo(() => [symbol], [symbol]);
  const monthly = { state: sourceContext(location), to: `/analysis/monthly?tickers=${encodeURIComponent(symbol)}` };
  const address = (tab: string) => `${location.pathname}?${withChoice(params, "tab", tab, "overview")}`;
  const topics: Topic[] = [{ key: "overview", label: t("ui.entity.stock.tab.overview"), node: (
    <ReadState read={read} skeleton={QUOTE_SHAPE}>{(detail) => <>
      <QuoteFacts data={detail} />
      <div className="mt-block-y empty:hidden"><MarketNotes sources={MARKET_NOTES} symbols={symbols} /></div>
    </>}</ReadState>) },
  ...useEntityTabs().flatMap(({ key, label, view, place }) => view && place === "side" ? [{ key, label, node: view }] : [])];
  const at = Math.max(0, topics.findIndex((topic) => topic.key === params.get("tab")));
  const topic = topics[at];
  return (
    <EntityLayout
      head={<MarketHead symbol={symbol} name={name} quote={data?.quote ?? (read.error ? null : undefined)} spans={spans} />}
      chart={chart.chart} chartFoot={chart.foot}
      topics={topics.length > 1 && <SegmentedLinks fill label={t("ui.entity.stock.tabs")} value={topic.key}
        options={topics.map(({ key, label }) => ({ value: key, label, to: address(key), state: location.state }))} />}
      topicKey={topic.key} topic={<div key={topic.key} data-topic={topic.key}>{topic.node}</div>}
      second={topics.length > 1 && topics[at === 0 ? 1 : 0].node}
      // The features' tables need the width: they stand over the heat where both do not fit.
      below={kept === false ? <EntitySlot name="sections" /> : <div data-market-below className="flex min-w-0 flex-wrap content-start items-start gap-blocks overflow-y-auto [scrollbar-width:thin]">
        <div className="relative flex min-w-0 flex-[1.3_1_44rem] flex-col gap-blocks overflow-x-auto [scrollbar-width:thin] empty:hidden"><EntitySlot name="sections" /></div>
        <Card id="heat" className="flex-[1_1_22rem]" title={t("ui.entity.overview.heat")} info={t("ui.entity.overview.heat_unit")}
          more={{ ...monthly, label: t("ui.entity.stock.tab.monthly") }}>
          <MonthHeat ticker={kept ? symbol : undefined} query={season} {...month} />
        </Card>
      </div>}
      pages={<OpenPages ticker={symbol} address={address} studies={["monthly"]} />} />
  );
}

/**
 * An instrument's page, opened from the market strips and the lists: an index, a fund without a
 * company page (QQQ), a future or a yield, on the skeleton of a stock's page. Its value and state
 * in the head, half a year of daily bars (a fund's up to five years), what the value rests on
 * beside the chart, and under it the features' sections and the months of the years. Prices kept
 * here are read from there; for the others the page asks once for six months, kept 24 hours, and
 * then only reads what is saved. Optional features may draw over the chart, note under it, and add
 * a section, a topic or a line about the instrument. Each symbol has its own page state: a late
 * answer about the last one stays with it. The code of a company's stock, as in a message or an event,
 * leads on to the company's page.
 */
export function MarketDetailPage() {
  const { symbol = "" } = useParams();
  return <MarketDetail key={symbol} symbol={symbol} />;
}

function MarketDetail({ symbol }: { symbol: string }) {
  const [chart] = useState(createChartState);
  const { search, state } = useLocation();
  const market = useMarket(symbol);
  const data = market.read.data;
  if (data?.issuer_id) return <Navigate to={{ pathname: `/companies/${data.issuer_id}`, search }} state={state} replace />;
  const quote = data?.quote;
  const name = !quote?.name ? symbol : quote.kind === "stock" ? readableCase(quote.name, symbol) : tm(quote.name);
  return (
    <EntityExtensions sources={ENTITY_EXTENSIONS} entity={{ kind: "market", id: symbol, name, ticker: null, ready: !!data,
      daily: data?.chart.source ?? null }}>
      <EntityChartProvider value={chart}><Page symbol={symbol} name={name} market={market} /></EntityChartProvider>
    </EntityExtensions>
  );
}
