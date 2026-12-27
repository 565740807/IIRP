import { useEffect, useRef, useState, type RefObject } from "react";
import { useMutation, useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { keepAcross } from "@/lib/keepRead";
import { usePageVisible, useRefreshIntervals } from "@/lib/refresh";

export type RefreshState = Schemas["RefreshState"];
export type { TodayCandle } from "@/lib/todayCandle";
export type LongRefreshState = Schemas["LongRefreshState"];

const RUNNING = new Set(["queued", "running"]);

export const refreshRunning = (status: string | undefined) => RUNNING.has(status ?? "");

/** Seconds left until ``until`` (an ISO time), ticking once a second; 0 when passed or absent. */
export function useSecondsLeft(until: string | null | undefined) {
  const [, tick] = useState(0);
  const end = until ? new Date(until).getTime() : 0;
  useEffect(() => {
    if (!end || end <= Date.now()) return;
    const timer = window.setInterval(() => tick((count) => count + 1), 1000);
    return () => window.clearInterval(timer);
  }, [end]);
  // The clock is read on each render: a time already past when it arrives never counts down.
  return Math.max(0, Math.ceil((end - Date.now()) / 1000));
}

/**
 * "Update now" for one stock or home-strip instrument. The server queues durable
 * jobs in the shared Yahoo lane (one request per stock per cooldown); the state
 * is polled while they run, and once they end the given queries are read again
 * so the chart and the prices beside it show what was fetched.
 */
export function usePriceRefresh(symbol: string | null | undefined, { start = null, reads = [] }: { start?: string | null; reads?: QueryKey[] } = {}) {
  const queryClient = useQueryClient();
  const visible = usePageVisible();
  const key = ["price-refresh", symbol];
  const state = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/prices/refresh", { params: { query: { symbol: symbol! } }, signal })),
    enabled: !!symbol,
    refetchInterval: (query) => (visible && refreshRunning(query.state.data?.status) ? 1_500 : false),
  });
  const request = useMutation({
    mutationFn: () => unwrap(client.POST("/api/v1/prices/refresh", { body: { symbol: symbol!, start_date: start } })),
    // The key as it was when asked: the page may be about another by the time this answers.
    onMutate: () => key,
    onSuccess: (data, _asked, key) => queryClient.setQueryData(key, data),
  });
  const status = state.data?.status;
  const previous = useRef(status);
  const readsRef = useRef(reads);
  readsRef.current = reads;
  useEffect(() => {
    if (refreshRunning(previous.current) && status && !refreshRunning(status)) {
      for (const queryKey of readsRef.current) void queryClient.invalidateQueries({ queryKey });
      void queryClient.invalidateQueries({ queryKey: ["price-today", symbol] });
    }
    previous.current = status;
  }, [status, symbol, queryClient]);
  return { state: state.data, request };
}

/** Whether an element is in the viewport (and the page is visible). */
export function useOnScreen(element: RefObject<HTMLElement | null>) {
  const visible = usePageVisible();
  const [seen, setSeen] = useState(false);
  const [target, setTarget] = useState<HTMLElement | null>(null);
  // Detail pages mount their chart after loading. A stable ref object alone does
  // not notify the effect when its element appears or is replaced.
  useEffect(() => {
    if (element.current !== target) setTarget(element.current);
  });
  useEffect(() => {
    setSeen(false);
    if (!target || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver((entries) => setSeen(entries.some((entry) => entry.isIntersecting)));
    observer.observe(target);
    return () => observer.disconnect();
  }, [target]);
  return seen && visible;
}

/**
 * The provisional candle of the current session for a stock chart on screen.
 * Each ask returns the saved snapshot at once; the server fetches a new one
 * only when due (at most every few minutes), so hidden charts cost nothing.
 * Display only: the candle is never saved or used in any calculation.
 */
export function useTodayCandle(symbol: string | null | undefined, after: string | null | undefined, element: RefObject<HTMLElement | null>) {
  const onScreen = useOnScreen(element);
  const intervals = useRefreshIntervals();
  const key = ["price-today", symbol, after ?? null];
  const query = useQuery({
    queryKey: key,
    queryFn: () => unwrap(client.POST("/api/v1/prices/today", { body: { symbol: symbol!, after: after ?? null } })),
    enabled: !!symbol && onScreen,
    refetchInterval: onScreen ? intervals.ensure_seconds * 1000 : false,
    placeholderData: keepAcross(key, 2),
  });
  return query.data?.today ?? null;
}
