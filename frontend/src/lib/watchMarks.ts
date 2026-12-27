import { useCallback, useContext, useMemo } from "react";
import { useFirstScreenReady } from "@/lib/firstScreen";
import { tickerKey } from "@/lib/tickerMarks";
import { useWatchBoard, type BoardItem } from "@/lib/watchlist";
import { rowMarks, signalsByCode, WatchlistSignalSources } from "@/lib/watchlistSignals";

/**
 * The watched stocks with everything to notice about them: the board (names, prices, its own
 * marks) and the installed features' marks, put together as one stock's marks. The side panel,
 * a page's list of changes and a stock's own page all read it here, so they never disagree; the
 * queries are shared, so another reader adds no request.
 *
 * ``enabled`` reads the board; the features' marks follow once the page's first screen is read
 * (``features``: pass false to leave them out, true to read them at once). ``settled`` turns true
 * when the board has answered or failed and every feature has answered: before it a stock without
 * marks may still get some. A feature whose read fails never answers, so a reader that waits for
 * ``settled`` also sets a limit to the wait.
 */
export function useWatchMarks(enabled = true, features?: boolean) {
  const board = useWatchBoard(enabled);
  const ready = useFirstScreenReady();
  const items = board.data?.items;
  const tickers = useMemo(() => items?.map((item) => item.ticker) ?? [], [items]);
  const asked = enabled && (features ?? ready) && tickers.length > 0;
  // The sources are fixed for the application's life, so each render calls the same hooks.
  const sources = useContext(WatchlistSignalSources);
  const read = sources.map((useSource) => useSource(asked, { tickers }));
  const signals = signalsByCode(read.flatMap((signals) => signals ?? []));
  const marks = (item: Pick<BoardItem, "ticker" | "marks">) =>
    rowMarks(item.marks, signals.get(item.ticker));
  const find = useCallback((ticker: string | null | undefined) => {
    const key = tickerKey(ticker);
    return key ? items?.find((item) => item.ticker === key) : undefined;
  }, [items]);
  const settled = !!board.error || (!!items
    && (!items.length || (asked && read.every((signals) => signals !== undefined))));
  return { board, marks, find, settled };
}
