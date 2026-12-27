import {
  lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type FocusEvent, type PointerEvent,
  type RefObject,
} from "react";
import { useQuery } from "@tanstack/react-query";
import { useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowUp, LoaderCircle } from "lucide-react";
import { client, unwrap } from "@/lib/api-client";
import { FEED_HIDDEN, FITTED, feedColumns } from "@/lib/feedColumns";
import { freshMark, type FeedStream } from "@/lib/feedStream";
import { formatEt } from "@/lib/format";
import { useFeedChoices, useInsiderFeed } from "@/lib/insiderFeed";
import { useStockQuotes, useVisibleStocks } from "@/lib/insiderOverview";
import { keepAcross } from "@/lib/keepRead";
import { sourceContext } from "@/lib/navigation";
import { usePageWide } from "@/lib/pageWidth";
import { usePageVisible, useRefreshIntervals } from "@/lib/refresh";
import { TickerBatch } from "@/lib/tickerMarks";
import { cn } from "@/lib/utils";
import { useColumnChoices } from "@/lib/viewPrefs";
import { useVirtualRows } from "@/lib/virtualRows";
import { useInsiderN, useTradeWindows } from "@/lib/windows";
import { PageLanguage } from "@/components/PageLanguage";
import { CurrentQuoteStatus, feedQuotes, MismatchRatio } from "@/components/insider/InsiderPrice";
import { WindowWaitNote } from "@/components/prices/PriceWaitNote";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { FilterRow } from "@/components/ui/filter-row";
import { PreviewPane, usePreview } from "@/components/ui/preview-pane";
import { ReadState } from "@/components/ui/read-state";
import { BlockSkeleton, RefreshError } from "@/components/ui/states";
import { FeedOptions, useAppliedFilters } from "./FeedOptions";
import { FeedColumnChoice, FeedHead, FeedPrices, FeedRow, FeedTrade, FeedWindows } from "./FeedRow";

const TradeDetail = lazy(() => import("@/components/insider/trade/TradeDetail").then((m) => ({ default: m.TradeDetail })));

// A row before it is drawn: the company, one insider and the line under it.
const ROW = 78;
const FLOATING_NOTE = "fixed right-4 bottom-4 z-30 max-w-[calc(100vw-2rem)] rounded-control bg-popover px-3 py-2 shadow-md";
const ENTER = "animate-in fade-in-0 slide-in-from-top-4 duration-arrive ease-settle fill-mode-backwards";

/** An element's width in widths of its letters, followed as it changes (null until measured). */
function useEmWidth(element: RefObject<HTMLElement | null>) {
  const [width, setWidth] = useState<number | null>(null);
  useLayoutEffect(() => {
    const box = element.current;
    if (!box) return;
    const measure = () => setWidth(box.clientWidth / (parseFloat(getComputedStyle(box).fontSize) || 13));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    return () => observer.disconnect();
  }, [element]);
  return width;
}

