import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { useLink } from "@/lib/link";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { History } from "lucide-react";
import {
  hasSavedConditions,
  monthDay,
  parseTickers,
  useAnalysis,
  useAnalysisToday,
  useCreateAnalysis,
  useDefaultAnalysis,
  saveConditions,
  savedConditions,
  type Analysis,
  type SeasonalKind,
} from "@/lib/analysis";
import { validMonthDay } from "@/lib/sectorState";
import { Button } from "@/components/ui/button";
import {
  AnalysisLayout, ConditionSummary, ReadOnlyConditions, referenceSummary, type SummaryItem,
} from "@/components/analysis/AnalysisLayout";
import { useMaySave } from "@/lib/access";
import { Conditions, DEFAULT_CONDITIONS, type ConditionValues } from "@/components/analysis/Conditions";
import { Progress } from "@/components/analysis/Progress";
import { Empty, ExportMenu, ResultSource, TickerChips } from "@/components/analysis/SeasonalParts";
import { SeasonalAnswer } from "@/components/analysis/SeasonalAnswer";
import { SeasonalBar } from "@/components/analysis/SeasonalBar";
import { SeasonalBlocks } from "@/components/analysis/SeasonalBlocks";
import { useSeasonalStudy } from "@/components/analysis/seasonalStudy";
import { TodayLine } from "@/components/analysis/TodayLine";
import { NoResults, ResultLoading } from "@/components/analysis/ResultStates";
import { Cell } from "@/components/layout/cells";
import { Notice } from "@/components/ui/notice";
import { ConclusionSkeleton } from "@/components/ui/conclusion";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { Method } from "@/components/analysis/Summary";

import { RESULT_EXTENSIONS } from "@/features";
import { useIncludeToday } from "@/lib/viewPrefs";
import { ResultExtensions } from "@/lib/resultExtensions";
import { useRestart } from "@/lib/queries";

// A link may name tickers to start from (?tickers=AAPL,MSFT), the past years
// (&years=10) and, for an interval, its month-days (&start=09-20&end=10-15).
function linkedConditions(kind: SeasonalKind, params: URLSearchParams): ConditionValues {
  const saved = savedConditions(kind);
  const named = params.get("tickers");
  if (!named) return saved;
  const years = Number(params.get("years"));
  const start = params.get("start") ?? "";
  const end = params.get("end") ?? "";
  const interval = kind === "interval" && validMonthDay(start) && validMonthDay(end) && start !== end;
  return {
    ...saved, tickers: parseTickers(named),
    ...(Number.isInteger(years) && years >= 1 && years <= 30 ? { years } : {}),
    ...(interval ? { start, end } : {}),
  };
}

/** The conditions a research was run with, for the form. */
function conditionsOf(analysis: Analysis): ConditionValues {
  const params = analysis.params as Record<string, unknown>;
  return {
    tickers: (params.tickers as string[]) ?? [],
    years: Number(params.historical_years ?? DEFAULT_CONDITIONS.years),
    benchmark: (params.benchmark as string | null | undefined) ?? null,
    sector_benchmark: Object.hasOwn(params, "sector_benchmark") ? params.sector_benchmark as string | null : "auto",
    start: (params.start_mmdd as string) ?? DEFAULT_CONDITIONS.start,
    end: (params.end_mmdd as string) ?? DEFAULT_CONDITIONS.end,
  };
}

/** The summary line of a research beside its tickers: what was asked, as the result was run. */
function summaryOf(kind: SeasonalKind, values: ConditionValues, t: TFunction): SummaryItem[] {
  return [
    ...(kind === "interval" ? [{ key: "interval", field: "interval",
      text: `${monthDay(values.start)} → ${monthDay(values.end)}` }] : []),
    { key: "years", field: "years", text: t("ui.analysis.summary.years", { count: values.years }) },
    ...referenceSummary(values.benchmark, values.sector_benchmark),
  ];
}

/**
 * Monthly (a month's first session open → last session close) and interval
 * research (start date open → end date close, across the year end if needed).
 * A link naming neither a research (`?id=`) nor tickers opens the default
 * research, SPY and QQQ, with a button that runs the conditions last used here.
 */
