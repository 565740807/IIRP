import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useLink } from "@/lib/link";
import { client, unwrap, ApiError } from "@/lib/api-client";
import { appendPage, applyDelta, type FeedGroup, type FeedOrder, type FeedStream } from "@/lib/feedStream";
import { readFeedWithRetry } from "@/feedRecovery";
import { INDICES, useOverviewChoice, type IndexFilter as Index } from "@/lib/insiderOverview";
import { usePageVisible, useRefreshIntervals } from "@/lib/refresh";
import { withChoice, choiceFrom } from "@/lib/urlChoice";
import { WATCH_DEPENDENT } from "@/lib/watchlist";
import { useWatchFilter } from "@/components/watchlist/WatchFilter";

export const FILTERS = ["focus", "buy", "sell", "derivative", "other", "all"] as const;
export const ORDERS = ["accepted", "transaction"] as const;
export type Filter = (typeof FILTERS)[number];

/** Older links state the defaults. Only remove defaults and invalid choices still in the address. */
export function cleanFeedSearch(current: URLSearchParams) {
  const removeFilter = current.has("filter") && choiceFrom(current, "filter", FILTERS, "focus") === "focus";
  const removeOrder = current.has("order") && choiceFrom(current, "order", ORDERS, "accepted") === "accepted";
  if (!removeFilter && !removeOrder) return null;
  const next = new URLSearchParams(current);
  if (removeFilter) next.delete("filter");
  if (removeOrder) next.delete("order");
  return next;
}

/**
 * The feed's choices (transaction type, order, index, watchlist only), kept in the page's link
 * while they differ from the defaults. ``path``: the page they are on, whose link alone they
 * change; ``scope``: the name the index and the watchlist choice are remembered under.
 */
export function useFeedChoices({ path, scope }: { path: string; scope: string }) {
  const [params, changeLink] = useLink();
  const filter = choiceFrom<Filter>(params, "filter", FILTERS, "focus");
  const order: FeedOrder = params.get("order") === "transaction" ? "transaction" : "accepted";
  const [indexChoice, setIndex] = useOverviewChoice("index", INDICES, "all", scope);
  const index = indexChoice as Index;
  // "Watchlist only" is kept in the link (?watchlist=true) and applies while the watchlist has codes.
  const [watchChoice, setWatch] = useOverviewChoice("watchlist", ["true", "false"], "false", scope);
  const { active: watch } = useWatchFilter(watchChoice === "true");
  // The link carries a choice only while it differs from the default.
  const choose = (name: "filter" | "order", value: string, fallback: string) =>
    changeLink((current) => withChoice(current, name, value, fallback), { replace: true });
  useEffect(() => {
    if (window.location.pathname === path) changeLink(cleanFeedSearch, { replace: true });
  }, [params, path, changeLink]);
  return { filter, order, index, setIndex, watchChoice, setWatch, watch, choose };
}

export type FeedChoices = Pick<ReturnType<typeof useFeedChoices>, "filter" | "order" | "index" | "watch">;

/** The list's cache key; a watchlist-only list is read again whenever the watchlist changes. */
function streamKey(filter: Filter, order: FeedOrder, index: Index, watch: boolean) {
  return ["feed-stream", filter, order, index, watch ? WATCH_DEPENDENT : "all"] as const;
}

/** Reads every delta page between the list's watermark and a new one. */
async function readDelta(latest: string, current: () => boolean) {
  const groups: FeedGroup[] = [];
  let removed: string[] = [];
  let target = "";
  let cursor = "";
  do {
    const page = await readFeedWithRetry(
      () =>
        unwrap(client.GET("/api/v1/feed/updates", {
          params: { query: { session_id: latest, include_groups: true, ...(target ? { target_session_id: target } : {}), ...(cursor ? { cursor } : {}) } },
        })),
      current,
    );
    if (!page) return null;
    target = page.target_session_id;
    cursor = page.next_cursor ?? "";
    groups.push(...page.groups);
    if (page.removed_ids.length) removed = page.removed_ids;
  } while (cursor);
  return { groups, removed, target };
}

/**
 * The feed of Insider filings under these choices: the list of one reading session, how many
 * newer groups wait (``pending``) and older pages on demand (``loadMore``). While ``live`` (the
 * reader is at the top) newer groups join by themselves; otherwise they wait for ``apply``.
 */
