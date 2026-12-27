import { useEffect, useRef, useState } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import i18n, { tm } from "@/i18n";

export type Review = Schemas["TickerReview"];

export const fetchTickerReview = (queryClient: QueryClient, text: string, limit: 20 | 1000 = 20) =>
  queryClient.fetchQuery({
    queryKey: ["ticker-review", text, limit], staleTime: 60_000, retry: false,
    queryFn: () => unwrap(client.POST("/api/v1/tickers/check", { body: { text, limit } })),
  });

/** Statuses that may run: known locally, known without prices, or fetched on first use. */
export const RUNNABLE = ["ready", "needs_prices", "unknown"];

/** Why a review blocks the run: the summary, a separator hint, then each blocking code. */
function blockedMessage(data: Review) {
  const parts = [i18n.t("ui.analysis.tickers.blocked")];
  const joined = data.suggestions.some(item => item.blocking);
  if (joined) parts.push(i18n.t("ui.analysis.tickers.separate"));
  const blocking = data.items.filter(item => !RUNNABLE.includes(item.status));
  return [...parts, ...blocking.map(item => tm(item.message))].join(" ");
}

export async function requireTickers(queryClient: QueryClient, text: string,
  limit: 20 | 1000 = 20) {
  await i18n.loadNamespaces(["analysis", "translation"]);
  const data = await fetchTickerReview(queryClient, text, limit);
  if (!data.valid) throw new Error(blockedMessage(data));
  return data;
}

/** Local checks run on blur or an action, never on each keystroke. */
export function useTickerReview(text: string, limit: 20 | 1000 = 20) {
  const queryClient = useQueryClient();
  const latest = useRef<string | null>(text);
  latest.current = text;
  useEffect(() => { latest.current = text; return () => { latest.current = null; }; }, []);
  const [snapshot, setSnapshot] = useState<{ text: string; data?: Review; error?: Error }>();
  const [checking, setChecking] = useState<string | null>(null);
  const check = async (value = text) => {
    setChecking(value);
    try {
      const data = await fetchTickerReview(queryClient, value, limit);
      if (latest.current !== value) return null;
      setSnapshot({ text: value, data });
      return data;
    } catch (error) {
      if (latest.current === value) setSnapshot({ text: value, error: error as Error });
      return null;
    } finally {
      setChecking(previous => previous === value ? null : previous);
    }
  };
  const shown = snapshot?.text === text ? snapshot : undefined;
  return { data: shown?.data, error: shown?.error, pending: checking === text, check };
}

/** Preset indices and automatic sector references do not need a security check. */
export function customReference(value: string | null, sector = false) {
  const presets = sector ? ["auto", "industry_group"] : ["^GSPC", "^NDX"];
  return value !== null && !presets.includes(value);
}

export async function requireReferences(queryClient: QueryClient, benchmark: string | null,
  sector: string | null) {
  const check = async (value: string | null, isSector = false) => {
    if (!customReference(value, isSector)) return value;
    const checked = await requireTickers(queryClient, value!);
    if (checked.items.length !== 1) throw new Error(i18n.t("ui.analysis.tickers.single_reference"));
    return checked.items[0].symbol;
  };
  return { benchmark: await check(benchmark), sector_benchmark: await check(sector, true) };
}
