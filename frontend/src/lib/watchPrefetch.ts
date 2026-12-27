import { useEffect, useRef, useState, type FocusEvent, type PointerEvent } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { prefetchOverview } from "@/lib/companyReads";
import { usePageVisible } from "@/lib/refresh";

// The pointer resting this long on a watched stock's row reads its company ahead.
export const HOVER_MS = 150;
// The home page settles this long before its idle reads start.
export const IDLE_START_MS = 2_000;
// After a busy database the idle reads wait this long, twice as long each time in a row.
export const BUSY_BACKOFF_MS = 60_000;
const MAX_BACKOFF_MS = 16 * BUSY_BACKOFF_MS;

const running = new Map<string, Promise<void>>();

/**
 * Reads a company's overview ahead (``prefetchOverview``), once at a time per company: a
 * second ask while the first runs waits for it.
 */
export function prefetchCompany(queryClient: QueryClient, id: string, retry?: false) {
  let run = running.get(id);
  if (!run) {
    run = prefetchOverview(queryClient, id, retry).finally(() => running.delete(id));
    running.set(id, run);
  }
  return run;
}

/**
 * Delegated handlers on the rows' stable container: replacing plain rows with draggable
 * rows must not cancel a pointer's rest. Leaving a row cancels only its pending timer;
 * a request already started stays in the cache. Focus reads the company immediately.
 */
export function useHoverPrefetch() {
  const queryClient = useQueryClient();
  const timer = useRef<number | undefined>(undefined);
  const hovered = useRef<string | null>(null);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const company = (target: EventTarget | null) => target instanceof Element
    ? target.closest("[data-prefetch-company]")?.getAttribute("data-prefetch-company") ?? null
    : null;
  const read = (id: string) => void prefetchCompany(queryClient, id).catch(() => undefined);
  const leave = () => {
    window.clearTimeout(timer.current);
    hovered.current = null;
  };
  return {
    onPointerOver: (event: PointerEvent) => {
      const id = company(event.target);
      if (id === hovered.current) return;
      leave();
      hovered.current = id;
      if (id) timer.current = window.setTimeout(() => read(id), HOVER_MS);
    },
    onPointerOut: (event: PointerEvent) => {
      if (company(event.relatedTarget) !== hovered.current) leave();
    },
    onPointerLeave: leave,
    onFocus: (event: FocusEvent) => {
      const id = company(event.target);
      if (id) read(id);
    },
  };
}

/** The browser's next idle moment (or a short pause where it cannot tell). */
export function nextIdle() {
  return new Promise<void>((resolve) => {
    const browser = window as Partial<Window>;
    if (browser.requestIdleCallback) {
      browser.requestIdleCallback(() => resolve(), { timeout: 2_000 });
    }
    else window.setTimeout(resolve, 200);
  });
}

export type PassEnd = "done" | "stopped" | "busy";

/**
 * Reads ``ids`` in order, one at a time, each at the next idle moment, until ``stopped``.
 * A 503 (a busy or slow database) ends the pass; any other failure skips that company.
 */
export async function prefetchInTurn(ids: readonly string[], read: (id: string) => Promise<void>,
  idle: () => Promise<void>, stopped: () => boolean): Promise<PassEnd> {
  for (const id of ids) {
    await idle();
    if (stopped()) return "stopped";
    try {
      await read(id);
    } catch (error) {
      if ((error as { status?: number } | null)?.status === 503) return "busy";
    }
  }
  return stopped() ? "stopped" : "done";
}

/**
 * While ``enabled`` (the home page shows) and the tab is visible, reads every watched
 * company's overview ahead, in the panel's order and one company at a time, from a short
 * while after the page settles; reads younger than five minutes are not asked again, so a
 * pass over companies read lately sends nothing. Hiding the tab or leaving the page stops it
 * after the company under way. A busy database stops the pass without retries; the next one
 * starts after ``BUSY_BACKOFF_MS``, doubling while it stays busy.
 */
export function useIdlePrefetch(ids: readonly string[], enabled: boolean) {
  const queryClient = useQueryClient();
  const visible = usePageVisible();
  const list = [...new Set(ids)].join(",");
  const busy = useRef(0);
  const [round, setRound] = useState(0);
  useEffect(() => {
    if (!enabled || !visible || !list) return;
    let stopped = false;
    let retry: number | undefined;
    const start = window.setTimeout(() => {
      void prefetchInTurn(list.split(","), (id) => prefetchCompany(queryClient, id, false),
        nextIdle, () => stopped).then((end) => {
        if (end === "done") busy.current = 0;
        if (end !== "busy" || stopped) return;
        const wait = Math.min(BUSY_BACKOFF_MS * 2 ** busy.current, MAX_BACKOFF_MS);
        busy.current += 1;
        retry = window.setTimeout(() => setRound((value) => value + 1), wait);
      });
    }, IDLE_START_MS);
    return () => {
      stopped = true;
      window.clearTimeout(start);
      window.clearTimeout(retry);
    };
  }, [enabled, visible, list, queryClient, round]);
}
