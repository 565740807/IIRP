import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { queryOptions, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocation, useSearchParams } from "react-router-dom";
import {
  ApiError, client, staleSnapshotInterval, unwrap, unwrapSnapshot, type Schemas,
} from "@/lib/api-client";
import { keepAcross, useAskedFor } from "@/lib/keepRead";
import i18n from "@/i18n";
import { KEEP_MS } from "@/lib/entityHistory";
import { DEFAULT_N, parseN, saveN, savedN } from "@/lib/insiderPrefs";
import { useStockQuotes } from "@/lib/insiderOverview";
import { useGuest } from "@/lib/access";
import { useIncludeToday } from "@/lib/viewPrefs";
import {
  followUpInterval, restartStockWaits, SLOW_PRICE_POLL_MS, trackStockWaits, useDeadline,
} from "@/lib/priceWait";

/**
 * Before/after-n changes of insider trades, computed by the server from
 * the 24-hour price cache. Tickers without prices are fetched once (one
 * request per ticker); the windows are read again while a fetch runs, for a
 * bounded time without progress, then every 30 seconds until the fetch ends.
 * The bound is kept per stock, so stocks scrolling in and out of view do not
 * restart it. While the reader includes today, a window ending on today's session uses
 * its provisional close from the saved quote; those stocks join the page's shared quote
 * request (which reads the windows again as quotes arrive).
 */
export type WindowItem = Schemas["WindowItem"];
export type TickerPrices = Schemas["TickerPrices"];
export type TradeKey = { ticker: string | null | undefined; date: string | null | undefined; issuer_id?: string | null };

export const insiderSettingsQuery = queryOptions({
  queryKey: ["insider-settings"],
  queryFn: () => unwrap(client.GET("/api/v1/insider/settings")),
  staleTime: Infinity,
});

/** n from the link, else the remembered choice, else the configured default. */
export function useInsiderN() {
  const [params, setParams] = useSearchParams();
  const { state } = useLocation();
  const settings = useQuery(insiderSettingsQuery).data?.window_sessions;
  const defaultN = settings?.default ?? DEFAULT_N;
  const max = settings?.max ?? 60;
  const n = parseN(params.get("n"), max) ?? savedN() ?? defaultN;
  const setN = (value: number | null) => {
    saveN(value === defaultN ? null : value);
    // Built from the address itself, so a change made just before is not overwritten; the
    // page's state (a detail page's way back) stays.
    setParams(() => {
      const next = new URLSearchParams(window.location.search);
      if (value === null || value === defaultN) next.delete("n");
      else next.set("n", String(value));
      return next;
    }, { replace: true, state });
  };
  return { n, setN, defaultN, min: settings?.min ?? 1, max, presets: settings?.presets ?? [3, 5, 10, 20] };
}

function keyOf(item: TradeKey) {
  return `${(item.ticker ?? "").toUpperCase()}|${(item.date ?? "").slice(0, 10)}`;
}

/** The trades with a ticker and a day, each stock and day once, in a fixed order. */
export function tradeKeys(items: readonly TradeKey[]) {
  const unique = new Map<string, TradeKey>();
  for (const item of items) if (item.ticker && item.date) unique.set(keyOf(item), item);
  return [...unique.values()].sort((a, b) => keyOf(a).localeCompare(keyOf(b)));
}

/** The windows request's items: ticker|day|issuer for each of ``tradeKeys``. */
export const windowParam = (keys: readonly TradeKey[]) =>
  keys.map((item) => `${item.ticker}|${item.date!.slice(0, 10)}|${item.issuer_id ?? ""}`).join(",");

/** The price windows of the trades in ``param`` over n sessions, with or without today. */
export const windowsQuery = (n: number, param: string, withToday: boolean) => queryOptions({
  queryKey: ["insider-windows", n, param, withToday],
  queryFn: ({ signal }) => unwrapSnapshot(client.GET("/api/v1/insider/windows",
    { params: { query: { items: param, n, ...(withToday ? {} : { today: false }) } }, signal })),
});

/** Price requests made in this tab (ticker|n|start), so scrolling back does not ask again. */
const asked = new Set<string>();
/** Requested tickers keep being read while their queued fetch gets going. */
const requested = new Set<string>();
/** When each waiting stock (ticker|n) started, or last saw any stock become ready. */
const waitClocks = new Map<string, number>();

function isWaiting(symbol: string, state: TickerPrices) {
  return state.status === "fetching" || (state.status === "not_fetched" && requested.has(symbol));
}

function waiting(tickers: Record<string, TickerPrices> | undefined, symbols: Set<string>) {
  return Object.entries(tickers ?? {}).some(
    ([symbol, state]) => symbols.has(symbol) && isWaiting(symbol, state),
  );
}

