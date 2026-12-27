import { createContext, useCallback, useContext, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, useLocation } from "react-router-dom";
import { ArrowUp, LoaderCircle } from "lucide-react";
import { client, unwrap } from "@/lib/api-client";
import { feedRows, rowTrades, type FeedRow } from "@/lib/feedRows";
import { freshMark, type FeedStream } from "@/lib/feedStream";
import { formatCompact, formatDay, formatEt, formatLocal } from "@/lib/format";
import { FILTERS, ORDERS, useFeedChoices, useInsiderFeed } from "@/lib/insiderFeed";
import { useStockQuotes, type PriceComparison } from "@/lib/insiderOverview";
import { keepAcross } from "@/lib/keepRead";
import { useKeptChoice } from "@/lib/keptChoice";
import { sourceContext } from "@/lib/navigation";
import { usePageVisible, useRefreshIntervals } from "@/lib/refresh";
import { TickerBatch } from "@/lib/tickerMarks";
import { cn } from "@/lib/utils";
import { useInsiderN, useTradeWindows, type Windows } from "@/lib/windows";
import { ListLayout } from "@/components/layout/list-layout";
import { SectionHead } from "@/components/shell/SectionHead";
import { Button } from "@/components/ui/button";
import { ChoiceChip } from "@/components/ui/choice-chip";
import { DataList, type DataListHandle, type ListColumn } from "@/components/ui/data-list";
import { FilterRow } from "@/components/ui/filter-row";
import { useListColumns } from "@/components/ui/list-columns";
import { PreviewPane, usePreview } from "@/components/ui/preview-pane";
import { ReadState } from "@/components/ui/read-state";
import { Segmented } from "@/components/ui/segmented";
import { RefreshError } from "@/components/ui/states";
import { Tag } from "@/components/ui/tag";
import { FeedRowPreview } from "@/components/insider/FeedRowPreview";
import { Filers, rowLink } from "@/components/insider/Filers";
import { IndexChip, IndexTrouble } from "@/components/insider/IndexFilter";
import { CurrentPrice, CurrentQuoteStatus, feedQuotes, MismatchRatio, TradePrice } from "@/components/insider/InsiderPrice";
import { Lookup } from "@/components/insider/Lookup";
import { NControl } from "@/components/insider/NControl";
import { ActionCell, AmountCell, CompanyCell, FiledMark } from "@/components/insider/TradeCells";
import { WindowCell } from "@/components/insider/WindowCell";
import { FloatingWindowNote } from "@/components/prices/PriceWaitNote";
import { WatchFilter } from "@/components/watchlist/WatchFilter";

/** What changes under the rows while they stay: read by the cells, so the columns stay the same. */
const Live = createContext<{
  prices: Record<string, PriceComparison>; windows: Windows | null; stream?: FeedStream;
}>({ prices: {}, windows: null });
const usePrice = (row: FeedRow) => useContext(Live).prices[row.priceKey];

function Company({ row }: { row: FeedRow }) {
  const { t } = useTranslation();
  const location = useLocation();
  const { stream } = useContext(Live);
  const mark = stream && freshMark(stream, row.group.id);
  const { company, ...group } = row.group;
  return (
    <CompanyCell company={{ ...group, name: company }}>
      {row.group.amendment_count > 0 && <FiledMark mark="amended" />}
      {mark && <FiledMark mark={mark} />}
      {row.more && <Link to={`/companies/${group.issuer_id}`} state={sourceContext(location)}
        className={cn("truncate text-caption text-muted-foreground underline underline-offset-2", rowLink)}>{t("ui.feed.all_at_company")}</Link>}
    </CompanyCell>
  );
}

function Traded({ row }: { row: FeedRow }) {
  const { t } = useTranslation();
  if (!row.anomaly) return formatDay(row.trader.transaction_date, { numeric: true, recent: true });
  return <Tag tone="warn" title={t("ui.feed.date_anomaly_detail", { trade: formatDay(row.anomaly.transaction_date),
    accepted: formatDay(row.anomaly.accepted_date) })}>{t("ui.feed.date_anomaly")}</Tag>;
}

const tradeKey = (row: FeedRow) => ({ ticker: row.group.ticker, issuer_id: row.group.issuer_id,
  date: row.anomaly ? null : row.trader.transaction_date });

function Move({ row, side }: { row: FeedRow; side: "before" | "after" }) {
  const { windows } = useContext(Live);
  return <WindowCell compact side={side} n={windows?.n ?? 0} ticker={windows?.ticker(row.group.ticker)}
    change={windows?.get(tradeKey(row))?.[side]} />;
}

const Now = ({ row }: { row: FeedRow }) => <CurrentPrice price={usePrice(row)} relation={false} narrow />;
const Paid = ({ row }: { row: FeedRow }) => <TradePrice price={usePrice(row)} compact />;
const Amount = ({ row }: { row: FeedRow }) => row.main ? <AmountCell summary={row.main} price={usePrice(row)} /> : "—";

