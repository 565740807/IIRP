import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { LoaderCircle, Play } from "lucide-react";
import { askedFrom, stillAt } from "@/lib/askedFrom";
import { client, unwrap } from "@/lib/api-client";
import { parseTickers } from "@/lib/analysis";
import { readDraft, useDraft } from "@/lib/drafts";
import { eventsJson, useContextWindow, type EventItem, type EventKind } from "@/lib/events";
import { InfoTip } from "@/components/ui/info";
import { Button } from "@/components/ui/button";
import { EarningsDates } from "@/components/events/EarningsDates";
import { FoldedPart } from "@/components/events/InputParts";
import { Input } from "@/components/ui/input";
import { PasteStep, type Validation } from "@/components/events/PasteStep";
import { PromptSteps } from "@/components/events/PromptStep";
import { WindowChoices } from "@/components/events/WindowChoices";
import { requireReferences, requireTickers, useTickerReview } from "@/lib/tickerReview";
import { TickerReview } from "@/components/analysis/TickerReview";
import { useGuest } from "@/lib/access";
import { saveThenAnalyze, type GuestSave } from "@/lib/guestEventSave";

const SEC_SOURCES = ["sec", "sec_yahoo"];
const fromSec = (event: EventItem) => SEC_SOURCES.includes(event.date_source ?? "");

/** The distinct tickers of an events JSON, in the order they first appear. */
function eventTickers(raw: string) {
  const events = JSON.parse(raw).events as EventItem[];
  return [...new Set(events.map(event => event.ticker))].join(", ");
}

/**
 * The conditions of the earnings and events tabs: the dates of a ticker's reports, or the three
 * steps that have another AI find events (what to look for → copy the prompt → paste the answer,
 * save and analyze); n and the benchmark; the saved sets. A result's own conditions come first.
 */
