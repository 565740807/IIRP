import { useEffect, useMemo, useState } from "react";
import { useLink } from "@/lib/link";
import {
  TAB, eventFilters, selectedSectorBenchmark, useEventAnalysis, useEventAnalysisToday,
  useEventChoices, useVariant, type EventKind,
} from "@/lib/events";
import { sameResult } from "@/lib/askedFrom";
import { rememberAnalysis } from "@/lib/navigation";
import { useIncludeToday } from "@/lib/viewPrefs";
import { useRestart } from "@/lib/queries";
import { useMaySave } from "@/lib/access";

/**
 * What the earnings and events pages read and keep: the analysis and filters of the link, the
 * conditions beside it and the changes asked for, and whether the conditions are open.
 */
export function useEventsPage(kind: EventKind) {
  const maySave = useMaySave();
  const [params, changeLink] = useLink();
  const id = params.get("a");
  const update = (changes: Record<string, string | null>, replace = true) =>
    changeLink((previous) => {
      const next = new URLSearchParams(previous);
      for (const [name, value] of Object.entries(changes)) {
        if (value == null) next.delete(name);
        else next.set(name, value);
      }
      return next;
    }, { replace });
  const choices = useEventChoices(kind);
  const [benchmark, setBenchmarkState] = useState<string | null>(choices.benchmark);
  const [sectorBenchmark, setSectorBenchmarkState] = useState<string | null>(choices.sectorBenchmark);
  const filters = eventFilters(params);
  const { query, refresh } = useEventAnalysis(id, (next) => update({ a: next }), filters);
  const restart = useRestart(["event-analysis", id]);
  const saved = query.data && query.data.id === id ? query.data : undefined;
  const [withToday, setWithToday] = useIncludeToday();
  const today = useEventAnalysisToday(saved, withToday, filters);
  // With today included, the same analysis with today's provisional bar where a window reaches
  // it; until that is ready (or when it cannot be), the saved one with the today line saying why.
  const current = withToday && saved && today.data?.id === saved.id
    && saved.today?.status === "excluded" ? today.data : undefined;
  const analysis = useMemo(() => !saved || !current ? saved
    : current.today?.status === "included" ? current : { ...saved, today: current.today },
  [saved, current]);
  const open = (next: string) => update({ a: next, t: null }, false);
  const variant = useVariant(open);
  useEffect(() => rememberAnalysis(TAB[kind], params.toString()), [kind, params]);
  // The analysis shown decides n and the benchmark; the panel follows it.
  useEffect(() => {
    if (!analysis) return;
    if (analysis.n !== choices.n) choices.setN(analysis.n);
    setBenchmarkState(analysis.benchmark ?? null);
    setSectorBenchmarkState(selectedSectorBenchmark(analysis));
  }, [analysis?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  // A change made while the last one is asked for goes with it: both are of the analysis shown.
  const waiting = variant.isPending && analysis && sameResult(variant.variables.id, analysis.id)
    ? variant.variables : undefined;
  const vary = (change: Omit<Parameters<typeof variant.mutate>[0], "id">) =>
    analysis && variant.mutate({ ...waiting, ...change, id: analysis.id });
  const setN = (value: number | null) => {
    choices.setN(value);
    const n = value ?? choices.defaultN;
    if (analysis && (waiting || n !== analysis.n)) vary({ n });
  };
  // Editing a benchmark, or returning to the one shown, makes an earlier variant error stale.
  const [referenceEdit, setReferenceEdit] = useState(0);
  const clearVariantError = () => { if (!variant.isPending) variant.reset(); };
  /** Counts them, so the forms beside it drop their errors too. */
  const editReference = () => {
    setReferenceEdit((value) => value + 1);
    clearVariantError();
  };
  const setBenchmark = (value: string | null) => {
    setBenchmarkState(value);
    choices.setBenchmark(value);
    if (analysis && (waiting || value !== (analysis.benchmark ?? null))) vary({ benchmark: value });
    else clearVariantError();
  };
  const sectorShown = (value: string | null) => !!analysis && value === analysis.sector_benchmark
    && analysis.tickers.some((item) => item.result?.sector_comparison_included);
  const setSectorBenchmark = (value: string | null) => {
    setSectorBenchmarkState(value);
    choices.setSectorBenchmark(value);
    if (analysis && (waiting || !sectorShown(value))) vary({ sector_benchmark: value });
    else clearVariantError();
  };
  const focused = params.get("t") ?? analysis?.tickers.find((item) => item.result)?.symbol ?? "";
  const missing = query.error && "status" in query.error && (query.error as { status?: number }).status === 404;
  const ready = analysis?.tickers.some((item) => item.result);
  // A requested result folds the conditions into its summary line; opening an analysis closes it.
  // n and the benchmarks are often changed in a row, so their variants keep the drawer open and
  // report there: while the variant is made and loads, and when it fails.
  const folded = !!id && !missing;
  const [editing, setEditing] = useState(false);
  // Tickers run from the summary need their event dates first: earnings fetch them at once in the
  // drawer (only for a changed ticker), other events fill them into the prompt there.
  const [entered, setEntered] = useState<string[] | null>(null);
  const edit = (open: boolean) => {
    setEditing(open);
    if (!open) setEntered(null);
  };
  const generating = variant.isPending || (!analysis && !query.error);
  return {
    maySave, id, choices, benchmark, setBenchmark, sectorBenchmark, setSectorBenchmark,
    referenceEdit, editReference, setN, update, filters, query, refresh, restart, saved, withToday,
    setWithToday, current, analysis, open, variant, focused, missing, ready, folded, editing,
    edit, entered, setEntered, generating,
  };
}
