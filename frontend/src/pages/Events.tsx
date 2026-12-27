import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { LoaderCircle } from "lucide-react";
import { RESULT_EXTENSIONS } from "@/features";
import { benchmarkName } from "@/lib/analysis";
import type { EventKind } from "@/lib/events";
import { ResultExtensions } from "@/lib/resultExtensions";
import { AnalysisLayout, ConditionSummary, ReadOnlyConditions } from "@/components/analysis/AnalysisLayout";
import { Progress } from "@/components/analysis/Progress";
import { NoResults, ResultLoading } from "@/components/analysis/ResultStates";
import { TodayLine } from "@/components/analysis/TodayLine";
import { EventAnswer } from "@/components/events/EventAnswer";
import { EventBar } from "@/components/events/EventBar";
import { EventBlocks } from "@/components/events/EventBlocks";
import { EventFilterBar } from "@/components/events/EventFilterBar";
import { EventInputs } from "@/components/events/EventInputs";
import {
  EmptyEvents, EventExport, EventMethod, EventSource, summaryOf,
} from "@/components/events/EventPageParts";
import { SavedSets } from "@/components/events/SavedSets";
import { useEventStudy } from "@/components/events/eventStudy";
import { useEventsPage } from "@/components/events/useEventsPage";
import { Cell } from "@/components/layout/cells";
import { Notice } from "@/components/ui/notice";
import { ConclusionSkeleton } from "@/components/ui/conclusion";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";

/**
 * Earnings and custom events: the prompt, the pasted JSON and the saved sets in the conditions
 * (in the middle of the page, or a drawer once a result is shown), then the answer of the chosen
 * analysis and its blocks. ?a= is the analysis, ?n= the window, ?t= the ticker shown.
 */
export function EventsPage({ kind }: { kind: EventKind }) {
  const { t } = useTranslation();
  const {
    maySave, choices, benchmark, setBenchmark, sectorBenchmark, setSectorBenchmark,
    referenceEdit, editReference, setN, update, filters, query, refresh, restart, saved, withToday,
    setWithToday, current, analysis, open, variant, focused, missing, ready, folded, editing,
    edit, entered, setEntered, generating,
  } = useEventsPage(kind);
  const study = useEventStudy({ kind, analysis, focused, onFocus: (symbol) => update({ t: symbol }) });
  const asked = `${analysis?.id}:${JSON.stringify(filters)}`;
  // Result tools read the saved analysis: today's provisional values are shown but never part of
  // what those tools summarize.
  const within = (part: ReactNode) => (
    <ResultExtensions key={asked} sources={RESULT_EXTENSIONS} analysis={saved ?? analysis!}>{part}</ResultExtensions>
  );
  const start = (next: string) => { edit(false); open(next); };
  const saves = (card: boolean) => (
    <SavedSets card={card} kind={kind} n={choices.n} benchmark={benchmark} sectorBenchmark={sectorBenchmark}
      referenceEdit={referenceEdit} current={analysis?.event_set_id ?? null} onAnalysis={start} />
  );
  const pairing = study?.result.benchmark;
  const working = analysis?.progress.some((item) => item.step !== "failed");
  // A result on its way keeps the room of its answer and of the bar under it.
  const opening = folded && !analysis && !query.error;
  return (
    <AnalysisLayout
      folded={folded}
      editing={editing}
      onEditingChange={edit}
      status={(generating || variant.error) && (
        <>
          {generating && (
            <p role="status" className="flex items-center gap-1.5 text-caption text-muted-foreground">
              <LoaderCircle className="size-3 motion-safe:animate-spin" />
              {t("ui.events.generating")}
            </p>
          )}
          {variant.error && <ErrorState compact error={variant.error} />}
        </>
      )}
      conditions={!maySave ? <ReadOnlyConditions /> : (
        <EventInputs
          kind={kind}
          choices={{ ...choices, setN, benchmark, setBenchmark, sectorBenchmark, setSectorBenchmark,
            onEdit: editReference }}
          referenceEdit={referenceEdit}
          busy={variant.isPending}
          currentSet={analysis?.event_set_id ?? null}
          tickers={analysis?.tickers.map((item) => item.symbol)}
          entered={entered ?? undefined}
          saved={folded && saves(false)}
          onAnalysis={start}
        />
      )}
      time={analysis && <EventSource analysis={analysis} refreshing={refresh.isPending} />}
      actions={analysis && <EventExport analysis={analysis} filters={filters} />}
      filters={folded && (
        <div className="space-y-2.5">
          <ConditionSummary title={analysis?.title} items={analysis ? [...summaryOf(analysis, t), ...(maySave && kind === "custom"
            ? [{ key: "add", field: "prompt", text: t("ui.events.summary.add") }] : [])] : []}
            ready={!!analysis} failed={!!query.error}
            tickers={{
              value: analysis?.tickers.map((item) => item.symbol), single: kind === "earnings",
              hint: t(`ui.events.summary.run_${kind}`), opens: kind === "earnings" || "prompt",
              // The result's own ticker opens the earnings dates without fetching them again.
              onRun: (next, _references, changed) =>
                setEntered(changed || kind !== "earnings" ? next : null),
            }}
            aside={ready && analysis && <TodayLine compact today={analysis.today} on={withToday}
              onChange={setWithToday} refreshing={!!current?.refreshing} />} />
          {analysis && (
            <EventFilterBar kind={kind} analysis={analysis} filters={filters} update={update}
              fetching={query.isFetching} />
          )}
        </div>
      )}
      notice={<>
        {missing && <Notice title={t("ui.events.not_found")} />}
        {variant.error && <ErrorState compact error={variant.error} />}
        {analysis && query.error && !missing && (
          <ErrorState compact error={query.error} retry={restart} retrying={query.isFetching} />
        )}
        {analysis && refresh.error && (
          <ErrorState compact error={refresh.error} retry={() => refresh.mutate(false)}
            retrying={refresh.isPending} />
        )}
        {analysis && (
          <Progress items={analysis.progress} onRetry={() => refresh.mutate(true)} retrying={refresh.isPending} />
        )}
        {analysis && !ready && !working && <NoResults items={analysis.tickers} />}
        {pairing && pairing.status !== "available" && (
          <Notice title={t("ui.analysis.benchmark_pending", { name: benchmarkName(pairing.symbol) })} />
        )}
      </>}
      answer={study ? within(<EventAnswer study={study} />) : opening && <ConclusionSkeleton lines={2} figures={5} detail />}
      bar={study ? <EventBar study={study} /> : opening && <Skeleton className="h-control" />}
    >
      {/* How to start one: not for a reader who cannot. */}
      {!folded && maySave && <div className="flex flex-col gap-blocks"><EmptyEvents kind={kind} />{saves(true)}</div>}
      {folded && !analysis && (
        <Cell span={12}>
          <ResultLoading error={query.error} missing={false} notFound="" retry={restart} retrying={query.isFetching} />
        </Cell>
      )}
      {/* With every event of the ticker filtered out the answer says so, and there is nothing to draw. */}
      {study && study.result.rows.length > 0 && <EventBlocks key={asked} study={study} />}
      {analysis && <Cell span={12}><EventMethod n={analysis.n} /></Cell>}
    </AnalysisLayout>
  );
}
