import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Play, X } from "lucide-react";
import {
  DEFAULT_CONDITIONS, MAX_TICKERS, monthName, parseTickers, type ConditionValues, type SeasonalKind,
} from "@/lib/analysis";
import { requireReferences, useTickerReview } from "@/lib/tickerReview";
import { ReferenceChoice } from "@/components/analysis/References";
import { TickerReview } from "@/components/analysis/TickerReview";
import { Button } from "@/components/ui/button";
import { wholeNumber } from "@/components/ui/draft-input";
import { Field } from "@/components/ui/field";
import { NumberInput, Textarea } from "@/components/ui/input";
import { Segmented } from "@/components/ui/segmented";
import { Select } from "@/components/ui/select";
import { ErrorState } from "@/components/ui/states";
import { Tag } from "@/components/ui/tag";

export { DEFAULT_CONDITIONS, type ConditionValues };

const YEAR_PRESETS = [5, 8, 10, 15, 20, 30];

/** The inputs one run depends on; an edit while it is checked makes that run stale. */
function inputKey(text: string, years: number, market: string | null, sector: string | null,
  start: string, end: string) {
  return JSON.stringify([text, years, market, sector, start, end]);
}

export function MonthDay({ value, onChange, label }: { value: string; onChange: (value: string) => void; label: string }) {
  const [month, day] = value.split("-").map(Number);
  const days = new Date(Date.UTC(2000, month, 0)).getUTCDate();
  const set = (m: number, d: number) => onChange(`${String(m).padStart(2, "0")}-${String(Math.min(d, new Date(Date.UTC(2000, m, 0)).getUTCDate())).padStart(2, "0")}`);
  const numbers = (count: number) => Array.from({ length: count }, (_, index) => String(index + 1));
  return (
    <div className="flex gap-1.5" role="group" aria-label={label}>
      <Select aria-label={label} value={String(month)} onValue={(next) => set(Number(next), day)}
        options={numbers(12).map((item) => ({ value: item, label: monthName(Number(item)) }))} />
      <Select aria-label={label} value={String(day)} onValue={(next) => set(month, Number(next))}
        options={numbers(days).map((item) => ({ value: item, label: item }))} />
    </div>
  );
}

/**
 * Research conditions: up to 20 tickers, this year plus n complete past years,
 * the benchmark (S&P 500 by default, or none) and, for an interval, its
 * start and end month-day. Nothing is fetched until the reader runs it.
 */