export function SeasonalPage({ kind }: { kind: SeasonalKind }) {
  const { t } = useTranslation();
  const maySave = useMaySave();
  const [params, changeLink] = useLink();
  const linked = params.get("id");
  const opensDefault = !linked && !params.has("tickers");
  const fallback = useDefaultAnalysis(kind, opensDefault);
  const id = linked ?? (opensDefault ? fallback.data?.id ?? null : null);
  // Until the default research is known the page waits for it rather than offering an empty form.
  const seeking = opensDefault && fallback.isPending;
  // A stock page's tab that could not start this analysis opens the page with its error.
  const startError = (useLocation().state as { startError?: unknown } | null)?.startError;
  const month = Math.min(12, Math.max(1, Math.trunc(Number(params.get("m"))) || new Date().getMonth() + 1));
  const update = (changes: Record<string, string | null>, replace = true) =>
    changeLink((previous) => {
      const next = new URLSearchParams(previous);
      for (const [name, value] of Object.entries(changes)) {
        if (value == null) next.delete(name);
        else next.set(name, value);
      }
      return next;
    }, { replace });
  // The default research is made again by the scheduler, not fetched again from here.
  const { query, refresh } = useAnalysis(id, (next) => update({ id: next }),
    { fetchAgain: !!linked });
  const restart = useRestart(["analysis", id]);
  // A run's result replaces the link that named its first conditions, so a copied link or an
  // expired result does not bring back tickers other than the last run's.
  const create = useCreateAnalysis((next) => update(
    { id: next, t: null, tickers: null, years: null, start: null, end: null }, false));
  const saved = query.data && query.data.id === id ? query.data : undefined;
  const [withToday, setWithToday] = useIncludeToday();
  const today = useAnalysisToday(saved, withToday);
  // With today included, the same research with today's provisional bar; until that is
  // ready (or when it cannot be), the saved research with the today line saying why.
  const current = withToday && saved && today.data?.id === saved.id
    && saved.today?.status === "excluded" ? today.data : undefined;
  // One object per read, so result tools keyed on it do not start over on every render.
  const analysis = useMemo(() => !saved || !current ? saved
    : current.today?.status === "included" ? current : { ...saved, today: current.today }, [saved, current]);
  const [draft, setDraft] = useState(() => linkedConditions(kind, params));
  // The page stays mounted when such a link opens over it (the header search): fill it in too.
  const link = ["tickers", "years", "start", "end"].map((name) => params.get(name)).join("|");
  useEffect(() => {
    if (params.has("tickers")) setDraft(linkedConditions(kind, params));
  }, [link]); // eslint-disable-line react-hooks/exhaustive-deps
  const shown = analysis && conditionsOf(analysis);
  const initial = shown || draft;
  const focused = params.get("t") ?? analysis?.results[0]?.symbol ?? "";
  const view = params.get("view") === "tickers" ? "tickers" : "months";
  const setMonth = (value: number) => update({ m: String(value) });
  const setFocused = (symbol: string) => update({ t: symbol });
  const study = useSeasonalStudy({ kind, analysis, focused, month, setMonth });
  // Result tools read the saved research: today's provisional bar changes only the current year,
  // never the past years they summarize.
  const within = (part: ReactNode) => (
    <ResultExtensions key={analysis!.id} sources={RESULT_EXTENSIONS} analysis={saved ?? analysis!}>{part}</ResultExtensions>
  );
  const run = (values: ConditionValues) => {
    saveConditions(kind, values);
    setDraft(values);
    create.mutate({
      request_id: crypto.randomUUID(),
      kind,
      tickers: values.tickers,
      historical_years: values.years,
      benchmark: values.benchmark,
      sector_benchmark: values.sector_benchmark,
      start_mmdd: values.start,
      end_mmdd: values.end,
    });
  };
  const missing = query.error && "status" in query.error && (query.error as { status?: number }).status === 404;
  // A requested result folds the conditions into its summary line. A run from the drawer,
  // including a changed benchmark, closes it so the new result and its errors are in view.
  const folded = (!!id && !missing) || seeking;
  const [editing, setEditing] = useState(false);
  const rerun = (values: ConditionValues) => { setEditing(false); run(values); };
  const restore = opensDefault && id && maySave && hasSavedConditions(kind) ? (
    <Button type="button" size="control" variant="ghost" data-restore-conditions
      disabled={create.isPending} onClick={() => run(savedConditions(kind))}
      title={t("ui.analysis.restore_last_title",
        { tickers: savedConditions(kind).tickers.join(", ") })}>
      <History />
      {t("ui.analysis.restore_last")}
    </Button>
  ) : null;
  const conditions = maySave ? (
    <Conditions kind={kind} initial={initial} running={create.isPending} onRun={rerun}
      onReferenceChange={analysis ? rerun : undefined} />
  ) : <ReadOnlyConditions />;
  const progress = analysis?.progress ?? [];
  const failed = !create.error && !id && typeof startError === "string" ? startError : null;
  const loading = seeking ? (
    <ResultLoading error={null} missing={false} notFound="" retrying={fallback.isFetching}
      retry={() => void fallback.refetch()} />
  ) : id && !missing && (query.error || !analysis) ? (
    <ResultLoading error={query.error} missing={false} notFound="" retry={restart} retrying={query.isFetching} />
  ) : null;
  // A result on its way keeps the room of its answer and of the bar under it.
  const opening = folded && !analysis && !query.error && !fallback.error;
  return (
    <AnalysisLayout conditions={conditions} folded={folded} editing={editing} onEditingChange={setEditing}
      time={analysis && <ResultSource analysis={analysis} refreshing={refresh.isPending} />}
      actions={analysis && <ExportMenu analysis={analysis} />}
      filters={folded && (
        <ConditionSummary items={shown ? summaryOf(kind, shown, t) : []} ready={!!analysis}
          failed={!!(query.error || fallback.error)} after={restore}
          tickers={{
            value: shown?.tickers, busy: create.isPending, hint: t("ui.analysis.summary.run_hint"),
            references: shown && { benchmark: shown.benchmark, sector: shown.sector_benchmark },
            onRun: (tickers, references) => shown && rerun({ ...shown, ...references, tickers }),
          }}
          aside={!!analysis?.results.length && <TodayLine compact today={analysis.today} on={withToday}
            onChange={setWithToday} refreshing={!!current?.refreshing} />} />
      )}
      notice={<>
        {create.error && <ErrorState compact error={create.error} />}
        {failed && <ErrorState compact error={failed} />}
        {missing && <Notice title={t("ui.analysis.not_found")} />}
        {opensDefault && fallback.error && (
          <ErrorState error={fallback.error} retry={() => void fallback.refetch()}
            retrying={fallback.isFetching} />
        )}
        {analysis && refresh.error && (
          <ErrorState compact error={refresh.error} retry={() => refresh.mutate(false)}
            retrying={refresh.isPending} />
        )}
        <Progress items={progress} onRetry={() => refresh.mutate(true)} retrying={refresh.isPending} />
        {analysis && !analysis.results.length && !progress.some((item) => item.step !== "failed") && (
          <NoResults items={analysis.batch.items} />
        )}
      </>}
      answer={study ? <div className="space-y-2.5">
        <TickerChips analysis={study.analysis} focused={study.result.symbol} onFocus={setFocused} />
        {within(<SeasonalAnswer study={study} />)}
      </div> : opening && <ConclusionSkeleton lines={2} figures={5} detail />}
      bar={study ? <SeasonalBar study={study} /> : opening && <Skeleton className="h-control" />}
    >
      {/* How to start one: not for a reader who cannot. */}
      {!folded && maySave && <Empty kind={kind} />}
      {loading && <Cell span={12}>{loading}</Cell>}
      {study && within(
        <SeasonalBlocks study={study} month={month} setMonth={setMonth} view={view}
          setFocused={setFocused} setView={(value) => update({ view: value === "tickers" ? value : null })} />,
      )}
      {analysis && <Cell span={12}><Method kind={kind} /></Cell>}
    </AnalysisLayout>
  );
}