function Relation({ row }: { row: FeedRow }) {
  const { t } = useTranslation();
  const relation = usePrice(row)?.relation;
  return relation ? t(`ui.overview.relation.${relation}`) : "—";
}

/** The columns; the least important give way first, and all they hold is in the preview. */
function useColumns(n: number) {
  const { t } = useTranslation();
  return useMemo((): ListColumn<FeedRow>[] => [
    { id: "filed", head: t("ui.feed.column.filed"), min: 84, grow: 0.2, link: true, cell: (row) => (
      <span className="text-muted-foreground tabular-nums" title={t("ui.feed.filed_tip", { time: formatLocal(row.group.accepted_at) })}>
        {formatEt(row.group.accepted_at, { numeric: true, recent: true, zone: false })}</span>) },
    { id: "company", head: t("ui.feed.column.company"), min: 200, grow: 2.4, priority: 0, cell: (row) => <Company row={row} /> },
    { id: "insider", head: t("ui.feed.column.insider"), min: 145, grow: 1.4, priority: 2, cell: (row) => <Filers owners={row.trader.owners} line /> },
    { id: "action", head: t("ui.feed.column.action"), min: 57, grow: 0.4, priority: 1,
      cell: (row) => row.main && <ActionCell summary={row.main} others={row.others} /> },
    { id: "shares", head: t("ui.feed.column.shares"), min: 64, grow: 0, priority: 8, numeric: true, hidden: true,
      cell: (row) => row.main?.shares != null ? formatCompact(row.main.shares) : "—" },
    { id: "amount", head: t("ui.feed.column.amount"), min: 80, grow: 0, priority: 1, numeric: true, cell: (row) => <Amount row={row} /> },
    { id: "price", head: t("ui.latest.column.price"), min: 72, grow: 0, priority: 6, numeric: true, cell: (row) => <Paid row={row} /> },
    { id: "now", head: t("ui.latest.column.now"), min: 138, grow: 0, priority: 1, numeric: true, cell: (row) => <Now row={row} /> },
    { id: "relation", head: t("ui.feed.column.compare"), min: 72, grow: 0, priority: 9, hidden: true, cell: (row) => <Relation row={row} /> },
    { id: "before", head: t("ui.window.before_head", { n }), label: t("ui.window.before_head_long", { n }), min: 62, grow: 0, priority: 5,
      numeric: true, cell: (row) => <Move row={row} side="before" /> },
    { id: "after", head: t("ui.window.after_head", { n }), label: t("ui.window.after_head_long", { n }), min: 62, grow: 0, priority: 4,
      numeric: true, cell: (row) => <Move row={row} side="after" /> },
    { id: "traded", head: t("ui.feed.column.traded"), min: 78, grow: 0, priority: 3, numeric: true, cell: (row) => <Traded row={row} /> },
  ], [t, n]);
}

