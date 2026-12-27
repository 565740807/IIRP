import { useEffect, useMemo, useRef } from "react";
import {
  useMutation, useMutationState, useQuery, useQueryClient, type QueryClient,
} from "@tanstack/react-query";
import i18n from "@/i18n";
import { client, unwrap, unwrapSnapshot, staleSnapshotInterval, type Schemas,
  type Snapshot } from "@/lib/api-client";
import { directionClass, formatEt, formatPrice, formatSignedRatio } from "@/lib/format";
import { overnightTrade } from "@/lib/overnight";
import { usePageVisible, useRefreshIntervals } from "@/lib/refresh";
import { useMaySave } from "@/lib/access";
import { tickerKey } from "@/lib/tickerMarks";
import { dateFormat } from "@/lib/intl";

/**
 * The watched stock codes, kept on the server (one list for every browser).
 * Codes compare as everywhere else (tickerKey: BRK.B is BRK-B). Every page reads
 * the one list query, so marks beside many codes cost a single request.
 */
export type Watchlist = Schemas["WatchlistOutput"];
export type WatchlistEntry = Schemas["WatchlistEntry"];

export const WATCHLIST_KEY = ["watchlist"] as const;

/** The reader's own watchlist; a guest without an identity has none (and reads none). */
export function useWatchlist() {
  const saves = useMaySave();
  return useQuery({
    queryKey: WATCHLIST_KEY,
    enabled: saves,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/watchlist", { signal })),
    staleTime: 5 * 60_000,
  });
}

/** The watched codes in their compared form. */
export function useWatchedSet(): ReadonlySet<string> {
  const { data } = useWatchlist();
  return useMemo(() => new Set((data?.items ?? []).map((item) => item.ticker)), [data]);
}

export function useIsWatched(ticker: string | null | undefined) {
  const watched = useWatchedSet();
  const key = tickerKey(ticker);
  return !!key && watched.has(key);
}

/** The list with one code added (at the end) or removed, as the server will keep it. */
export function withCode(list: Watchlist, key: string, watched: boolean): Watchlist {
  if (!watched) return { ...list, items: list.items.filter((item) => item.ticker !== key) };
  if (list.items.some((item) => item.ticker === key)) return list;
  const added: WatchlistEntry = { ticker: key, name: null, issuer_id: null, local: true,
    added_at: new Date().toISOString(), seen_at: null };
  return { ...list, items: [...list.items, added] };
}

/** Items in the order of ``tickers``; items it does not name keep their place after them. */
export function inOrder<T extends { ticker: string }>(items: readonly T[],
  tickers: readonly string[]) {
  const place = new Map(tickers.map((ticker, index) => [ticker, index]));
  return [...items].sort((a, b) =>
    (place.get(a.ticker) ?? tickers.length) - (place.get(b.ticker) ?? tickers.length));
}

/**
 * Queries that depend on the list (a view filtered to it, its news) carry this
 * element in their key; they are read again once the server has a change.
 */
export const WATCH_DEPENDENT = "watchlist";

export function refreshWatchViews(queryClient: QueryClient) {
  void queryClient.invalidateQueries({
    predicate: (query) => query.queryKey.indexOf(WATCH_DEPENDENT) > 0,
  });
}

/**
 * Add or remove one code. The change shows at once (a removed code also leaves the side
 * panel); when the server refuses it, the list and the panel return to what they were and
 * the error is returned for the caller to show.
 */
const TOGGLE_KEY = ["watch-toggle"] as const;

