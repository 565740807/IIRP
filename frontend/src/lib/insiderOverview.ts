import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { useLocation, useSearchParams } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { type Schemas } from "@/lib/api-client";
import { subscribeQuotes } from "@/lib/quoteRequests";
import { useGuest } from "@/lib/access";
import { usePageVisible, useRefreshIntervals } from "@/lib/refresh";
import { linkedValue, withLinked } from "@/lib/urlChoice";

export type PriceComparison = Schemas["PriceComparison"];
export type CompanyOverview = Schemas["CompanyOverview"];
export type OverviewTrade = Schemas["OverviewTrade"];
export const INDICES = ["all", "sp500", "nasdaq100"] as const;
export type IndexFilter = (typeof INDICES)[number];

function remembered(key: string) {
  try { return localStorage.getItem(key); } catch { return null; }
}

/** The overview's sector filter: every sector, one sector id, or companies without a saved sector. */
export const SECTOR_FORM = /^[a-z_]{1,64}$/;

/** A sector filter value as the server offers it (``sectors`` once known), else "all". */
export function sectorChoice(value: string, sectors: readonly string[] | null) {
  if (value === "all" || value === "unclassified") return value;
  if (!SECTOR_FORM.test(value)) return "all";
  return !sectors || sectors.includes(value) ? value : "all";
}

/**
 * URL choices override optional browser preferences, with validated defaults.
 * The link carries a choice only while it differs from the default: a remembered
 * one is written in once, and choosing the default removes it. A default the link
 * states stays while the browser remembers another choice, so the link wins.
 */
export function useOverviewChoice(name: string, choices: readonly string[] | RegExp | null, fallback: string, scope = "overview") {
  const pathname = useRef(useLocation().pathname).current;
  const [params, setParams] = useSearchParams();
  const storage = `iirp.insider.${scope}.${name}`;
  const valid = (candidate: string) => choices instanceof RegExp ? choices.test(candidate)
    : choices ? choices.includes(candidate) : /^\d+(\.\d{1,2})?$/.test(candidate);
  const stored = () => {
    const candidate = remembered(storage);
    return candidate !== null && valid(candidate) ? candidate : null;
  };
  const candidate = params.get(name) ?? remembered(storage) ?? fallback;
  const value = valid(candidate) ? candidate : fallback;
  // A delayed automatic choice belongs to its committed page only.
  const current = () => window.location.pathname === pathname;
  const write = (next: string) => {
    if (!current()) return;
    // Router callbacks do not queue like React state; preserve rapid choices
    // using the URL already written by the preceding control.
    const search = new URLSearchParams(window.location.search);
    const result = withLinked(search, name, linkedValue(next, fallback, stored()));
    if (result.toString() === search.toString()) return;
    setParams(result, { replace: true });
  };
  const choose = (next: string) => {
    if (!current()) return;
    try { localStorage.setItem(storage, next); } catch { /* The URL still stores the choice. */ }
    write(next);
  };
  const linked = params.get(name);
  const wanted = linkedValue(value, fallback, stored());
  useEffect(() => {
    if (linked !== wanted) write(value);
    // Only a change of the effective value or of the link can need a rewrite.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [linked, wanted]);
  return [value, choose] as const;
}

/** Only rows actually intersecting the viewport can ask for current quotes. */
export function useVisibleStocks(container: RefObject<HTMLElement | null>, revision: unknown) {
  const [rows, setRows] = useState<{ symbols: string[]; ids: string[] }>({ symbols: [], ids: [] });
  useEffect(() => {
    const root = container.current;
    if (!root) return;
    const seen = new Set<HTMLElement>();
    const publish = () => {
      const symbols = [...new Set([...seen].map((row) => row.dataset.quoteSymbol?.trim().toUpperCase().replace(/\./g, "-")).filter((symbol): symbol is string => !!symbol && /^[A-Z0-9][A-Z0-9^=-]{0,31}$/.test(symbol)))].sort();
      const ids = [...new Set([...seen].flatMap((row) => (row.dataset.priceIds ?? "").split(",")).filter(Boolean))].sort();
      setRows((previous) => previous.symbols.join() === symbols.join() && previous.ids.join() === ids.join() ? previous : { symbols, ids });
    };
    const observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) seen.add(entry.target as HTMLElement);
        else seen.delete(entry.target as HTMLElement);
      }
      publish();
    });
    const elements = root.querySelectorAll<HTMLElement>("[data-quote-symbol]");
    for (const element of elements) observer.observe(element);
    if (!elements.length) publish();
    return () => observer.disconnect();
  }, [container, revision]);
  return rows;
}

const INSIDER_QUOTE_READS = [["insider-feed-prices"], ["insider-overview"]] as const;

/**
 * Current quotes for these codes, through the page's one shared request (subscribeQuotes):
 * asked for now and at every refresh point while the page is visible; the server's due
 * checks coalesce all tabs. An accepted request that asks for one of these codes anew (every
 * code at a refresh point) re-reads the given queries. Returns the last error and a retry
 * that asks again at once. A guest asks for none: the shown quotes are those stored.
 */
export function useStockQuotes(symbols: readonly string[], reads: readonly (readonly string[])[] = INSIDER_QUOTE_READS) {
  const visible = usePageVisible();
  const intervals = useRefreshIntervals();
  const queryClient = useQueryClient();
  const signature = symbols.join(",");
  const [error, setError] = useState<Error | null>(null);
  const [round, setRound] = useState(0);
  const retried = useRef(0);
  const guest = useGuest();
  useEffect(() => {
    if (guest || !visible || !signature) return;
    const retry = retried.current !== round;
    retried.current = round;
    return subscribeQuotes({
      symbols: signature.split(","),
      done: () => {
        setError(null);
        for (const queryKey of reads) void queryClient.invalidateQueries({ queryKey });
      },
      failed: setError,
    }, intervals.ensure_seconds, retry);
  }, [signature, visible, intervals.ensure_seconds, queryClient, round, guest]);
  const retry = useCallback(() => setRound((value) => value + 1), []);
  return { error, retry };
}