export function EventInputs({
  kind,
  choices,
  referenceEdit,
  busy,
  currentSet,
  tickers,
  entered,
  saved,
  onAnalysis,
}: {
  kind: EventKind;
  choices: {
    n: number;
    setN: (n: number | null) => void;
    presets: number[];
    defaultN: number;
    min: number;
    max: number;
    benchmark: string | null;
    setBenchmark: (value: string | null) => void;
    sectorBenchmark: string | null;
    setSectorBenchmark: (value: string | null) => void;
    onEdit: () => void;
  };
  /** Grows with every edit of a benchmark. */
  referenceEdit: number;
  busy: boolean;
  currentSet: string | null;
  /** The tickers of the result shown; the date and prompt fields start from them. */
  tickers?: string[];
  /** Tickers run from the summary: earnings fetch their dates, other events fill the prompt. */
  entered?: string[];
  /** The saved sets, among the conditions of a result; without one they stand beside the form. */
  saved?: ReactNode;
  onAnalysis: (id: string) => void;
}) {
  const { t, i18n } = useTranslation();
  // Fetching earnings dates saves them for everyone: the owner's.
  const guest = useGuest();
  // Without a result, a link may name the tickers to start from (?tickers=NVDA).
  const linked = useSearchParams()[0].get("tickers");
  const shown = tickers ?? (linked ? parseTickers(linked) : undefined);
  const queryClient = useQueryClient();
  const span = useContextWindow(kind);
  // Kept until it is saved: also over a reload, a closed drawer and another page.
  const pasted = `events.${kind}.answer`;
  const [text, setText] = useDraft(pasted);
  const [confirmedDates, setConfirmedDates] = useState("");
  const current = useQuery({ queryKey: ["event-set", currentSet], enabled: !!currentSet,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/events/sets/{set_id}", { params: { path: { set_id: currentSet! } }, signal })) });
  const confirmed = current.data?.events.filter(fromSec) ?? [];
  const detailDates = current.data ? eventsJson(current.data.events) : "";
  const [title, setTitle] = useDraft(`events.${kind}.title`);
  const [checked, setChecked] = useState<Validation | null>(null);
  const reviewText = checked?.valid ? checked.tickers.join(", ") : "";
  const review = useTickerReview(reviewText, 1000);
  useEffect(() => { if (reviewText) void review.check(); }, [reviewText]);
  const [checkError, setCheckError] = useState<Error | null>(null);
  const changeText = (value: string) => {
    setText(value);
    setChecked(null);
    setCheckError(null);
    if (!create.isPending) create.reset();
  };
  // A finished 8-K check changes the local records the pasted dates are compared with.
  const [revision, setRevision] = useState(0);
  const recheck = useCallback(() => { setCheckError(null); setRevision((value) => value + 1); }, []);
  useEffect(() => {
    if (!text.trim()) {
      setChecked(null);
      return;
    }
    let current = true;
    const timer = window.setTimeout(() => {
      unwrap(client.POST("/api/v1/events/validate", { body: { kind, text, context_before_days: span.before, context_after_days: span.after } }))
        .then((value) => current && (setChecked(value), setCheckError(null)))
        .catch((error: Error) => current && setCheckError(error));
    }, 400);
    return () => {
      current = false;
      window.clearTimeout(timer);
    };
  }, [text, kind, span.before, span.after, revision]);
  const guestSave = useRef<GuestSave | null>(null);
  const create = useMutation({
    mutationFn: async (raw?: string) => {
      const tickers = raw ? eventTickers(raw) : reviewText;
      await requireTickers(queryClient, tickers, 1000);
      const references = await requireReferences(queryClient, choices.benchmark,
        choices.sectorBenchmark);
      if (raw === undefined && readDraft(pasted) !== text) {
        throw new Error(t("ui.analysis.tickers.changed"));
      }
      const source = raw ?? text;
      const saveSet = (request_id: string) => unwrap(client.POST("/api/v1/events/sets", {
        body: {
          kind, language: i18n.language.startsWith("zh") ? "zh" : "en", text: source,
          title: title.trim() || null, request_id, analyze: true, n: choices.n, ...references,
        },
      }));
      if (!guest) return saveSet(crypto.randomUUID());
      // A guest's list is saved alone; its analysis is asked for next, as from the saved list.
      const analysis = await saveThenAnalyze(guestSave, JSON.stringify([kind, source, title.trim()]),
        JSON.stringify([choices.n, references]), saveSet,
        () => void queryClient.invalidateQueries({ queryKey: ["event-sets", kind] }),
        (set_id, request_id) => unwrap(client.POST("/api/v1/events/sets/{set_id}/analyses", {
          params: { path: { set_id } }, body: { request_id, n: choices.n, ...references },
        })));
      return { analysis };
    },
    onMutate: () => ({ text: readDraft(pasted), from: askedFrom() }),
    onSuccess: (created, _raw, asked) => {
      // Text pasted since is the next list, not this one.
      if (readDraft(pasted) === asked.text) {
        setText("");
        setTitle("");
      }
      void queryClient.invalidateQueries({ queryKey: ["event-sets", kind] });
      if (created.analysis && stillAt(asked.from))
        onAnalysis(created.analysis.analysis_id);
    },
  });
  // A corrected, preset or cleared benchmark makes an earlier benchmark error stale.
  useEffect(() => {
    if (!create.isPending) create.reset();
  }, [choices.benchmark, choices.sectorBenchmark, referenceEdit]);
  const steps = <>
    <PromptSteps kind={kind} span={span} dates={confirmedDates || detailDates}
      hasSecDates={!!confirmedDates || !!confirmed.length} shown={entered ?? shown} />
    <PasteStep kind={kind} text={text} setText={changeText} checked={checked} error={checkError} onChecked={recheck}>
      {/* Right under the pasted text, so the next step is in view; it waits for a passing check. */}
      {!!text.trim() && <>
        {checked?.valid && <Input value={title} maxLength={200} placeholder={t("ui.events.paste.title_placeholder")} aria-label={t("ui.events.paste.title")} onChange={(e) => setTitle(e.target.value)} className="w-full" />}
        <TickerReview text={reviewText} review={review} />
        <Button size="control" className="w-full" disabled={!checked?.valid || create.isPending} onClick={() => create.mutate(undefined)}>
          {create.isPending ? <LoaderCircle className="motion-safe:animate-spin" /> : <Play />}
          {t("ui.events.paste.save_analyze")}
        </Button>
        {checked && !checked.valid && <p className="text-caption text-muted-foreground">{t("ui.events.paste.fix_first", { count: checked.errors.length })}</p>}
        {create.error && <p role="alert" className="text-table text-destructive">{create.error.message}</p>}
      </>}
    </PasteStep>
  </>;
  // Fetching earnings dates is the owner's: a guest's earnings start from the prompt.
  const fetches = kind === "earnings" && !guest;
  const windows = <WindowChoices {...choices} busy={busy} />;
  return (
    <div className="flex flex-col gap-4 *:not-first:border-t *:not-first:pt-4">
      {fetches && (
        <div className="space-y-2.5">
          <EarningsDates busy={create.isPending} error={create.error}
            initialSymbol={entered?.[0] ?? shown?.[0]} fetchAtOnce={!!entered}
            onAnalyze={(events) => {
              const raw = eventsJson(events);
              setConfirmedDates(events.some(fromSec) ? raw : "");
              create.mutate(raw);
            }} />
          <p className="flex items-center gap-1 text-caption text-muted-foreground">
            {t("ui.events.dates.default_method")}<InfoTip>{t("ui.events.dates.ai_method")}</InfoTip>
          </p>
        </div>
      )}
      {(fetches || saved) && windows}
      {saved}
      {fetches ? (
        <FoldedPart title={t("ui.events.dates.ai_optional")} open={!!text}>
          <div className="space-y-5">{steps}</div>
        </FoldedPart>
      ) : steps}
      {!fetches && !saved && windows}
    </div>
  );
}