export function useWatchToggle() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationKey: TOGGLE_KEY,
    // One after another, so the list ends as the reader's last click left it.
    scope: { id: "watch-toggle" },
    mutationFn: ({ key, watched }: { key: string; watched: boolean }) =>
      unwrap(watched
        ? client.POST("/api/v1/watchlist", { body: { ticker: key } })
        : client.DELETE("/api/v1/watchlist/{ticker}", { params: { path: { ticker: key } } })),
    onMutate: async ({ key, watched }) => {
      await Promise.all([queryClient.cancelQueries({ queryKey: WATCHLIST_KEY }),
        !watched && queryClient.cancelQueries({ queryKey: BOARD_KEY })]);
      const previous = queryClient.getQueryData<Watchlist>(WATCHLIST_KEY);
      if (previous) queryClient.setQueryData<Watchlist>(WATCHLIST_KEY, withCode(previous, key, watched));
      // A new code has no price yet: the panel shows it once the board is read again.
      const board = watched ? undefined : queryClient.getQueryData<WatchBoard>(BOARD_KEY);
      if (board) queryClient.setQueryData<WatchBoard>(BOARD_KEY,
        { ...board, items: board.items.filter((item) => item.ticker !== key) });
      return { previous, board };
    },
    onError: (_error, _change, context) => {
      if (context?.previous) queryClient.setQueryData(WATCHLIST_KEY, context.previous);
      if (context?.board) queryClient.setQueryData(BOARD_KEY, context.board);
      void queryClient.invalidateQueries({ queryKey: WATCHLIST_KEY });
      refreshWatchViews(queryClient);
    },
    onSuccess: (data) => {
      // While another change waits, the list on screen already has it and this answer does not.
      if (queryClient.isMutating({ mutationKey: TOGGLE_KEY }) > 1) return;
      queryClient.setQueryData(WATCHLIST_KEY, data);
      refreshWatchViews(queryClient);
    },
  });
}

/**
 * The codes whose removal the server has not answered yet: a board read that lands meanwhile
 * still lists them, and the side panel leaves them out until the removal settles.
 */
export function useRemoving(): readonly string[] {
  return useMutationState({
    filters: { mutationKey: TOGGLE_KEY, status: "pending" },
    select: (mutation) => mutation.state.variables as { key: string; watched: boolean },
  }).flatMap((change) => (change.watched ? [] : [change.key]));
}

export type WatchBoard = Snapshot<Schemas["WatchlistBoard"]>;
export type BoardItem = Schemas["BoardItem"];

/**
 * A row's extended-hours line, "Post 345.95 +0.62%": the pre-market or after-hours price and
 * its change against the regular close, both as the server gives them (null: no line). A
 * price shown past its own session (after hours overnight, over weekends and holidays) names
 * the time it was quoted, "Post 7:58 PM". The overnight trade is not a line of its own: it
 * takes the row's price and change (``overnightQuote``).
 */
export function extendedLine(item: Pick<BoardItem, "extended" | "quote">,
  period: WatchBoard["period"]) {
  const extended = item.extended;
  if (!extended) return null;
  const session = i18n.t(`ui.watchlist.rail.extended.${extended.session}`);
  return {
    label: period === extended.session ? session : i18n.t("ui.watchlist.rail.extended.at",
      { session, time: formatEt(extended.at, { date: false, zone: false }) }),
    price: formatPrice(extended.price, item.quote.currency),
    change: formatSignedRatio(extended.change, 2),
    tone: directionClass(extended.change),
    title: formatEt(extended.at),
  };
}

/**
 * In the overnight hours, a row's overnight trade in place of its price and change, with on
 * hover its time, the session it counts toward and its source (``overnightTrade``); null
 * without a trade (nothing is added for a night without one) and at other times.
 */
export function overnightQuote(item: Pick<BoardItem, "quote" | "overnight">,
  period: WatchBoard["period"]) {
  return period === "overnight" ? overnightTrade(item.overnight, item.quote.currency) : null;
}

/**
 * The side panel's list: every watched code with its name, today's price and change
 * (as each stock's header shows them) and whether its prices stopped; a local read,
 * read again every few seconds while the market is open, pre-market or after hours,
 * and not at all while the panel is hidden (``enabled``).
 */
export const BOARD_KEY = ["watchlist-board", WATCH_DEPENDENT] as const;

const readBoard = ({ signal }: { signal: AbortSignal }) =>
  unwrapSnapshot(client.GET("/api/v1/watchlist/board", { signal }));

/** Reads the board once while nothing shows it yet, so that what will show it has its stocks. */
export function useBoardAhead(wanted: boolean) {
  const queries = useQueryClient();
  const saves = useMaySave();
  useEffect(() => {
    if (wanted && saves) {
      void queries.prefetchQuery({ queryKey: BOARD_KEY, queryFn: readBoard, staleTime: Infinity });
    }
  }, [wanted, saves, queries]);
}