/** The time, read again every few seconds: the marks of what just came fade by it. */
function useNow() {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 3000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

/** Whether the reader is on the list: the pointer over it, or the keyboard in it. Not a finger,
 * which stays nowhere. */
function useHeld() {
  const [pointer, setPointer] = useState(false);
  const [focus, setFocus] = useState(false);
  return { held: pointer || focus, letGo: () => setFocus(false), watch: {
    onPointerEnter: (event: PointerEvent) => { if (event.pointerType === "mouse") setPointer(true); },
    onPointerLeave: () => setPointer(false),
    onFocus: (event: FocusEvent) => setFocus(event.target.matches(":focus-visible")),
    onBlur: () => setFocus(false),
  } };
}

/** What the visible rows need beside the feed: current prices, and the changes before and after
 * where the list shows them (`changes`). */
function useRowPrices(list: RefObject<HTMLElement | null>, groups: FeedStream["groups"], drawn: string, changes: boolean) {
  const visible = usePageVisible();
  const intervals = useRefreshIntervals();
  const { n: chosen } = useInsiderN();
  const stocks = useVisibleStocks(list, drawn);
  const { error: quoteError } = useStockQuotes(stocks.symbols);
  const revisions = stocks.ids.join(",");
  const pricesKey = ["insider-feed-prices", revisions];
  const prices = useQuery({
    queryKey: pricesKey,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/insider/feed-prices", { params: { query: { revisions } }, signal })),
    enabled: visible && !!revisions,
    refetchInterval: visible ? intervals.home_poll_seconds * 1000 : false,
    // Rows still on screen keep their prices and checks while the next set loads.
    placeholderData: keepAcross(pricesKey, 1),
  });
  const keys = useMemo(() => groups.filter((group) => stocks.ids.includes(group.revision_id))
    .flatMap((group) => group.trader_groups.map((trader) => (
      { ticker: group.ticker, date: trader.transaction_date, issuer_id: group.issuer_id }))),
  // The visible rows by name: their list is a new one at every scroll.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  [groups, revisions]);
  const windows = useTradeWindows(keys, chosen, visible && changes);
  return { prices, windows, quoteError };
}

type Feed = ReturnType<typeof useInsiderFeed>;

function Rows({ feed, data, box, list, drawnRows, onTop }: {
  feed: Feed; data: FeedStream; box?: RefObject<HTMLElement | null>; list: RefObject<HTMLDivElement | null>;
  drawnRows: (ids: string) => void; onTop: (atTop: boolean, toTop: () => void) => void;
}) {
  const { t } = useTranslation();
  const { groups, nextCursor } = data;
  const { loadMore, loadingMore, moreError } = feed;
  const now = useNow();
  const ids = useMemo(() => groups.map((group) => group.id), [groups]);
  const head = useRef<HTMLDivElement>(null);
  const virtual = useVirtualRows({ ids, list, box, head, estimate: () => ROW, remember: "feed" });
  const { items, atTop, toTop, range } = virtual;
  useEffect(() => { onTop(atTop, toTop); });
  const drawn = items.map((item) => groups[item.index]?.revision_id).join(",");
  useEffect(() => { drawnRows(drawn); }, [drawn, drawnRows]);
  const last = range?.endIndex ?? -1;
  useEffect(() => {
    if (nextCursor && !moreError && last >= groups.length - 5) void loadMore();
  }, [last, groups.length, nextCursor, moreError, loadMore]);
  // Every loaded row's code, so the marks beside the codes are read together.
  const tickers = useMemo(() => groups.map((group) => group.ticker), [groups]);
  return (
    <TickerBatch tickers={tickers}>
      <div ref={head} className={cn("sticky z-10 bg-card empty:hidden", box ? "top-0" : "top-(--bar-height)")}><FeedHead /></div>
      <div ref={list} className="relative shrink-0" style={{ height: virtual.total }} data-testid="feed-list">
        <div style={{ transform: `translateY(${virtual.offset}px)` }}>
          {items.map((item) => {
            const group = groups[item.index];
            if (!group) return null;
            const mark = freshMark(data, group.id, now);
            return (
              <div key={item.key} ref={virtual.measure} data-index={item.index}
                data-quote-symbol={group.quote_symbol ?? ""} data-price-ids={group.revision_id}>
                <div className={cn(mark === "new" && ENTER)}
                  style={mark === "new" ? { animationDelay: `${Math.min(item.index, 8) * 50}ms` } : undefined}>
                  <FeedRow group={group} mark={mark} />
                </div>
              </div>
            );
          })}
        </div>
      </div>
      <div className="flex min-h-12 shrink-0 items-center justify-center text-caption text-muted-foreground">
        {loadingMore ? (
          <span className="inline-flex items-center gap-1.5">
            <LoaderCircle className="size-3.5 motion-safe:animate-spin" />{t("ui.feed.loading_more")}</span>
        ) : moreError ? (
          <Button variant="ghost" size="control" onClick={() => void loadMore()}>{t("ui.feed.retry_more")}</Button>
        ) : !nextCursor ? t("ui.feed.end") : null}
      </div>
    </TickerBatch>
  );
}

/** The filings themselves; ``box``: what scrolls, without one the page does. */
function FeedBody({ choices, box, columns, options }: {
  choices: ReturnType<typeof useFeedChoices>; box?: RefObject<HTMLElement | null>;
  columns: ReturnType<typeof feedColumns>;
  options: (windows: ReturnType<typeof useTradeWindows>) => void;
}) {
  const { t } = useTranslation();
  const list = useRef<HTMLDivElement>(null);
  const { held, letGo, watch } = useHeld();
  const [atTop, setAtTop] = useState(true);
  const top = useRef(() => {});
  const onTop = useCallback((now: boolean, toTop: () => void) => {
    setAtTop(now);
    top.current = toTop;
  }, []);
  const live = atTop && !held;
  const feed = useInsiderFeed(choices, live);
  const { stream, data, pending, merging, apply } = feed;
  const [drawn, setDrawn] = useState("");
  const { prices, windows, quoteError } = useRowPrices(list, data?.groups ?? [], drawn,
    columns.before || columns.after);
  const { n } = windows;
  const shared = useMemo(() => ({ windows, n }), [windows, n]);
  useEffect(() => { options(windows); });
  // Room below the last row for the floating notice. Once given it stays: taking it back at the
  // end of the list would scroll it, change which stocks are visible and with them the wait.
  const [noteRoom, setNoteRoom] = useState(false);
  if ((windows.stalled || windows.error) && !noteRoom) setNoteRoom(true);
  const showNew = async () => {
    // The button goes, and with it the focus, which no event tells of.
    letGo();
    // A block goes to its very top, over what stands above the rows too.
    if (box) box.current?.scrollTo({ top: 0, behavior: "instant" });
    else top.current();
    await apply();
  };
  return (
    // The rows hold their own place when others come above them; the browser would do it again.
    <div {...watch} className="flex min-w-0 flex-1 flex-col [overflow-anchor:none]" data-feed-scroll={box ? "block" : "page"}>
      <p className="mb-1.5 flex min-h-[1lh] flex-wrap items-center gap-x-3 text-caption text-muted-foreground tabular-nums"
        data-feed-as-of>
        {merging ? (
          <span className="inline-flex items-center gap-1">
            <LoaderCircle className="size-3 motion-safe:animate-spin" />{t("ui.feed.merging")}</span>
        ) : data && <span>{t("ui.feed.as_of", { time: formatEt(data.asOf) })}</span>}
        <CurrentQuoteStatus quotes={feedQuotes(prices.data?.items, data?.groups)} />
        {(quoteError ?? prices.error) && <RefreshError error={(quoteError ?? prices.error)!} className="text-warn" />}
      </p>
      {pending > 0 && !live && (
        <div className={cn("pointer-events-none sticky z-20 flex h-0 justify-center",
          box ? "top-2" : "top-[calc(var(--bar-height)+8px)]")}>
          <Button size="control" onClick={() => void showNew()} data-testid="new-trades"
            className="pointer-events-auto rounded-full shadow-md animate-in fade-in-0 duration-pop">
            <ArrowUp />{t("ui.feed.new_trades", { count: pending })}</Button>
        </div>
      )}
      <WindowWaitNote windows={windows} className={FLOATING_NOTE} />
      <FeedColumnChoice.Provider value={columns}>
      <FeedWindows.Provider value={shared}>
      <FeedPrices.Provider value={prices.data?.items ?? {}}>
      <MismatchRatio.Provider value={prices.data?.price_mismatch_ratio ?? null}>
        <ReadState read={stream} skeleton="list" fill empty={(shown) => !shown.groups.length && {
          title: t(choices.watch ? "ui.watchlist.feed_empty" : "ui.feed.empty") }}>
          {(shown) => <Rows feed={feed} data={shown} box={box} list={list} drawnRows={setDrawn} onTop={onTop} />}
        </ReadState>
      </MismatchRatio.Provider>
      </FeedPrices.Provider>
      </FeedWindows.Provider>
      </FeedColumnChoice.Provider>
      {noteRoom && <div aria-hidden className="h-24 shrink-0" />}
    </div>
  );
}

/**
 * The whole market's Insider filings as they are published. At its top, new ones drop in at once;
 * while the reader is further down, or on the list with the pointer or the keyboard, nothing moves
 * and a button says how many wait. Scrolling down loads older ones of the same reading session. It
 * scrolls in its own block on a wide page and with the page on a narrow one. An insider's line opens
 * the trade beside the page.
 */
export function InsiderFeed() {
  const { t } = useTranslation();
  const location = useLocation();
  const wide = usePageWide();
  const box = useRef<HTMLDivElement>(null);
  const choices = useFeedChoices({ path: "/", scope: "home" });
  const applied = useAppliedFilters(choices);
  const columnChoices = useColumnChoices("home.feed", FEED_HIDDEN, FITTED);
  const measured = useRef<HTMLDivElement>(null);
  const width = useEmWidth(measured);
  const columns = useMemo(() => feedColumns(width, columnChoices.choices), [width, columnChoices.choices]);
  const [trade, setTrade] = useState<string | null>(null);
  const preview = usePreview();
  const open = useCallback((id: string) => { setTrade(id); preview.show(); }, [preview.show]);
  const [windows, setWindows] = useState<Pick<ReturnType<typeof useTradeWindows>, "n" | "today"> | null>(null);
  const keepWindows = useCallback(({ n, today }: ReturnType<typeof useTradeWindows>) => setWindows((old) =>
    old && old.n === n && old.today === today ? old : { n, today }), []);
  return (
    <Card title={t("ui.home.feed.title")} scroll={wide} bodyRef={box} bodyClassName="text-table"
      note={[t(choices.index === "all" ? "ui.home.feed.market" : `ui.overview.index.${choices.index}`),
        t(`ui.feed.filter.${choices.filter}`)].join(" · ")}
      more={{ to: "/insiders", label: t("ui.home.all"), state: sourceContext(location) }}
      actions={<FeedOptions choices={choices} changed={applied.length} columns={columns} columnChoices={columnChoices}
        n={windows?.n ?? 5} today={windows?.today} />}>
      <div ref={measured} className="shrink-0" data-feed-layout={columns.table ? "table" : "lines"} />
      {applied.length > 0 && <FilterRow label={t("ui.filter.label")} applied={applied} className="mb-2 shrink-0"
        onReset={() => applied.forEach((chip) => chip.onRemove())} />}
      <FeedTrade.Provider value={open}>
        <FeedBody key={wide ? "box" : "page"} choices={choices} box={wide ? box : undefined} columns={columns} options={keepWindows} />
      </FeedTrade.Provider>
      <PreviewPane sheetOnly preview={preview} id={trade} label={t("ui.home.feed.trade")}>
        {(id) => <Suspense fallback={<BlockSkeleton height="h-96" />}>
          <PageLanguage namespaces={["insider", "translation"]}><TradeDetail id={id} /></PageLanguage></Suspense>}
      </PreviewPane>
    </Card>
  );
}
