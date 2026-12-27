import {
  createContext, useContext, useEffect, useState, useSyncExternalStore,
} from "react";
import type { Band, ChartRead, DayLine } from "@/components/ui/trend-chart";
import { monthsBefore, sameRange, todayEt, type Range } from "@/lib/insiderPrefs";

/** The chart's spans, in months. */
export const SPANS = { "1m": 1, "3m": 3, "6m": 6, "1y": 12, "5y": 60 } as const;
export type Span = keyof typeof SPANS;
export const DEFAULT_SPAN: Span = "6m";

/** What a topic adds to the page's chart while it is open. */
export type ChartDrawing = {
  /** Upright lines with their words, such as the earnings days. */
  lines?: readonly DayLine[];
  /** Shaded stretches; ``focus`` marks one, such as a month. */
  bands?: readonly Band[];
  /** Only these insider trades of the ones in the span (their ids). */
  trades?: ReadonlySet<string>;
};

/** The stretch of the trades a topic lists, when it is not one of the spans: from ``start``. */
export type TradesSpan = { start: string; range: Range };

type State = {
  /** ``trades``: the stretch of the listed trades (``trades`` below). */
  span: Span | "trades";
  trades: TradesSpan | null;
  /** The session read off the chart by a pointer or a finger. */
  read: ChartRead | null;
  drawings: ReadonlyMap<string, ChartDrawing>;
};

/**
 * The state of the one chart of a stock's or an instrument's page: its span, the session being
 * read, and what the open topics draw on it. Outside React so that reading along the chart draws
 * the price in the header again and nothing else.
 */
export function createChartState() {
  let state: State = { span: DEFAULT_SPAN, trades: null, read: null, drawings: new Map() };
  // The span to return to once no trades are listed.
  let before: Span = DEFAULT_SPAN;
  const listeners = new Set<() => void>();
  const set = (next: Partial<State>) => {
    state = { ...state, ...next };
    listeners.forEach((listener) => listener());
  };
  return {
    get: () => state,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => void listeners.delete(listener);
    },
    setSpan: (span: Span | "trades") => set({ span }),
    /** Offers the trades' own stretch and shows it; the same range again leaves the reader's span. */
    setTrades: (trades: TradesSpan | null) => {
      if (!trades) return set({ trades, span: state.span === "trades" ? before : state.span });
      const shown = state.trades && sameRange(state.trades.range, trades.range);
      if (state.span !== "trades") before = state.span;
      set({ trades, span: shown ? state.span : "trades" });
    },
    setRead: (read: ChartRead | null) => set({ read }),
    draw: (key: string, drawing: ChartDrawing | null) => {
      const drawings = new Map(state.drawings);
      if (drawing) drawings.set(key, drawing);
      else if (!drawings.delete(key)) return;
      set({ drawings });
    },
    /** Widens the span until ``day`` is in it, as far as ``spans`` go; never narrows it. */
    reach: (day: string, spans: readonly Span[] = Object.keys(SPANS) as Span[]) => {
      const today = todayEt();
      const now = state.span;
      if (now === "trades" && state.trades!.start <= day) return;
      const wide = spans.filter((span) => now === "trades" || SPANS[span] >= SPANS[now]);
      const span = wide.find((item) => monthsBefore(today, SPANS[item]) <= day) ?? wide.at(-1);
      if (span && span !== state.span) set({ span });
    },
  };
}

export type ChartState = ReturnType<typeof createChartState>;

const Chart = createContext<ChartState | null>(null);
export const EntityChartProvider = Chart.Provider;

export function useEntityChart(): ChartState {
  // A block drawn away from such a page (a test, another page) keeps a chart nobody sees.
  const [alone] = useState(createChartState);
  return useContext(Chart) ?? alone;
}

/** One part of the chart's state; the component draws again only when that part changes. */
export function useChartPart<K extends keyof State>(part: K): State[K] {
  const chart = useEntityChart();
  const read = () => chart.get()[part];
  return useSyncExternalStore(chart.subscribe, read, read);
}

/**
 * Draws on the page's chart while the calling topic is open: ``key`` names what is drawn,
 * ``drawing`` is the same object until it changes (useMemo), or null for nothing.
 */
export function useChartDrawing(key: string, drawing: ChartDrawing | null) {
  const chart = useEntityChart();
  useEffect(() => {
    if (!drawing) return;
    chart.draw(key, drawing);
    return () => chart.draw(key, null);
  }, [chart, key, drawing]);
}
