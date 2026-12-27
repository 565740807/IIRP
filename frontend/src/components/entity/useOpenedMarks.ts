import { useEffect, useRef, useState } from "react";
import { useWatchMarks } from "@/lib/watchMarks";
import { useWatchedSet, watchedCodes } from "@/lib/watchlist";
import type { Mark } from "@/lib/watchlistSignals";

// The page is noted as seen after this long even when the marks have not all come: a feature
// whose read fails never answers.
const WAIT_MS = 3000;
const NONE: readonly Mark[] = [];

/**
 * What the watchlist had to say of a stock when its page was opened, kept until another stock's
 * page opens: noting the page as seen takes the marks away, so they are read first. ``known``:
 * they have been read (or none are to come), and the page may be noted as seen. ``tickers`` are the
 * company's share classes, undefined while the company is read.
 */
export function useOpenedMarks(id: string, tickers: readonly (string | null | undefined)[] | undefined) {
  const watched = useWatchedSet();
  const codes = watchedCodes(tickers ?? [], watched);
  const { find, marks, settled } = useWatchMarks(codes.length > 0);
  const [late, setLate] = useState<string | null>(null);
  const kept = useRef<{ id: string; marks: readonly Mark[] } | null>(null);
  const waits = codes.length > 0 && !settled && late !== id;
  useEffect(() => {
    if (!waits) return;
    const timer = window.setTimeout(() => setLate(id), WAIT_MS);
    return () => window.clearTimeout(timer);
  }, [waits, id]);
  if (tickers && codes.length > 0 && !waits && kept.current?.id !== id) {
    kept.current = { id, marks: codes.flatMap((code) => {
      const item = find(code);
      return item ? marks(item).all : [];
    }) };
  }
  return { marks: kept.current?.id === id ? kept.current.marks : NONE, known: !!tickers && !waits };
}
