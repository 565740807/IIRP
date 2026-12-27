import { useCallback, useSyncExternalStore } from "react";
import { notifyManager, useQueryClient, type QueryCache } from "@tanstack/react-query";
import { useLocation } from "react-router-dom";

/** The page's first reads are over once none has been under way for this long: longer than React
 * keeps the placeholder of a page or block whose code has just come (300 ms), as its reads start
 * only then. */
export const QUIET_MS = 400;
/** The auxiliary reads start by then, whatever is still being read. */
export const LATEST_MS = 2_500;

type Clock = { set: (run: () => void, ms: number) => unknown; clear: (timer: unknown) => void };
const clock: Clock = {
  set: (run, ms) => setTimeout(run, ms),
  clear: (timer) => clearTimeout(timer as number),
};

/** Whether anything is being read for the first time (a read again behind shown data is not). */
const reading = (cache: QueryCache) => cache.getAll().some((query) =>
  query.state.status === "pending" && query.state.fetchStatus === "fetching");

/**
 * Calls ``done`` once when the first reads of the page being opened are over: something was
 * read, and nothing has been read for the first time for QUIET_MS; at LATEST_MS in any case.
 */
export function whenQuiet(cache: QueryCache, done: () => void, { set, clear }: Clock = clock) {
  let quiet: unknown;
  let seen = false;
  const finish = () => {
    unsubscribe();
    clear(quiet);
    clear(latest);
    done();
  };
  const check = () => {
    clear(quiet);
    quiet = undefined;
    if (reading(cache)) seen = true;
    else if (seen) quiet = set(finish, QUIET_MS);
  };
  const latest = set(finish, LATEST_MS);
  const unsubscribe = cache.subscribe((event) => {
    if (event.type === "updated" || event.type === "removed") check();
  });
  check();
}

// Per application (its one query cache): whether a first screen has been read, and who waits.
const screens = new WeakMap<QueryCache, { ready: boolean; waiting: Set<() => void> }>();

function firstScreen(cache: QueryCache) {
  const known = screens.get(cache);
  if (known) return known;
  const state = { ready: false, waiting: new Set<() => void>() };
  screens.set(cache, state);
  whenQuiet(cache, () => {
    state.ready = true;
    for (const notify of state.waiting) notify();
    state.waiting.clear();
  });
  return state;
}

/**
 * Whether the first page opened in this tab has read its data (``whenQuiet``); true from then on.
 * The shell's own counts (tasks, notifications) wait for it, so they do not take the page's turns
 * in the browser's few connections and the one server process.
 */
export function useOpened() {
  const cache = useQueryClient().getQueryCache();
  const subscribe = useCallback((listener: () => void) => {
    const { waiting } = firstScreen(cache);
    waiting.add(listener);
    return () => { waiting.delete(listener); };
  }, [cache]);
  const read = useCallback(() => firstScreen(cache).ready, [cache]);
  return useSyncExternalStore(subscribe, read, read);
}

/** Auxiliary reads wait for the mounted page's primary data, including the visible board, on the
 * home page and the Insider overview each time they open; on any other page only for the first
 * page opened (``useOpened``), as a later one opens with these already read.
 * An error ends the wait too, so an unavailable page cannot hide the health indicator.
 * Observing the existing cache adds neither a request nor a second query key.
 */
export function useFirstScreenReady() {
  const { pathname } = useLocation();
  const cache = useQueryClient().getQueryCache();
  const opened = useOpened();
  const path = pathname.replace(/\/+$/, "") || "/";
  const primary = path === "/" || path === "/insiders/latest" ? "feed-stream"
    : path === "/insiders" ? "insider-overview" : null;
  const subscribe = useCallback((listener: () => void) => {
    const notify = notifyManager.batchCalls(listener);
    return cache.subscribe((event) => {
      const key = event.query.queryKey[0];
      if (key === primary || key === "watchlist-board") notify();
    });
  }, [cache, primary]);
  const read = useCallback(() => {
    if (!primary) return true;
    const page = cache.findAll({ queryKey: [primary], type: "active" });
    if (!page.length) return false;
    const board = cache.findAll({ queryKey: ["watchlist-board"], type: "active" });
    return [...page, ...board].every((query) => query.state.status !== "pending");
  }, [cache, primary]);
  const primaryRead = useSyncExternalStore(subscribe, read, read);
  return primary ? primaryRead : opened;
}