/** ``foreground``: the reader opened this page (company, person), so its prices go first. */
export function useTradeWindows(items: readonly TradeKey[], n: number, enabled = true, foreground = false) {
  const queryClient = useQueryClient();
  const keys = useMemo(() => tradeKeys(items), [items]);
  const param = windowParam(keys);
  const symbols = useMemo(() => new Set(keys.map(
    item => item.ticker!.toUpperCase().replace(".", "-"),
  )), [keys]);
  const [failures, setFailures] = useState<Record<string, Error>>({});
  // Read by the interval below, which the query may evaluate before this render's wait exists.
  const stalled = useRef(false);
  const [withToday] = useIncludeToday();
  const asks = windowsQuery(n, param, withToday);
  const query = useQuery({
    ...asks,
    // A page opened again shows its windows at once (and so its chart).
    ...(foreground ? { gcTime: KEEP_MS } : {}),
    enabled: enabled && keys.length > 0,
    placeholderData: keepAcross(asks.queryKey, 1, 2, 3),
    refetchInterval: (state) => {
      if (!enabled || !keys.length) return false;
      // Not waiting for prices: read again only while the windows are a stale block read ahead.
      if (!waiting(state.state.data?.tickers, symbols)) return staleSnapshotInterval(state.state.data);
      return followUpInterval(true, stalled.current, 3000, SLOW_PRICE_POLL_MS);
    },
  });
  const quoted = enabled && withToday ? query.data?.quote_symbols ?? [] : [];
  useStockQuotes(quoted, [["insider-windows"]]);
  // Clocks are tab-wide; only stocks in the current rows contribute to the visible wait.
  const tickers = query.data?.tickers;
  const current = Object.entries(enabled ? tickers ?? {} : {})
    .filter(([symbol]) => symbols.has(symbol));
  const error = current.filter(([, state]) => state.status === "not_fetched")
    .map(([symbol, state]) => failures[`${symbol}|${n}|${state.needed_start}`])
    .find(Boolean) ?? null;
  const stocks = current.map(([symbol, state]) => (
    { symbol, waiting: isWaiting(symbol, state), ready: state.status === "ready" }
  ));
  const isStalled = useDeadline(trackStockWaits(waitClocks, n, stocks, Date.now()));
  stalled.current = isStalled;
  // A retry asks again for the tickers still without prices.
  const [round, setRound] = useState(0);

  // Ask once for prices of tickers that have none yet; the server fetches each ticker once.
  // A guest asks for none: the shown windows are those stored.
  const guest = useGuest();
  useEffect(() => {
    if (guest || !enabled || !tickers) return;
    const due = Object.entries(tickers).filter(([symbol, state]) => (
      symbols.has(symbol) && state.status === "not_fetched"
      && !asked.has(`${symbol}|${n}|${state.needed_start}`)
    ));
    const wanted = new Set(due.map(([symbol]) => symbol));
    const body = keys.filter((item) => wanted.has(item.ticker!.toUpperCase().replace(".", "-")))
      .slice(0, 500)
      .map((item) => ({
        ticker: item.ticker!, date: item.date!.slice(0, 10), issuer_id: item.issuer_id ?? null,
      }));
    if (!body.length) return;
    // Placeholder rows and items outside the request limit must never be marked as requested.
    const sent = new Set(body.map(item => item.ticker.toUpperCase().replace(".", "-")));
    const requests = due.filter(([symbol]) => sent.has(symbol)).map(([symbol, state]) => (
      { symbol, key: `${symbol}|${n}|${state.needed_start}` }
    ));
    for (const { symbol, key } of requests) {
      asked.add(key);
      requested.add(symbol);
    }
    setFailures(previous => {
      const next = { ...previous };
      for (const { key } of requests) delete next[key];
      return next;
    });
    void unwrap(client.POST("/api/v1/insider/prices", { body: { n, items: body, foreground } }))
      .then(() => queryClient.invalidateQueries({ queryKey: ["insider-windows", n] }))
      .catch((error: Error) => {
        const failure = error instanceof ApiError && error.status > 0 && error.detail == null
          ? new ApiError(i18n.t("ui.window.request_failed", { status: error.status }),
            error.status, error.detail)
          : error;
        for (const { symbol, key } of requests) {
          asked.delete(key);
          requested.delete(symbol);
        }
        // Rendering the failure also stops polling for requests that were never accepted.
        setFailures(previous => ({ ...previous, ...Object.fromEntries(
          requests.map(({ key }) => [key, failure]),
        ) }));
      });
  }, [tickers, n, keys, symbols, queryClient, foreground, enabled, round, guest]);
  const retry = useCallback(() => {
    const pending = Object.entries(tickers ?? {}).filter(([, state]) => state.status !== "ready");
    for (const [symbol, state] of pending) asked.delete(`${symbol}|${n}|${state.needed_start}`);
    restartStockWaits(waitClocks, n, pending.map(([symbol]) => symbol), Date.now());
    setRound((value) => value + 1);
    void queryClient.invalidateQueries({ queryKey: ["insider-windows", n] });
  }, [tickers, n, queryClient]);

  const byKey = useMemo(() => {
    const map = new Map<string, WindowItem>();
    for (const item of query.data?.items ?? []) map.set(keyOf(item), item);
    return map;
  }, [query.data]);
  return {
    get: (item: TradeKey) => byKey.get(keyOf(item)),
    ticker: (symbol: string | null | undefined) => (symbol ? query.data?.tickers[symbol.toUpperCase().replace(".", "-")] : undefined),
    loading: query.isPending && enabled && keys.length > 0,
    data: query.data,
    /** The n these windows are over: the last one's stay until the chosen one's are read. */
    n: useAskedFor(query, n),
    /** Whether a window uses (or could use) today's provisional bar, for the switch beside n. */
    today: enabled ? query.data?.today : undefined,
    stalled: isStalled,
    error: error ?? (query.data ? null : query.error),
    retry,
  };
}

export type Windows = ReturnType<typeof useTradeWindows>;