export function useWatchBoard(enabled = true) {
  const visible = usePageVisible();
  const intervals = useRefreshIntervals();
  const saves = useMaySave();
  return useQuery({
    queryKey: BOARD_KEY,
    enabled: enabled && saves,
    queryFn: readBoard,
    refetchInterval: (query) => {
      if (!visible) return false;
      const stale = staleSnapshotInterval(query.state.data);
      const usual = query.state.data?.period !== "closed"
        ? intervals.home_poll_seconds * 1000 : false;
      return stale && usual ? Math.min(stale, usual) : stale || usual;
    },
  });
}

/** A row with today's change and, in the overnight hours, its overnight trade. */
type ChangeRow = { quote: { change?: string | null }; overnight?: BoardItem["overnight"] };

/**
 * The change a row shows and is sorted by: in the overnight hours, the overnight trade's change
 * when there is a trade (``overnightQuote``), else today's change as the server gives it.
 */
export function rowChange(item: ChangeRow, period?: WatchBoard["period"]) {
  const night = item.overnight;
  if (period === "overnight" && night?.state === "trade" && night.price != null) return night.change;
  return item.quote.change;
}

/**
 * The panel sorted by the change each row shows (``rowChange``), highest first: no number is
 * worked out here; stocks without a change come last, and equal changes keep list order.
 */
export function byChange<T extends ChangeRow>(items: readonly T[], period?: WatchBoard["period"]) {
  const change = (item: T) => {
    const value = rowChange(item, period);
    return value == null ? null : Number(value);
  };
  return [...items].sort((a, b) => {
    const first = change(a), second = change(b);
    if (first !== null && second !== null) return second - first;
    return (first === null ? 1 : 0) - (second === null ? 1 : 0);
  });
}

/** A sector among the watched stocks, with how many of them it has. */
export type RailSector = { id: string; name_key: string; count: number };

export const OTHER_SECTOR = "other";

/**
 * The sectors the board gives the watched stocks (none is worked out here): most stocks
 * first, ties in the order they first appear in the list, and "other" last.
 */
export function sectorCounts(items: readonly { sector: { id: string; name_key: string } }[]) {
  const found = new Map<string, RailSector>();
  for (const { sector } of items) {
    const seen = found.get(sector.id);
    if (seen) seen.count += 1;
    else found.set(sector.id, { ...sector, count: 1 });
  }
  const last = (item: RailSector) => (item.id === OTHER_SECTOR ? 1 : 0);
  // Array sort is stable: equal counts keep their first appearance.
  return [...found.values()].sort((a, b) => last(a) - last(b) || b.count - a.count);
}

/** The rows of one sector, or every row for null. */
export function inSector<T extends { sector: { id: string } }>(items: readonly T[],
  sector: string | null) {
  return sector === null ? [...items] : items.filter((item) => item.sector.id === sector);
}

/**
 * The whole list's order after the shown rows were put in a new order: they take the places
 * the shown rows held, in their new order, and every hidden code keeps its own place.
 */
export function withShownOrder(all: readonly string[], shown: readonly string[]) {
  const moved = new Set(shown);
  let next = 0;
  return all.map((ticker) => (moved.has(ticker) ? shown[next++] : ticker));
}

/**
 * Put the list in a new order (every watched code once). The side panel and the list
 * show it at once (the panel keeps it while saving, ``variables``); when the server
 * refuses, both return to what they were, are read again, and the error is returned for
 * the caller to show.
 */
export function useWatchOrder() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (tickers: string[]) =>
      unwrap(client.PUT("/api/v1/watchlist/order", { body: { tickers } })),
    onMutate: async (tickers) => {
      await Promise.all([queryClient.cancelQueries({ queryKey: BOARD_KEY }),
        queryClient.cancelQueries({ queryKey: WATCHLIST_KEY })]);
      const board = queryClient.getQueryData<WatchBoard>(BOARD_KEY);
      const list = queryClient.getQueryData<Watchlist>(WATCHLIST_KEY);
      if (board) queryClient.setQueryData<WatchBoard>(BOARD_KEY,
        { ...board, items: inOrder(board.items, tickers) });
      if (list) queryClient.setQueryData<Watchlist>(WATCHLIST_KEY,
        { ...list, items: inOrder(list.items, tickers) });
      return { board, list };
    },
    onError: (_error, _tickers, context) => {
      if (context?.board) queryClient.setQueryData(BOARD_KEY, context.board);
      if (context?.list) queryClient.setQueryData(WATCHLIST_KEY, context.list);
      void queryClient.invalidateQueries({ queryKey: WATCHLIST_KEY });
    },
    onSuccess: (data) => {
      queryClient.setQueryData(WATCHLIST_KEY, data);
      // A board read that landed while saving carries the old order: put the saved one in
      // place first, so the rows do not jump back before the board is read again.
      queryClient.setQueryData<WatchBoard>(BOARD_KEY, (board) => board &&
        { ...board, items: inOrder(board.items, data.items.map((item) => item.ticker)) });
    },
    // A board read that started before the change was saved may carry the old order.
    onSettled: () => void queryClient.invalidateQueries({ queryKey: BOARD_KEY }),
  });
}