/** Every Insider filing as it comes, one line per filer and action, and the chosen one in full. */
export function LatestFilingsPage() {
  const { t } = useTranslation();
  const visible = usePageVisible();
  const intervals = useRefreshIntervals();
  const choices = useFeedChoices({ path: "/insiders/latest", scope: "home" });
  const { filter, order, index, setIndex, watch, watchChoice, setWatch, choose } = choices;
  const [atTop, setAtTop] = useState(true);
  const feed = useInsiderFeed(choices, atTop);
  const { data, stream, pending, merging, loadMore, moreError } = feed;
  const rows = useMemo(() => feedRows(data?.groups ?? []), [data?.groups]);
  const byId = useMemo(() => new Map(rows.map((row) => [row.id, row])), [rows]);

  // The chosen line stays while new ones come in above it; without a choice, the first one seen.
  const [chosen, setChosen] = useKeptChoice("latest");
  const [first, setFirst] = useState<string | null>(null);
  const id = [chosen, first].find((item) => item && byId.has(item)) ?? rows[0]?.id ?? null;
  if (id !== first && (!chosen || !byId.has(chosen))) setFirst(id);

  // Prices are asked for the lines on screen only.
  const [seen, setSeen] = useState<readonly string[]>([]);
  const shown = useMemo(() => seen.flatMap((item) => byId.get(item) ?? []), [seen, byId]);
  const symbols = useMemo(() => [...new Set(shown.flatMap((row) => row.group.quote_symbol ?? []))].sort(), [shown]);
  const { error: quoteError } = useStockQuotes(symbols);
  const revisions = useMemo(() => [...new Set(shown.map((row) => row.group.revision_id))].sort().join(","), [shown]);
  const pricesKey = ["insider-feed-prices", revisions];
  const prices = useQuery({
    queryKey: pricesKey,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/insider/feed-prices", { params: { query: { revisions } }, signal })),
    enabled: visible && !!revisions,
    refetchInterval: visible ? intervals.home_poll_seconds * 1000 : false,
    // Rows still on screen keep their prices and checks while the next set loads.
    placeholderData: keepAcross(pricesKey, 1),
  });
  const { n: wanted } = useInsiderN();
  const windows = useTradeWindows(useMemo(() => shown.map(tradeKey), [shown]), wanted, visible);
  const live = useMemo(() => ({ prices: prices.data?.items ?? {}, windows, stream: data }), [prices.data, windows, data]);
  const tickers = useMemo(() => (data?.groups ?? []).map((group) => group.ticker), [data?.groups]);

  const list = useListColumns("insider.latest", useColumns(windows.n));
  const preview = usePreview();
  const handle = useRef<DataListHandle>(null);
  const showNew = () => {
    handle.current?.scrollToTop();
    void feed.apply();
  };
  const entering = useCallback((row: FeedRow) => !!data && freshMark(data, row.group.id) === "new", [data]);
  const href = useCallback((row: FeedRow) => `/transactions/${(rowTrades(row) ?? row.group.transactions)[0]?.id ?? ""}`, []);
  const reset = index !== "all" || watchChoice === "true" || filter !== "focus" ? () => {
    setIndex("all");
    setWatch("false");
    choose("filter", "focus", "focus");
  } : undefined;
  const failed = quoteError ?? prices.error ?? (data ? stream.error : null);
  const row = id ? byId.get(id) : undefined;

  return (
    <Live.Provider value={live}>
    <MismatchRatio.Provider value={prices.data?.price_mismatch_ratio ?? null}>
    <TickerBatch tickers={tickers}>
      <ListLayout
        head={<SectionHead time={data && (merging
          ? <span className="inline-flex items-center gap-1"><LoaderCircle className="size-3 motion-safe:animate-spin" />{t("ui.feed.merging")}</span>
          : t("ui.feed.as_of", { time: formatEt(data.asOf) }))} actions={<Lookup />} />}
        filters={<FilterRow label={t("ui.filter.label")} onReset={reset}
          primary={<Segmented label={t("ui.feed.filter_label")} value={filter} onValue={(value) => choose("filter", value, "focus")}
            options={FILTERS.map((value) => ({ value, label: t(`ui.feed.filter.${value}`),
              title: value === "focus" ? t("ui.feed.filter_tip.focus") : undefined }))} />}
          facets={<>
            <ChoiceChip facet="order" label={t("ui.feed.order_label")} value={order} changed={order !== "accepted"}
              onValue={(value) => choose("order", value, "accepted")}
              options={ORDERS.map((value) => ({ value, label: t(`ui.feed.order.${value}`) }))} />
            <IndexChip value={index} choose={setIndex} />
            <WatchFilter chosen={watchChoice === "true"} choose={(on) => setWatch(String(on))} />
            <NControl today={windows.today} />
          </>}
          end={list.settings} />}
        summary={<div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-caption">
          <IndexTrouble value={index} />
          {/* The line is there as the page opens: the list below does not move when the prices come. */}
          {prices.isPending && (!data || rows.length > 0) && <span aria-hidden>{"\u00a0"}</span>}
          <CurrentQuoteStatus quotes={feedQuotes(prices.data?.items, data?.groups)} />
          {failed && <RefreshError error={failed} className="text-warn" />}
        </div>}
        preview={<PreviewPane preview={preview} id={id} label={t("ui.latest.preview")} empty={null}>
          {() => row && data ? <FeedRowPreview row={row} session={data.latest} /> : null}
        </PreviewPane>}
      >
        {pending > 0 && !atTop && (
          <div className="pointer-events-none sticky top-[calc(var(--bar-height)+0.5rem)] z-20 flex h-0 justify-center">
            <Button size="control" onClick={showNew} data-testid="new-trades" className="pointer-events-auto rounded-full shadow-md">
              <ArrowUp />{t("ui.feed.new_trades", { count: pending })}
            </Button>
          </div>
        )}
        <ReadState read={stream} skeleton="list" fill>
          {() => (
            <DataList ref={handle} label={t("ui.latest.list")} rows={rows} rowId={rowId} columns={list.columns} height="fit"
              selected={id} onSelect={setChosen} onOpen={preview.show} href={href} serverSorted remember="latest"
              onVisible={setSeen} onTop={setAtTop} entering={entering} onEnd={data?.nextCursor && !moreError ? loadMore : undefined}
              empty={<p className="py-10 text-center text-muted-foreground">{t(watch ? "ui.watchlist.feed_empty" : "ui.feed.empty")}</p>}
              footer={<div className="flex h-12 items-center justify-center text-caption text-muted-foreground">
                {feed.loadingMore ? <span className="inline-flex items-center gap-1.5">
                  <LoaderCircle className="size-3.5 motion-safe:animate-spin" />{t("ui.feed.loading_more")}</span>
                  : moreError ? <Button variant="ghost" size="control" onClick={() => void loadMore()}>{t("ui.feed.retry_more")}</Button>
                    : !data?.nextCursor && t("ui.feed.end")}
              </div>} />
          )}
        </ReadState>
        {/* Over the end of the list: a note that moved the rows would change which stocks are
            visible, and with them the wait it is about. */}
        <FloatingWindowNote windows={windows} />
      </ListLayout>
    </TickerBatch>
    </MismatchRatio.Provider>
    </Live.Provider>
  );
}

const rowId = (row: FeedRow) => row.id;
