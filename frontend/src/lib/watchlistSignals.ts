import { createContext, type ReactNode } from "react";
import { tickerKey } from "@/lib/tickerMarks";
import type { BoardItem } from "@/lib/watchlist";

/**
 * Status marks beside watched stocks in the side panel. The board gives the public ones
 * (a big move today, earnings within a week, new Insider trades); an optional feature
 * adds its own through Feature.watchlistSignals, and kinds of its own through
 * FeatureModule.markKinds. Every mark is decided by the server.
 */
type OwnKind = "move" | "earnings" | "news" | "person" | "insider" | "current";
/** One of the kinds above or one an optional feature registers (FeatureModule.markKinds). */
export type MarkKind = OwnKind | (string & {});

/** An optional feature's own kind of mark: its place among all kinds (RANK) and its icon. */
export type MarkKindEntry = { kind: string; rank: number; icon: ReactNode };

export type WatchlistSignal = {
  /** The watched code. */
  ticker: string;
  kind: MarkKind;
  /** When it became news (an ISO instant). */
  at: string;
  /**
   * Its hover text: a message (code and parameters, as the server sends them) or text;
   * a line break starts a new line.
   */
  text: string;
  /** The block of the company page's overview it points to (#chart, #insider, …). */
  anchor: string;
  /** A page of the feature's own that the mark opens instead of the company page. */
  href?: string;
  /** An optional feature's compact factual badge, in place of the kind's default icon. */
  icon?: ReactNode;
  /** What an optional feature's mark is about, in a word, for a list that names its reasons. */
  label?: string;
};

/**
 * A React hook an optional feature supplies: its marks of the watched codes since each
 * code's start (the public watchlist's rule), or undefined while they load; nothing is
 * read while ``enabled`` is false (the panel is hidden). Its query key carries
 * WATCH_DEPENDENT, so it is read again after the watchlist changes or a stock is seen.
 * The installed features are fixed when the application loads, so every render calls
 * the same hooks in the same order.
 */
export type WatchlistSourceContext = { tickers: readonly string[] };
export type WatchlistSignalSource = (enabled: boolean, context: WatchlistSourceContext) =>
  readonly WatchlistSignal[] | undefined;

/** A mark of one row; the board's marks carry no code. */
export type Mark = Omit<WatchlistSignal, "ticker">;

/** The installed features' sources; provided once by the application. */
export const WatchlistSignalSources = createContext<readonly WatchlistSignalSource[]>([]);

/**
 * The order marks of one stock take, lowest first: big move and earnings, Insider in the middle, a
 * present state last. An optional feature's own kinds take a rank between these.
 */
const RANK: Readonly<Record<OwnKind, number>> = {
  move: 10, earnings: 20, news: 30, person: 40, insider: 50, current: 100,
};

const registered = new Map<string, MarkKindEntry>();

/** Add the features' kinds; done once, while the application loads, before anything is drawn. */
export function registerMarkKinds(entries: readonly MarkKindEntry[]) {
  for (const entry of entries) {
    if (entry.kind in RANK || registered.has(entry.kind)) {
      throw new Error(`extensions.registration_conflict:markKind:${entry.kind}`);
    }
    registered.set(entry.kind, entry);
  }
}

/** A registered kind's icon; the application's own kinds have theirs in RailMarks. */
export const markIcon = (kind: MarkKind) => registered.get(kind)?.icon;

const rankOf = (kind: MarkKind) => RANK[kind as OwnKind] ?? registered.get(kind)?.rank ?? 99;

// These hold whether or not the reader has seen them: today's move, a date ahead, a present state.
const STANDING: readonly MarkKind[] = ["move", "earnings", "current"];

/** Whether a mark tells of something since the stock was last seen: the server lists the other
 * kinds only until then. (A mark's time does not say: an earnings date lies ahead.) */
export const isNews = (mark: Pick<Mark, "kind">) => !STANDING.includes(mark.kind);

/** What a list of changes says of a stock: every mark but its present state. */
export const changesOf = (all: readonly Mark[]) => all.filter((mark) => mark.kind !== "current");

/** The mark a whole row leads to: the first piece of news, else the first of them. */
export const leadingMark = (marks: readonly Mark[]) => marks.find(isNews) ?? marks[0];

/** Stocks with something to notice: those with news first, the latest before; the rest in the
 * reader's own order. */
export function changedFirst<T extends { marks: readonly Mark[] }>(rows: readonly T[]): T[] {
  const latest = (row: T) => Math.max(-Infinity, ...row.marks.filter(isNews).map((mark) => Date.parse(mark.at)));
  return rows.filter((row) => row.marks.length).map((row) => ({ row, at: latest(row) }))
    .sort((a, b) => (a.at === b.at ? 0 : b.at - a.at)).map(({ row }) => row);
}

/** Icons one row shows; the rest are in its hover. */
export const SHOWN_MARKS = 3;

/** The features' marks by code (tickerKey: BRK.B is BRK-B). */
export function signalsByCode(signals: readonly WatchlistSignal[]) {
  const codes = new Map<string, WatchlistSignal[]>();
  for (const signal of signals) {
    const code = tickerKey(signal.ticker) ?? signal.ticker;
    codes.set(code, [...codes.get(code) ?? [], signal]);
  }
  return codes;
}

/**
 * One row's marks, the board's and the features', in the kinds' order (newer first
 * within a kind): ``shown`` gets icons, ``all`` is the hover.
 */
export function rowMarks(board: readonly Mark[], extra: readonly Mark[] = []) {
  const all = [...board, ...extra].sort((a, b) =>
    rankOf(a.kind) - rankOf(b.kind) || Date.parse(b.at) - Date.parse(a.at));
  // Current facts keep a visible place even when there are several new changes.
  const current = all.filter((mark) => mark.kind === "current");
  const changes = all.filter((mark) => mark.kind !== "current");
  const shown = [...current, ...changes.slice(0, Math.max(0, SHOWN_MARKS - current.length))];
  return { shown, all };
}

/**
 * A stock's home: its company page, else (a fund such as QQQ) its market page, with its
 * chart, quote and watch star, as search links it.
 */
export function stockHref(item: Pick<BoardItem, "ticker" | "issuer_id">) {
  return item.issuer_id ? `/companies/${item.issuer_id}` : `/market/${encodeURIComponent(item.ticker)}`;
}

/** Where a mark leads: the company page at its block; a stock without one opens its home. */
export function markHref(item: Pick<BoardItem, "ticker" | "issuer_id">, anchor: string) {
  return item.issuer_id ? `${stockHref(item)}#${encodeURIComponent(anchor)}` : stockHref(item);
}
