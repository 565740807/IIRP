import { useSyncExternalStore } from "react";
import { useQuery } from "@tanstack/react-query";
import { client, unwrap } from "@/lib/api-client";
import { useStockQuotes } from "@/lib/insiderOverview";
import { usePageVisible, useRefreshIntervals } from "@/lib/refresh";

export type SectorIndex = "sp500" | "ndx100";
export const sectorIndexKey = "iirp.sectors.index";
const listeners = new Set<() => void>();
let selection: SectorIndex | undefined;

function read(): SectorIndex {
  if (selection) return selection;
  try { return localStorage.getItem(sectorIndexKey) === "ndx100" ? "ndx100" : "sp500"; }
  catch { return "sp500"; }
}
function subscribe(listener: () => void) {
  listeners.add(listener);
  const changed = (event: StorageEvent) => {
    if (event.key === sectorIndexKey || event.key === null) { selection = undefined; listener(); }
  };
  window.addEventListener("storage", changed);
  return () => { listeners.delete(listener); window.removeEventListener("storage", changed); };
}
export function useSectorIndex() {
  const index = useSyncExternalStore(subscribe, read, (): SectorIndex => "sp500");
  return [index, (next: SectorIndex) => {
    selection = next;
    try { localStorage.setItem(sectorIndexKey, next); } catch { /* Keep this visit's choice. */ }
    listeners.forEach(listener => listener());
  }] as const;
}

/** Subscribe only while the Nasdaq view is shown; share the existing quote batches and timer. */
export function useNdxSectors(enabled: boolean) {
  const visible = usePageVisible();
  const intervals = useRefreshIntervals();
  const query = useQuery({
    queryKey: ["ndx-sectors"],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/sectors/ndx100", { signal })),
    enabled,
    refetchInterval: enabled && visible ? intervals.home_poll_seconds * 1000 : false,
  });
  const quotes = useStockQuotes(enabled ? query.data?.quote_symbols ?? [] : [], [["ndx-sectors"]]);
  return { query, error: query.error ?? quotes.error };
}