/** Add every code of a pasted text; the list and the views that depend on it are read again. */
export function useWatchImport() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (value: string) =>
      unwrap(client.POST("/api/v1/watchlist/import", { body: { text: value } })),
    onSuccess: ({ items, limit, acknowledged_at, move_threshold }) => {
      queryClient.setQueryData(WATCHLIST_KEY, { items, limit, acknowledged_at, move_threshold });
      refreshWatchViews(queryClient);
    },
  });
}

/**
 * The time a company page read its data, once that read is the page's own and succeeded:
 * null while it loads, shows the previous page's data, failed, or found nothing saved.
 */
export function seenTime(read: { data?: { as_of?: string | null; status?: string | null } | null;
  error?: unknown; placeholder?: boolean }) {
  if (read.error || read.placeholder || !read.data || read.data.status === "NOT_FETCHED") return null;
  return read.data.as_of ?? null;
}

/** The watched codes among a company's share classes, each once in its compared form. */
export function watchedCodes(tickers: readonly (string | null | undefined)[],
  watched: ReadonlySet<string>) {
  return [...new Set(tickers.map(tickerKey))].filter((key) => key && watched.has(key));
}

/**
 * A company page read its data at ``at``: the news of each of its share classes that is
 * watched (``tickers``; the server counts an issuer's trades for every class) up to then
 * has been seen (the server keeps only a later time and never one after now). Sent once per
 * code and time; the views that show news are read again. The list itself is left as it
 * is (no view shows ``seen_at``), so the page that sent it does not draw again.
 */
export function useMarkSeen(tickers: readonly (string | null | undefined)[], at: string | null) {
  const queryClient = useQueryClient();
  const watched = useWatchedSet();
  const codes = watchedCodes(tickers, watched);
  const sent = useRef(new Map<string, string>());
  // read-ok: sent by the page itself; the mark stays until a later visit is noted.
  const seen = useMutation({
    mutationFn: ({ code, time }: { code: string; time: string }) =>
      unwrap(client.PUT("/api/v1/watchlist/{ticker}/seen",
        { params: { path: { ticker: code } }, body: { at: time } })),
    onSuccess: () => refreshWatchViews(queryClient),
  });
  const { mutate } = seen;
  const wanted = codes.join(" ");
  useEffect(() => {
    if (!at) return;
    for (const code of wanted ? wanted.split(" ") : []) {
      if (sent.current.get(code) === at) continue;
      sent.current.set(code, at);
      mutate({ code, time: at });
    }
  }, [wanted, at, mutate]);
}

/** Everything told of the watched stocks up to ``at`` (when the page read it) has been seen. */
export function useSeenAll() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (at: string) => unwrap(client.PUT("/api/v1/watchlist/acknowledged", { body: { at } })),
    onSuccess: (data) => {
      queryClient.setQueryData(WATCHLIST_KEY, data);
      refreshWatchViews(queryClient);
    },
  });
}

/** Keep the big-move threshold; the list and the side panel's marks are read again. */
export function useMoveThreshold() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (value: number) =>
      unwrap(client.PUT("/api/v1/watchlist/threshold", { body: { move_threshold: value } })),
    onSuccess: (data) => {
      queryClient.setQueryData(WATCHLIST_KEY, data);
      refreshWatchViews(queryClient);
    },
  });
}

/** The US Eastern calendar day of an instant, as YYYY-MM-DD. */
export function etDay(value: string) {
  return dateFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(value));
}
