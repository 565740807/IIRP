import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { client, unwrap } from "@/lib/api-client";
import type { EventItem } from "@/lib/events";
import { readDraft, writeDraft } from "@/lib/drafts";
import { tm } from "@/i18n";
import { applyDraft, draftChanges, draftKey, type DraftEdit } from "@/lib/earningsDraft";
import { requireTickers, useTickerReview } from "@/lib/tickerReview";

const NO_EVENTS: EventItem[] = [];
const ACTIVE = ["QUEUED", "RUNNING", "RETRY_WAIT", "PAUSE_REQUESTED", "CANCEL_REQUESTED"];
const savedKey = (symbol: string, years: number, since?: string) => `earnings-dates:${symbol.trim().toUpperCase()}:${since ?? years}`;
// The batch to reopen is remembered per browser; restricted storage just starts a new request.
const stored = (name: string) => { try { return localStorage.getItem(name); } catch { return null; } };
const store = (name: string, value: string) => { try { localStorage.setItem(name, value); } catch { /* Storage is optional. */ } };
/** A source failure in the reader's language, without a leading exception class name. */
const plainReason = (message: string) => tm(message).replace(/^\w+(?:Error|Exception):\s*/, "");

/** A found date as the reader left it; ``originalKey`` stays with it while its sources change. */
export type EarningsDateRow = EventItem & { originalKey: string };

/** What the reader changed and removed, kept with the batch it was done to. */
type Corrections = { edits: DraftEdit[]; removed: string[] };
const NONE: Corrections = { edits: [], removed: [] };
const draftOf = (batch: string) => `earnings-dates.${batch}`;
function readCorrections(batch: string | null): Corrections {
  try {
    const kept = batch && JSON.parse(readDraft(draftOf(batch)) || "null");
    return kept ? { edits: kept.edits ?? [], removed: kept.removed ?? [] } : NONE;
  } catch {
    return NONE;
  }
}

export type EarningsDatesOptions = {
  busy?: boolean; error?: Error | null;
  /** fetchAtOnce: request the dates of initialSymbol on mount, as its fetch button does. */
  initialSymbol?: string; fetchAtOnce?: boolean; verifySymbol?: string; verifySince?: string;
  onChecked?: () => void;
};

