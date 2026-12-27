import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { client, unwrap } from "@/lib/api-client";
import { keepAcross } from "@/lib/keepRead";
import { BUSY_RETRY_MS, retryQuietly } from "@/lib/busy";
import { useStockQuotes } from "@/lib/insiderOverview";
import { useGuest } from "@/lib/access";
import { usePageVisible, useRefreshIntervals } from "@/lib/refresh";
import type { ChartRange, Interval, Level } from "./sectorState";

/**
 * Asks once for the ETFs' daily prices while some are missing or older than
 * the last close, then again every ensure interval until none are; the
 * server answers repeated asks with the same fetch. A guest asks for none.
 */
type PriceScope = { level: Level; sector?: string | null };

function useSectorPrices(pending: readonly string[], foreground: boolean, scope: PriceScope = { level: "sector" }) {
  const visible = usePageVisible();
  const intervals = useRefreshIntervals();
  const queryClient = useQueryClient();
  const active = useRef(false);
  const busy = useRef(0);
  const [error, setError] = useState<Error | null>(null);
  const guest = useGuest();
  const due = !guest && pending.length > 0;
  useEffect(() => {
    if (!visible || !due) return;
    let again: number | undefined;
    const request = () => {
      if (active.current) return;
      active.current = true;
      void unwrap(client.POST("/api/v1/sectors/prices", { body: { foreground, level: scope.level, sector: scope.sector ?? null } }))
        .then(() => {
          busy.current = 0;
          setError(null);
          void queryClient.invalidateQueries({ queryKey: ["sector-candles"] });
        })
        .catch((reason: Error) => {
          if (retryQuietly(reason, busy)) again = window.setTimeout(request, BUSY_RETRY_MS);
          else setError(reason);
        })
        .finally(() => { active.current = false; });
    };
    request();
    const timer = window.setInterval(request, intervals.ensure_seconds * 1000);
    return () => { window.clearTimeout(again); window.clearInterval(timer); };
  }, [visible, due, foreground, scope.level, scope.sector, intervals.ensure_seconds, queryClient]);
  return error;
}

/**
 * Sector changes from saved quotes and the daily cache (local reads only),
 * re-read every home poll interval while visible. Opening it asks for the
 * quotes (one merged request) and, when missing, the ETFs' daily prices.
 */
type SectorOptions = { foreground?: boolean; enabled?: boolean };
export function useSectors({ foreground = false, enabled = true }: SectorOptions = {}) {
  const visible = usePageVisible();
  const intervals = useRefreshIntervals();
  const query = useQuery({
    queryKey: ["sectors"],
    enabled,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/sectors", { signal })),
    refetchInterval: enabled && visible ? intervals.home_poll_seconds * 1000 : false,
  });
  const data = enabled ? query.data : undefined;
  const quotes = useStockQuotes(data?.quote_symbols ?? [], [["sectors"]]);
  const pricesError = useSectorPrices(data?.prices_pending ?? [], foreground);
  return { query, error: query.error ?? quotes.error ?? pricesError };
}

/** Industry groups of one sector, or all of them, as saved: no quotes or prices are asked for. */
export function useSavedSectorGroups(sector: string | null, enabled = true) {
  const visible = usePageVisible();
  const intervals = useRefreshIntervals();
  return useQuery({
    queryKey: ["sector-groups", sector],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/sectors/groups", { params: { query: sector ? { sector } : {} }, signal })),
    enabled,
    refetchInterval: enabled && visible ? intervals.home_poll_seconds * 1000 : false,
  });
}

/**
 * The same with their quotes and, when missing, their daily prices asked for: opening the level
 * does that, and nothing else ever asks for the group ETFs.
 */
export function useSectorGroups(sector: string | null, enabled: boolean) {
  const query = useSavedSectorGroups(sector, enabled);
  const data = enabled ? query.data : undefined;
  const quotes = useStockQuotes(data?.quote_symbols ?? [], [["sector-groups"]]);
  const pricesError = useSectorPrices(data?.prices_pending ?? [], true, { level: "group", sector });
  return { query, data, error: query.error ?? quotes.error ?? pricesError };
}

/** One shared range of candles for the sectors or the groups shown, aggregated by the backend. */
export function useSectorCandles(range: ChartRange, interval: Interval, enabled: boolean, level: Level = "sector", sector: string | null = null) {
  const scope = level === "group" ? { level, ...(sector ? { sector } : {}) } : {};
  const queryKey = ["sector-candles", range, interval, level, sector];
  return useQuery({
    queryKey,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/sectors/candles", { params: { query: { range, interval, ...scope } }, signal })),
    enabled,
    // Keep the old range on screen while a new one loads, but never another level's charts.
    placeholderData: keepAcross(queryKey, 1, 2),
  });
}
