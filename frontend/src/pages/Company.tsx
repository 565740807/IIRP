import { useCallback, useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useQuery } from "@tanstack/react-query";
import { useLocation, useParams } from "react-router-dom";
import { useLink } from "@/lib/link";
import { useTranslation } from "react-i18next";
import { ENTITY_EXTENSIONS } from "@/features";
import { isGuest } from "@/lib/access";
import { summaryQuery } from "@/lib/companyReads";
import { createChartState, EntityChartProvider, useEntityChart } from "@/lib/entityChart";
import { EntityExtensions, useEntityTabs } from "@/lib/entityExtensions";
import { DEFAULT_RANGE, type Range } from "@/lib/insiderPrefs";
import { sourceContext } from "@/lib/navigation";
import { useUpdating } from "@/lib/updating";
import { cn } from "@/lib/utils";
import { withChoice, withLinked } from "@/lib/urlChoice";
import { seenTime, useMarkSeen } from "@/lib/watchlist";
import type { Mark } from "@/lib/watchlistSignals";
import { RecentTrades } from "@/components/company/RecentTrades";
import { MonthHeat, useSeasonality } from "@/components/company/Seasonality";
import { CompanyFacts } from "@/components/entity/CompanyFacts";
import { EarningsTopic } from "@/components/entity/EarningsTopic";
import { EntityStudyHead, fullTime, type StudyHead } from "@/components/entity/EntityStudy";
import { HistoryFailure } from "@/components/entity/HistoryFailure";
import { OpenPages } from "@/components/entity/OpenPages";
import { OverviewTopic } from "@/components/entity/OverviewTopic";
import { SecButton, useSecFetch } from "@/components/entity/SecFetch";
import { PriceNote, StockHead, StockPrice } from "@/components/entity/StockHead";
import { InsiderTopic } from "@/components/entity/InsiderTopic";
import { TradesBlock } from "@/components/entity/TradesBlock";
import { useAnchor } from "@/components/entity/useAnchor";
import { useClassification } from "@/components/entity/useClassification";
import {
  useEntityHistory, useEntityRange, type EntityHistoryRead,
} from "@/components/entity/useEntityHistory";
import { useMonthMark } from "@/components/entity/useMonthMark";
import { useOpenedMarks } from "@/components/entity/useOpenedMarks";
import { useStockChart } from "@/components/entity/useStockChart";
import { StockMarket } from "@/components/insider/StockMarket";
import { Cell } from "@/components/layout/cells";
import { EntityLayout } from "@/components/layout/entity-layout";
import { PageHead } from "@/components/layout/page-head";
import { StudyLayout } from "@/components/layout/study-layout";
import { Card } from "@/components/ui/card";
import { SegmentedLinks } from "@/components/ui/segmented";
import { Skeleton } from "@/components/ui/skeleton";

/** The tab the link names. Older links to a stock's trades carry their range or rows and no tab:
 * they open the insiders. The link's n alone is the site-wide setting and keeps the overview. */
const legacyTrades = (params: URLSearchParams) =>
  !params.has("tab") && (params.has("range") || params.has("rows"));

function useStockTab() {
  const location = useLocation();
  const [params, changeLink] = useLink();
  const legacy = legacyTrades(params);
  useEffect(() => {
    if (!legacy) return;
    changeLink((previous) => legacyTrades(previous) ? withChoice(previous, "tab", "insider", "overview") : null,
      { replace: true, state: location.state });
  }, [legacy, changeLink, location.state]);
  // Beside a range or rows the overview is named too, or its link would be taken for an older one.
  const address = (tab: string) => `${location.pathname}?${params.has("range") || params.has("rows")
    ? withLinked(params, "tab", tab) : withChoice(params, "tab", tab, "overview")}`;
  return [legacy ? "insider" : params.get("tab") ?? "overview", address] as const;
}

type BodyProps = {
  read: EntityHistoryRead;
  marks: readonly Mark[];
  tab: string;
  address: (tab: string) => string;
  range: Range;
  setRange: (range: Range | null) => void;
};

/** What the reader picked on one stock's page; another stock starts without. */
type Picked = { person: string | null; trade: string | null };
const NOTHING: Picked = { person: null, trade: null };
function usePicked(id: string) {
  const [state, setState] = useState({ id, ...NOTHING });
  const picked: Picked = state.id === id ? state : NOTHING;
  return [picked, (next: Partial<Picked>) => setState({ ...picked, ...next, id })] as const;
}