/** The request for a ticker's earnings dates, its progress, and the reader's edits of the list. */
export function useEarningsDates({
  busy = false, error = null, initialSymbol, fetchAtOnce = false, verifySymbol, verifySince,
  onChecked,
}: EarningsDatesOptions) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  // The result shown names the ticker; otherwise the last one fetched.
  const [symbol, setSymbol] = useState(() =>
    initialSymbol ?? stored("earnings-dates-symbol") ?? "AAPL");
  const [years, setYears] = useState(() => Number(stored("earnings-dates-years") ?? 8));
  const [batch, setBatch] = useState<string | null>(null);
  const [batchSymbol, setBatchSymbol] = useState(symbol);
  const [open, setOpen] = useState(false);
  const aliases = useRef(new Map<string, string>());
  const latest = useRef(NONE);
  // A list opened only to check other dates against it is not saved, and neither are changes to it.
  const kept = !verifySymbol;
  const [corrections, setCorrections] = useState(NONE);
  const correct = useCallback((change: (now: Corrections) => Corrections) => {
    if (!batch) return;
    const next = change(latest.current);
    latest.current = next;
    setCorrections(next);
    if (kept) writeDraft(draftOf(batch), JSON.stringify(next));
  }, [batch, kept]);
  const start = (next: string | null) => {
    latest.current = kept ? readCorrections(next) : NONE;
    setCorrections(latest.current);
    setRestored(false); aliases.current.clear();
  };
  // Rows the server left out as uncertain duplicates come back only on request.
  const [restored, setRestored] = useState(false);
  const key = savedKey(verifySymbol ?? symbol, years, verifySince);
  useEffect(() => {
    setBatch(stored(key)); setBatchSymbol(verifySymbol ?? symbol);
    start(stored(key));
  }, [key, symbol, verifySymbol]);
  const review = useTickerReview(verifySymbol ?? symbol);
  const request = useMutation({
    mutationFn: async () => {
      if (!await review.check()) throw new Error(t("ui.analysis.tickers.changed"));
      const checked = await requireTickers(queryClient, verifySymbol ?? symbol);
      if (checked.items.length !== 1) throw new Error(t("ui.analysis.tickers.single"));
      const code = checked.items[0].symbol;
      const receipt = await unwrap(client.POST("/api/v1/events/earnings-dates", { body: verifySymbol ? { symbol: code, years: 1, since: verifySince } : { symbol: code, years } }));
      return { ...receipt, symbol: code };
    },
    onSuccess: (data) => {
      if (batch !== data.batch_id) start(data.batch_id);
      store(key, data.batch_id);
      if (!verifySymbol) { store("earnings-dates-symbol", symbol); store("earnings-dates-years", String(years)); }
      setBatch(data.batch_id); setBatchSymbol(data.symbol); setOpen(true);
    },
  });
  const query = useQuery({
    queryKey: ["earnings-dates", batch], enabled: !!batch, refetchOnWindowFocus: false, staleTime: Infinity,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/events/earnings-dates/{batch_id}", { params: { path: { batch_id: batch! } }, signal })),
    refetchInterval: (state) => state.state.error ? false : ACTIVE.includes(state.state.data?.status ?? "QUEUED") ? 1500 : false,
  });
  useEffect(() => { if (open && batch) void query.refetch(); }, [open, batch, query.refetch]);
  const active = !!batch && ACTIVE.includes(query.data?.status ?? "QUEUED");
  // A batch the server cannot read (gone, or the read failed) shows its error, not progress.
  const running = active && !query.error;
  const listed = query.data?.events ?? NO_EVENTS;
  const dropped = restored ? 0 : listed.filter((row) => row.dropped_duplicate).length;
  const events = useMemo((): EarningsDateRow[] => {
    const known = aliases.current;
    return listed.filter((row) => restored || !row.dropped_duplicate).map((row) => {
      const originalKey = draftKey(row, known);
      return { ...applyDraft(row, draftChanges(originalKey, corrections.edits, known)), originalKey };
    }).filter((row) => !corrections.removed.some((id) => (known.get(id) ?? id) === row.originalKey));
  }, [listed, restored, corrections]);
  const control = useMutation({
    mutationFn: (action: "cancel" | "retry_failed" | "continue_remaining" | "resume") => unwrap(client.POST("/api/v1/batches/{batch_id}/actions", { params: { path: { batch_id: batch! } }, body: { action } })),
    onSuccess: (data) => {
      store(key, data.batch_id);
      // The rest is fetched as another batch: the corrections go on with it.
      if (kept && batch && batch !== data.batch_id) {
        writeDraft(draftOf(data.batch_id), readDraft(draftOf(batch)));
        writeDraft(draftOf(batch), "");
      }
      setBatch(data.batch_id);
      void query.refetch();
    },
  });
  const progress = query.data?.progress;
  const unresolved = events.filter((row) => row.date_pending || row.timing_pending || !row.date || row.session === "unknown").length;
  const missingFiscal = events.filter((row) => !row.fiscal_year || !row.fiscal_quarter).length;
  const canAnalyze = !!events.length && !unresolved && !!progress && !progress.discovering;
  // A lookup that ended without any date: the reason, the way out and a retry in one place.
  const failed = !running && !query.data?.events.length
    && ["FAILED", "PARTIAL"].includes(query.data?.status ?? "");
  const sourceErrors = [...new Set((query.data?.errors ?? []).map(plainReason))];
  useEffect(() => {
    if (query.data && !active) {
      void queryClient.invalidateQueries({ queryKey: ["event-analysis"] });
      void queryClient.invalidateQueries({ queryKey: ["event-set"] });
      onChecked?.();
    }
  }, [query.data, active, queryClient, onChecked]);
  const wasBusy = useRef(false);
  useEffect(() => {
    if (wasBusy.current && !busy && !error) {
      setOpen(false);
      // Saved as a list of events: the next look at these dates starts from the sources again.
      if (kept && batch) writeDraft(draftOf(batch), "");
    }
    wasBusy.current = busy;
  }, [busy, error]);
  const fetched = useRef(false);
  useEffect(() => {
    if (!fetchAtOnce || fetched.current) return;
    fetched.current = true;
    request.mutate();
  }, [fetchAtOnce]); // eslint-disable-line react-hooks/exhaustive-deps
  const manualAllowed = useCallback((row: EventItem) => !running || row.header_status === "review", [running]);
  const edit = useCallback((key: string, change: Partial<EventItem>) =>
    correct((now) => ({ ...now, edits: [...now.edits, { key, change }] })), [correct]);
  const remove = useCallback((key: string) =>
    correct((now) => ({ ...now, removed: [...now.removed, key] })), [correct]);
  return {
    symbol, setSymbol, years, setYears, batch, batchSymbol, open, setOpen, remove,
    setRestored, review, request, query, running, dropped, events, control, progress, unresolved,
    missingFiscal, canAnalyze, failed, sourceErrors, manualAllowed, edit,
  };
}