export function useInsiderFeed({ filter, order, index, watch }: FeedChoices, live: boolean) {
  const queryClient = useQueryClient();
  const visible = usePageVisible();
  const intervals = useRefreshIntervals();
  const watchQuery = watch ? { watchlist: true } : {};
  const key = streamKey(filter, order, index, watch);

  // The list lives in the query cache, so returning to the page shows it at once.
  const stream = useQuery({
    queryKey: key,
    queryFn: async (): Promise<FeedStream> => {
      const page = await unwrap(client.GET("/api/v1/feed", { params: { query: { type: filter, order, index, ...watchQuery } } }));
      return {
        session: page.session_id, latest: page.session_id, order, groups: page.groups,
        nextCursor: page.next_cursor, asOf: page.as_of, fresh: {}, dropped: [],
      };
    },
    staleTime: Infinity,
    gcTime: 30 * 60_000,
    refetchOnWindowFocus: false,
  });
  const data = stream.data;
  const update = useCallback(
    (change: (current: FeedStream) => FeedStream) => queryClient.setQueryData<FeedStream>(key, (current) => (current ? change(current) : current)),
    [queryClient, filter, order, index, watch],
  );

  // How many groups changed since the list's watermark (local read only).
  const updates = useQuery({
    queryKey: ["feed-updates", data?.latest],
    queryFn: () => unwrap(client.GET("/api/v1/feed/updates", { params: { query: { session_id: data!.latest } } })),
    enabled: !!data?.latest,
    refetchInterval: visible ? intervals.feed_poll_seconds * 1000 : false,
    refetchOnWindowFocus: false,
  });
  // A reading session expires after 12 hours: start a new one.
  useEffect(() => {
    if (updates.error instanceof ApiError && [400, 409].includes(updates.error.status))
      void queryClient.resetQueries({ queryKey: key });
  }, [updates.error]);
  const pending = updates.data?.new_count ?? 0;

  const applying = useRef(false);
  const [merging, setMerging] = useState(false);
  const scope = useRef(0);
  useEffect(() => {
    scope.current += 1;
    setMoreError(null);
  }, [filter, order, index, watch]);
  const apply = useCallback(async () => {
    const current = queryClient.getQueryData<FeedStream>(key);
    if (!current || applying.current) return;
    applying.current = true;
    setMerging(true);
    const started = scope.current;
    try {
      const delta = await readDelta(current.latest, () => scope.current === started);
      if (!delta || scope.current !== started) return;
      update((latest) => applyDelta(latest, delta.groups, delta.removed, delta.target).stream);
      queryClient.setQueryData(["feed-updates", delta.target], { ...updates.data, new_count: 0 });
    } catch {
      // The pill stays; the next poll tries again.
    } finally {
      applying.current = false;
      setMerging(false);
    }
  }, [queryClient, update, filter, order, index, watch]);

  // While ``live`` (and nothing selected), new filings drop in without asking.
  useEffect(() => {
    if (!pending || !visible || !live || applying.current) return;
    if (window.getSelection()?.toString()) return;
    void apply();
  }, [pending, visible, live, apply, updates.dataUpdatedAt]);

  // Older pages of the same session when the end of the list comes near.
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState<Error | null>(null);
  const loadMore = useCallback(async () => {
    const current = queryClient.getQueryData<FeedStream>(key);
    if (!current?.nextCursor || loadingMore) return;
    setLoadingMore(true);
    setMoreError(null);
    const started = scope.current;
    try {
      const page = await unwrap(client.GET("/api/v1/feed", {
        params: { query: { session_id: current.session, cursor: current.nextCursor, type: filter, order, index, ...watchQuery } },
      }));
      // A list read again meanwhile has pages of its own.
      update((latest) => latest.session === current.session
        ? appendPage(latest, page.groups, page.next_cursor) : latest);
    } catch (error) {
      if (scope.current === started) setMoreError(error as Error);
    } finally {
      setLoadingMore(false);
    }
  }, [queryClient, update, loadingMore, filter, order, index, watch]);

  return { stream, data, pending, merging, apply, loadMore, loadingMore, moreError };
}
