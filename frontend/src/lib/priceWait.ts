import { useCallback, useEffect, useState } from "react";

/** Quick re-reads last until prices have made no progress for two minutes. */
export const PRICE_WAIT_MS = 120_000;
export const SLOW_PRICE_POLL_MS = 30_000;

export function waitLeft(since: number, now: number, limit = PRICE_WAIT_MS) {
  return Math.max(0, since + limit - now);
}

export function followUpInterval<T extends number | false>(
  waiting: boolean, stalled: boolean, fast: number, otherwise: T,
): number | T {
  return waiting && !stalled ? fast : otherwise;
}

type PriceWait = { scope: string; progress: number; since: number };

/** New inputs or more ready stocks restart the clock; repeated responses do not. */
export function advancePriceWait(
  previous: PriceWait | null, waiting: boolean, scope: string, progress: number, now: number,
): PriceWait | null {
  if (!waiting) return null;
  if (!previous || previous.scope !== scope || progress > previous.progress)
    return { scope, progress, since: now };
  return previous;
}

export type StockWait = { symbol: string; waiting: boolean; ready: boolean };

/**
 * Each stock keeps its own clock under ``symbol|n``, so a changing set of
 * visible stocks never restarts a wait already running. A tracked stock seen
 * ready is progress: every stock still waiting for that n starts again. Returns
 * when the given stocks' wait runs out (the latest of their clocks), or null
 * when none of them waits.
 */
export function trackStockWaits(
  clocks: Map<string, number>, n: number, stocks: readonly StockWait[], now: number,
): number | null {
  let progressed = false;
  for (const stock of stocks) {
    const key = `${stock.symbol}|${n}`;
    if (stock.waiting) {
      if (!clocks.has(key)) clocks.set(key, now);
    } else if (clocks.delete(key) && stock.ready) progressed = true;
  }
  if (progressed)
    for (const key of clocks.keys()) if (key.endsWith(`|${n}`)) clocks.set(key, now);
  let deadline: number | null = null;
  for (const stock of stocks) {
    const since = stock.waiting ? clocks.get(`${stock.symbol}|${n}`) : undefined;
    if (since !== undefined) deadline = Math.max(deadline ?? 0, since + PRICE_WAIT_MS);
  }
  return deadline;
}

/** A retry gives the given stocks a fresh wait. */
export function restartStockWaits(
  clocks: Map<string, number>, n: number, symbols: readonly string[], now: number,
) {
  for (const symbol of symbols) clocks.set(`${symbol}|${n}`, now);
}

/** Re-renders once ``deadline`` passes; true from then on. */
export function useDeadline(deadline: number | null) {
  const [, render] = useState(0);
  useEffect(() => {
    if (deadline === null) return;
    const timer = window.setTimeout(
      () => render((value) => value + 1), Math.max(0, deadline - Date.now()),
    );
    return () => window.clearTimeout(timer);
  }, [deadline]);
  return deadline !== null && Date.now() >= deadline;
}

export function usePriceWait(waiting: boolean, scope: string, progress = 0) {
  const [state, setState] = useState<PriceWait | null>(null);
  const [, render] = useState(0);
  const current = advancePriceWait(state, waiting, scope, progress, Date.now());
  // Adjust during render so new query inputs never inherit the old stalled state.
  if (current !== state) setState(current);
  useEffect(() => {
    if (!current) return;
    const timer = window.setTimeout(
      () => render((value) => value + 1), waitLeft(current.since, Date.now()),
    );
    return () => window.clearTimeout(timer);
  }, [current]);
  const retry = useCallback(() => {
    setState({ scope, progress, since: Date.now() });
  }, [scope, progress]);
  return { stalled: current !== null && waitLeft(current.since, Date.now()) === 0, retry };
}