/** The price and the chart beside the topic; under them the trades and the months. */
function Topics({ read, marks, tab, address, range, setRange, topics }: BodyProps & { topics: readonly Topic[] }) {
  const { t } = useTranslation();
  const location = useLocation();
  const { state } = location;
  const { id, history, data, name, windows } = read;
  // Undefined while the company is read; null for one without a code, or that could not be read.
  const ticker = data ? data.entity.ticker ?? null : history.error ? null : undefined;
  const [picked, pick] = usePicked(id);
  // Whether the insiders are open, beside the chart or beside the topic there.
  const [insider, setInsider] = useState(false);
  const drawn = useEntityChart();
  const month = useMonthMark(id);
  const classification = useClassification(ticker);
  const fetch = useSecFetch({ kind: "company", id, name, range: tab === "insider" ? range : DEFAULT_RANGE });
  const summary = useQuery(summaryQuery(id));
  const summaryUpdating = useUpdating(summary) || !!summary.data?.snapshotStale;
  const season = useSeasonality(ticker);
  const seasonUpdating = useUpdating(season) || !!season.data?.snapshotStale;
  const status = history.isPending ? undefined : data?.status ?? null;
  const insiders = address("insider");
  useAnchor();
  const all: Topic[] = [{ key: "overview", label: t("ui.entity.stock.tab.overview"), node: (
    <OverviewTopic ticker={ticker} summary={summary} summaryUpdating={summaryUpdating} status={status}
      season={season} seasonUpdating={seasonUpdating} insiders={insiders}>
      <CompanyFacts read={read} classification={classification} fetch={fetch} />
    </OverviewTopic>), order: 0 },
  { key: "insider", label: t("ui.entity.stock.tab.insider"), order: 10, node: (
    <InsiderTopic read={read} ticker={ticker ?? null} range={range} setRange={setRange}
      onShown={setInsider} person={picked.person} onPerson={(person) => pick({ person, trade: null })} />) },
  // A guest does not see which dates the owner saved.
  ...(ticker === null || isGuest() ? [] : [{ key: "earnings", label: t("ui.entity.stock.tab.earnings"), order: 20,
    node: <EarningsTopic ticker={ticker} /> }]),
  ...topics].sort((a, b) => (a.order ?? 50) - (b.order ?? 50));
  const at = Math.max(0, all.findIndex((topic) => topic.key === tab));
  const topic = all[at];
  // The overview beside any other topic; beside the overview, the next one.
  const second = all[at === 0 ? 1 : 0];
  const chart = useStockChart({ id, ticker, name, windows, ...insider ? {
    person: picked.person, selected: picked.trade, onSelect: (trade: string) => pick({ trade }) } : {} });
  return (
    <EntityLayout
      head={<StockHead read={read} marks={marks} today={season.data}
        fetch={<SecButton state={fetch} missing={data?.status === "NOT_FETCHED"} />} />}
      chart={chart.chart} chartFoot={chart.foot}
      topics={<SegmentedLinks fill label={t("ui.entity.stock.tabs")} value={topic.key}
        options={all.map(({ key, label }) => ({ value: key, label, to: address(key), state }))} />}
      topicKey={topic.key}
      topic={<div key={`${id}:${topic.key}`} data-topic={topic.key}>
        <HistoryFailure read={read} />
        {topic.node}
      </div>}
      second={<div key={`${id}:${second.key}`} data-topic={second.key}>{second.node}</div>}
      below={<>
        {insider ? <TradesBlock read={read} person={picked.person} onEveryone={() => pick({ person: null })}
          selected={picked.trade} onSelect={(row) => {
            pick({ trade: row.id });
            if (row.transaction_date) drawn.reach(row.transaction_date);
          }} />
        : <RecentTrades read={summary} status={status} all={insiders}
          updating={summaryUpdating || !!windows.data?.snapshotStale} />}
        <Card id="heat" scroll title={t("ui.entity.overview.heat")} info={t("ui.entity.overview.heat_unit")}
          updating={seasonUpdating} more={ticker === null ? undefined : { state: sourceContext(location),
            to: ticker ? `/analysis/monthly?tickers=${encodeURIComponent(ticker)}` : null,
            label: t("ui.entity.stock.tab.monthly") }}>
          <MonthHeat ticker={ticker} query={season} {...month} />
        </Card>
      </>}
      pages={ticker && <OpenPages ticker={ticker} address={address}
        own={[{ key: "market", label: t("ui.entity.stock.tab.market") }]} />} />
  );
}

