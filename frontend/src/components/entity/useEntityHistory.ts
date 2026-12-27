import { useEffect, useMemo } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocation, useNavigate } from "react-router-dom";
import { useLink } from "@/lib/link";
import { historyKey, KEEP_MS, readHistory } from "@/lib/entityHistory";
import { knownEntity } from "@/lib/entityHints";
import { readableCase } from "@/lib/insider";
import {
  DEFAULT_RANGE,
  parseRange,
  rangeParam,
  saveRange,
  savedRange,
  type PageKind,
  type Range,
} from "@/lib/insiderPrefs";
import { keepAcross, useAskedFor } from "@/lib/keepRead";
import { rememberEntity } from "@/lib/recent";
import { useInsiderN, useTradeWindows } from "@/lib/windows";

/** Range from the link, else the one remembered for this page type, else 6 months. */
export function useEntityRange(kind: PageKind): [Range, (range: Range | null) => void] {
  const [params, changeLink] = useLink();
  const { state } = useLocation();
  const range = parseRange(params.get("range")) ?? savedRange(kind) ?? DEFAULT_RANGE;
  const change = (next: Range | null) => {
    saveRange(kind, next);
    changeLink((previous) => {
      const updated = new URLSearchParams(previous);
      if (next === null || rangeParam(next) === rangeParam(DEFAULT_RANGE)) updated.delete("range");
      else updated.set("range", rangeParam(next));
      return updated;
    }, { replace: true, state });
  };
  return [range, change];
}

/**
 * What a company's and a person's page both read: the trades of ``range`` (all of the range's
 * pages), the entity's name as far as it is known, and the price windows around the trades.
 * Until the trades arrive the name (and code) come from the link, the watchlist panel, a search
 * or the recently opened pages; the page's own read wins once it names the entity.
 */
export function useEntityHistory(kind: PageKind, id: string, range: Range) {
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { n } = useInsiderN();
  const readKey = historyKey(kind, id, range);
  const history = useQuery({
    queryKey: readKey,
    queryFn: ({ signal }) => readHistory(kind, id, range, signal),
    gcTime: KEEP_MS,
    placeholderData: keepAcross(readKey, 3),
  });
  const data = history.data;
  const loading = !data && !history.error;
  // A predecessor issuer's page opens its successor's, which holds its filings.
  const successor = data?.entity.successor?.id;
  useEffect(() => {
    if (successor) void navigate({ pathname: `/companies/${successor}`, search: location.search },
      { replace: true, state: location.state });
  }, [successor, navigate, location.search, location.state]);
  const hint = useMemo(() => knownEntity(queryClient, kind, id), [queryClient, kind, id]);
  const linked = (location.state as { name?: string } | null)?.name ?? hint?.name;
  const rows = useMemo(() => data?.items ?? [], [data]);
  const name = readableCase(data && data.status !== "NOT_FETCHED" ? data.entity.name
    : linked ?? data?.entity.name ?? id);
  const known = !!data && data.status !== "NOT_FETCHED" && !successor && !!data.entity.name;
  useEffect(() => {
    if (known) rememberEntity({ kind, id, name, ticker: kind === "company" ? data?.entity.ticker ?? null : null });
  }, [known, kind, id, name, data?.entity.ticker]);

  const keys = useMemo(
    () => rows.map((row) => ({ ticker: row.ticker, date: row.date_anomaly ? null : row.transaction_date, issuer_id: row.issuer_id })),
    [rows],
  );
  const windows = useTradeWindows(keys, n, true, true);
  // The companies traded, most trades first.
  const companies = useMemo(() => {
    const counts = new Map<string, { ticker: string; name: string; issuer: string; count: number }>();
    for (const row of rows) {
      if (!row.ticker) continue;
      const item = counts.get(row.ticker) ?? { ticker: row.ticker, name: row.issuer_name ?? row.ticker, issuer: row.issuer_id, count: 0 };
      item.count += 1;
      counts.set(row.ticker, item);
    }
    return [...counts.values()].sort((a, b) => b.count - a.count);
  }, [rows]);
  return {
    kind, id, history, data, rows, windows, companies, n, loading, name,
    /** The range the rows on screen were read for: another one's name waits for its rows. */
    shownRange: useAskedFor(history, range),
    /** Nothing names the entity yet. */
    nameLoading: loading && !linked,
    /** The code to show: the read's once it is in, else the one known from elsewhere. */
    code: data ? data.entity.ticker : hint?.ticker,
  };
}

export type EntityHistoryRead = ReturnType<typeof useEntityHistory>;