export function Conditions({
  kind,
  initial,
  running,
  onRun,
  onReferenceChange,
}: {
  kind: SeasonalKind;
  initial: ConditionValues;
  running: boolean;
  onRun: (values: ConditionValues) => void;
  onReferenceChange?: (values: ConditionValues) => void;
}) {
  const { t } = useTranslation();
  const [text, setText] = useState(initial.tickers.join(", "));
  const [years, setYears] = useState(initial.years);
  const [benchmark, setBenchmark] = useState<string | null>(initial.benchmark);
  const [sectorBenchmark, setSectorBenchmark] = useState(initial.sector_benchmark);
  const [marketValid, setMarketValid] = useState(true);
  const [sectorValid, setSectorValid] = useState(true);
  const [start, setStart] = useState(initial.start);
  const [end, setEnd] = useState(initial.end);
  const identity = JSON.stringify(initial);
  useEffect(() => {
    // Opening another research shows its conditions.
    const value = JSON.parse(identity) as ConditionValues;
    setText(value.tickers.join(", "));
    setYears(value.years);
    setBenchmark(value.benchmark);
    setSectorBenchmark(value.sector_benchmark);
    setStart(value.start);
    setEnd(value.end);
  }, [identity]);
  const tickers = parseTickers(text);
  const review = useTickerReview(text);
  const queryClient = useQueryClient();
  const [referenceError, setReferenceError] = useState<Error | null>(null);
  const referenceRevision = useRef(0);
  const editReference = () => { referenceRevision.current++; setReferenceError(null); };
  useEffect(() => { setReferenceError(null); }, [benchmark, sectorBenchmark, identity]);
  const currentInput = inputKey(text, years, benchmark, sectorBenchmark, start, end);
  const latestInput = useRef(currentInput);
  latestInput.current = currentInput;
  const submitting = useRef(false);
  const tooMany = tickers.length > MAX_TICKERS;
  const current = new Date().getFullYear();
  const valid = tickers.length > 0 && !tooMany && years >= 1 && years <= 30 && (kind === "monthly" || start !== end) && marketValid && sectorValid;
  const execute = async (callback: typeof onRun, changes: Partial<ConditionValues> = {}) => {
    if (!valid || submitting.current || running) return;
    submitting.current = true;
    const revision = referenceRevision.current;
    const market = changes.benchmark === undefined ? benchmark : changes.benchmark;
    const sector = changes.sector_benchmark === undefined ? sectorBenchmark : changes.sector_benchmark;
    const expectedInput = inputKey(text, years, market, sector, start, end);
    const stillCurrent = () => revision === referenceRevision.current
      && [currentInput, expectedInput].includes(latestInput.current);
    try {
      const checked = await review.check();
      if (!checked?.valid) return;
      const references = await requireReferences(queryClient, market, sector);
      if (!stillCurrent()) return;
      setReferenceError(null);
      const symbols = checked.items.map(item => item.symbol);
      callback({ tickers: symbols, years, start, end, ...changes, ...references });
    } catch (error) {
      if (stillCurrent()) setReferenceError(error as Error);
    } finally {
      submitting.current = false;
    }
  };
  // Leaving the field for the run button lets that action do the check.
  const checkOnBlur = (next: Element | null) => {
    if (!next?.hasAttribute("data-ticker-action") && !tooMany && tickers.length) void review.check();
  };
  const interval = end < start ? t("ui.analysis.form.cross_year") : undefined;
  return (
    <form
      className="space-y-5"
      onSubmit={(event) => {
        event.preventDefault();
        void execute(onRun);
      }}
    >
      <Field stack name={t("ui.analysis.form.tickers")} data-condition-field="tickers"
        note={tooMany ? undefined
          : t("ui.analysis.form.tickers_hint", { count: tickers.length, max: MAX_TICKERS })}
        error={tooMany
          ? t("ui.analysis.form.tickers_hint", { count: tickers.length, max: MAX_TICKERS }) : undefined}>
        <Textarea
          value={text}
          onChange={(event) => setText(event.target.value)}
          onBlur={(event) => checkOnBlur(event.relatedTarget)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              event.currentTarget.form?.requestSubmit();
            }
          }}
          rows={2}
          placeholder="MSFT, AAPL, NVDA"
          aria-label={t("ui.analysis.form.tickers")}
          className="font-medium uppercase placeholder:font-normal placeholder:normal-case"
        />
        <TickerReview text={text} review={review} onCorrect={setText}/>
        {tickers.length > 1 && (
          <div className="flex flex-wrap gap-1.5">
            {tickers.map((ticker) => (
              <Tag key={ticker} className="h-control py-0 pr-0 font-semibold text-foreground">
                {ticker}
                <Button type="button" variant="ghost" size="control"
                  aria-label={t("ui.analysis.form.remove", { ticker })}
                  onClick={() => setText(tickers.filter((item) => item !== ticker).join(", "))}
                  className="w-control px-0 text-muted-foreground">
                  <X />
                </Button>
              </Tag>
            ))}
          </div>
        )}
      </Field>

      {kind === "interval" && (
        <Field stack group name={t("ui.analysis.form.interval")} data-condition-field="interval"
          note={interval}
          error={start === end ? t("ui.analysis.form.same_day") : undefined}>
          <MonthDay value={start} onChange={setStart} label={t("ui.analysis.form.start")} />
          <MonthDay value={end} onChange={setEnd} label={t("ui.analysis.form.end")} />
        </Field>
      )}

      <Field stack group name={t("ui.analysis.form.years")} data-condition-field="years"
        note={t("ui.analysis.form.years_hint",
          { first: current - years, last: current - 1, current })}>
        <Segmented value={String(years)} onValue={(value) => setYears(Number(value))}
          label={t("ui.analysis.form.years")}
          options={YEAR_PRESETS.map((value) => ({ value: String(value),
            label: <span className="inline-block min-w-5 text-center">{value}</span> }))} />
        <NumberInput
          type="number"
          min={1}
          max={30}
          value={years}
          accepts={(value) => wholeNumber(value, 1, 30)}
          data-field-focus
          aria-label={t("ui.analysis.form.years_custom")}
          onValue={(value) => setYears(Number(value))}
          className="w-18"
        />
      </Field>

      {referenceError && <ErrorState compact error={referenceError} />}
      <Button data-ticker-action type="submit" size="control" className="w-full"
        disabled={!valid || running}>
        {running ? <LoaderCircle className="motion-safe:animate-spin" /> : <Play />}
        {t("ui.analysis.form.run")}
      </Button>

      <div data-condition-field="benchmark">
        <ReferenceChoice onEdit={editReference} value={benchmark} onValidity={setMarketValid}
          onChange={(value) => {
            setBenchmark(value);
            if (onReferenceChange) void execute(onReferenceChange, { benchmark: value });
          }} />
      </div>
      <div data-condition-field="sector">
        <ReferenceChoice onEdit={editReference} value={sectorBenchmark} onValidity={setSectorValid}
          sector onChange={(value) => {
            setSectorBenchmark(value);
            if (onReferenceChange) void execute(onReferenceChange, { sector_benchmark: value });
          }} />
      </div>
    </form>
  );
}
