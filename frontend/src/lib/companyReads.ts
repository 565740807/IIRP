import { queryOptions, type QueryClient } from "@tanstack/react-query";
import {
  client, staleSnapshotInterval, unwrapSnapshot, type Snapshot,
} from "@/lib/api-client";
import { historyKey, KEEP_MS, readHistory } from "@/lib/entityHistory";
import { DEFAULT_N, DEFAULT_RANGE, monthsBefore, savedN, todayEt } from "@/lib/insiderPrefs";
import { holdToday, type Held } from "@/lib/today";
import { readIncludeToday } from "@/lib/viewPrefs";
import { insiderSettingsQuery, tradeKeys, windowParam, windowsQuery } from "@/lib/windows";
import type { Schemas } from "@/lib/api-client";

type Seasonality = Snapshot<Schemas["SeasonalityOutput"]>;

// The span of the overview's Insider figures and filings, as on the Insider tab's default range.
export const SUMMARY_MONTHS = 6;
// The overview chart's span when it opens.
export const CHART_MONTHS = 6;

/**
 * A company's six months of filings: the overview's chart marks and the page header's name.
 * Each of the overview's reads is read again while it is a stale block read ahead.
 */
export const overviewHistoryQuery = (id: string) => queryOptions({
  queryKey: historyKey("company", id, DEFAULT_RANGE),
  queryFn: ({ signal }) => readHistory("company", id, DEFAULT_RANGE, signal),
  gcTime: KEEP_MS,
  refetchInterval: (query) => staleSnapshotInterval(query.state.data),
});

// Under the page's history key, so a finished fetch of filings reads it again.
export const summaryQuery = (id: string) => queryOptions({
  queryKey: ["entity", "company", id, "insider-summary", SUMMARY_MONTHS],
  queryFn: ({ signal }) => unwrapSnapshot(client.GET("/api/v1/companies/{entity_id}/insider-summary",
    { params: { path: { entity_id: id }, query: { months: SUMMARY_MONTHS } }, signal })),
  gcTime: KEEP_MS,
  refetchInterval: (query) => staleSnapshotInterval(query.state.data),
});

/**
 * The monthly study of a stock with or without today's session; while the chart's next quote
 * is on its way, the last read with today stays (``holdToday``).
 */
export function seasonalityQuery(queryClient: QueryClient, ticker: string | null | undefined,
  withToday: boolean) {
  const queryKey = ["seasonality", ticker, withToday];
  return queryOptions({
    queryKey,
    queryFn: async ({ signal }) => holdToday(queryClient.getQueryData<Held<Seasonality>>(queryKey),
      await unwrapSnapshot(client.GET("/api/v1/securities/{symbol}/seasonality",
        // Today is included unless the reader turned it off (no query: the mocks and links
        // stay simple).
        { params: { path: { symbol: ticker! }, query: withToday ? undefined : { today: false } },
          signal }))),
    gcTime: KEEP_MS,
  });
}

/** Daily candles from ``start``; ``version`` is the stock's price version from its windows. */
export const barsQuery = (ticker: string, start: string, version: string | null | undefined) =>
  queryOptions({
    queryKey: ["insider-bars", ticker, start, version],
    queryFn: ({ signal }) => unwrapSnapshot(client.GET("/api/v1/insider/bars",
      { params: { query: { ticker, start_date: start } }, signal })),
    gcTime: KEEP_MS,
    refetchInterval: (query) => staleSnapshotInterval(query.state.data),
  });

// Kept this long, a prefetched company is not read again before its page opens.
export const PREFETCH_FRESH_MS = 5 * 60_000;

/**
 * Reads a company's overview as its page opened from a link will (same keys and requests),
 * one request at a time: its six months of filings and the Insider summary, then, once the
 * filings name the stock, its price windows, the chart's candles and the monthly study. Each
 * read younger than ``PREFETCH_FRESH_MS`` or under way is not asked again. It only fills the
 * cache: nothing is marked seen, which takes the page itself. A failed read stops it and is
 * thrown (``retry`` false: at once).
 */
export async function prefetchOverview(queryClient: QueryClient, id: string, retry?: false) {
  const once = { staleTime: PREFETCH_FRESH_MS, ...(retry === false ? { retry } : {}) };
  const history = await queryClient.fetchQuery({ ...overviewHistoryQuery(id), ...once });
  await queryClient.fetchQuery({ ...summaryQuery(id), ...once });
  const ticker = history.entity.ticker;
  if (history.status === "NOT_FETCHED" || !ticker) return;
  const withToday = readIncludeToday();
  const settings = await queryClient.ensureQueryData(insiderSettingsQuery);
  // A link without n opens with the remembered choice, else the configured default.
  const n = savedN() ?? settings.window_sessions?.default ?? DEFAULT_N;
  const param = windowParam(tradeKeys(history.items.map((row) => ({
    ticker: row.ticker, date: row.date_anomaly ? null : row.transaction_date,
    issuer_id: row.issuer_id }))));
  const windows = param ? await queryClient.fetchQuery(
    { ...windowsQuery(n, param, withToday), gcTime: KEEP_MS, ...once }) : undefined;
  const version = windows?.tickers[ticker.toUpperCase().replace(".", "-")]?.fetched_at;
  await queryClient.fetchQuery({
    ...barsQuery(ticker, monthsBefore(todayEt(), CHART_MONTHS), version), ...once });
  await queryClient.fetchQuery({ ...seasonalityQuery(queryClient, ticker, withToday), ...once });
}
