import type { QueryClient } from "@tanstack/react-query";
import type { Schemas } from "@/lib/api-client";
import type { PageKind } from "@/lib/insiderPrefs";
import { readRecent } from "@/lib/recent";
import { BOARD_KEY, type WatchBoard } from "@/lib/watchlist";

type Search = Schemas["SearchOutput"];

/** A company's or insider's name (and a stock's code) known before its page reads it. */
export type EntityHint = { name: string; ticker: string | null };

/** The same CIK, written with or without its leading zeros. */
export const sameCik = (a: string, b: string) => a.replace(/^0+/, "") === b.replace(/^0+/, "");

/**
 * What this browser already knows of the page's company or insider, found by its CIK: the
 * watchlist panel's row, a search result that links to it, or the recently opened pages. The
 * page shows it until its own read names the entity, which then wins.
 */
export function knownEntity(queryClient: QueryClient, kind: PageKind, id: string):
  EntityHint | null {
  if (kind === "company") {
    const row = queryClient.getQueryData<WatchBoard>(BOARD_KEY)?.items
      .find((item) => item.name && item.issuer_id && sameCik(item.issuer_id, id));
    if (row) return { name: row.name!, ticker: row.ticker };
  }
  const page = kind === "company" ? "/companies/" : "/people/";
  for (const [, data] of queryClient.getQueriesData<Search>({ queryKey: ["search"] })) {
    const item = data?.items.find((entry) => entry.href.startsWith(page)
      && sameCik(entry.href.slice(page.length), id));
    if (item) return { name: item.name, ticker: item.ticker ?? null };
  }
  const recent = readRecent().find((entry) => entry.kind === kind && sameCik(entry.id, id));
  return recent ? { name: recent.name, ticker: recent.ticker ?? null } : null;
}