/** A view as wide as the page, under one line that leads back to the stock. */
function WholePage({ read, tab, address, views }: BodyProps & { views: readonly Topic[] }) {
  const { t } = useTranslation();
  const { state } = useLocation();
  const { data, name, nameLoading, windows, loading } = read;
  const ticker = data?.entity.ticker ?? read.companies[0]?.ticker ?? null;
  const all: Topic[] = [
    { key: "market", label: t("ui.entity.stock.tab.market"), node: ticker
      ? <StockMarket ticker={ticker} version={windows.ticker(ticker)?.fetched_at} />
      // On the skeleton the view stands on, so the page keeps its margins when it comes.
      : loading && <StudyLayout><Cell span={12}><Skeleton className="h-112 w-full" /></Cell></StudyLayout> },
    ...views,
  ];
  const view = all.find((item) => item.key === tab)!;
  // The head stays while the views change; an open view's time and buttons go into it.
  const [time, setTime] = useState<HTMLElement | null>(null);
  const [actions, setActions] = useState<HTMLElement | null>(null);
  const own = useCallback((head: StudyHead) => <>
    {time && createPortal(fullTime(head.time), time)}{actions && createPortal(head.actions, actions)}</>, [time, actions]);
  return (
    // A view on a page skeleton keeps the page's margins itself; what stands over it takes the same.
    <div className={cn("space-y-3 has-[[data-layout]]:pt-(--page-py)",
      "has-[[data-layout]]:[&>:not([data-layout]):not(:has([data-layout]))]:px-(--page-px)")} data-stock-view={tab}>
      <PageHead title={view.label} back={{ to: address("overview"), state,
        label: nameLoading ? <Skeleton className="h-3 w-24" /> : name }}
        tabs={all.map(({ key, label }) => ({ key, label, to: address(key), state }))} current={tab}
        tabsLabel={t("ui.entity.stock.tabs")}
        after={<span className="flex flex-wrap items-baseline gap-x-2 text-block">
          {data?.entity.ticker && <span data-stock-code className="text-muted-foreground">{data.entity.ticker}</span>}
          <StockPrice ticker={data?.entity.ticker ?? null} />
          {data?.entity.ticker && <span className="flex flex-wrap items-baseline gap-x-2 text-table text-muted-foreground">
            <PriceNote ticker={data.entity.ticker} /></span>}</span>}
        time={<span ref={setTime} />} actions={<span ref={setActions} className="contents" />} />
      <HistoryFailure read={read} />
      <EntityStudyHead value={own}>{view.node}</EntityStudyHead>
    </div>
  );
}

type Topic = { key: string; label: ReactNode; node: ReactNode; order?: number };

function Body(props: BodyProps) {
  const tabs = useEntityTabs();
  const shown = (place: "side" | "page") => tabs.flatMap(({ key, label, view, order, place: own = "page" }): Topic[] =>
    view && own === place ? [{ key, label, node: view, order }] : []);
  const views = shown("page");
  const whole = props.tab === "market" || views.some((view) => view.key === props.tab);
  return whole ? <WholePage {...props} views={views} /> : <Topics {...props} topics={shown("side")} />;
}

/** A stock's page: its price and chart, and beside them the topic the link names; or one of the
 * views that take the whole page (its prices, its insiders' trades, the features' own). */
export function CompanyPage() {
  const { id = "" } = useParams();
  const [chart] = useState(createChartState);
  const [range, setRange] = useEntityRange("company");
  const [tab, address] = useStockTab();
  // The overview reads six months whatever range the insiders' trades keep.
  const read = useEntityHistory("company", id, tab === "insider" ? range : DEFAULT_RANGE);
  const { history, data, name } = read;
  // Everything the watchlist noted up to the time this page read its data has been seen, for every
  // share class of the company; a read that failed or still shows the previous page marks nothing.
  const classes = data && [data.entity.ticker, ...data.entity.other_classes];
  const opened = useOpenedMarks(id, history.isPlaceholderData ? undefined : classes);
  useMarkSeen(opened.known && classes ? classes : [],
    seenTime({ data, error: history.error, placeholder: history.isPlaceholderData }));
  return (
    <EntityExtensions sources={ENTITY_EXTENSIONS}
      entity={{ kind: "company", id, name, ready: !!data,
        ticker: !data && history.error ? null : data?.entity.ticker }}>
      <EntityChartProvider value={chart}>
        <Body read={read} marks={opened.marks} tab={tab} address={address} range={range}
          setRange={setRange} />
      </EntityChartProvider>
    </EntityExtensions>
  );
}
