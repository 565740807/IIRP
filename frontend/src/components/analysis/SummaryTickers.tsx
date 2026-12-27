import { useEffect, useId, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { LoaderCircle, Play } from "lucide-react";
import { MAX_TICKERS, parseTickers } from "@/lib/analysis";
import { requireReferences, useTickerReview } from "@/lib/tickerReview";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { TickerReview } from "@/components/analysis/TickerReview";

export type References = { benchmark: string | null; sector_benchmark: string | null };

/** The ticker field of a summary line and what running it does. */
export type SummaryTickerSpec = {
  /** The result's tickers; undefined until it has loaded. */
  value?: string[];
  /** One ticker per run (earnings dates). */
  single?: boolean;
  busy?: boolean;
  /** What a run does, for the button's hover text. */
  hint: string;
  /** References the run keeps; they are checked as the form checks them. */
  references?: { benchmark: string | null; sector: string | null };
  /** `changed`: false when the drawer opens with the result's own tickers. */
  onRun: (tickers: string[], references: References | undefined, changed: boolean) => void;
};

/**
 * The tickers of the result, editable in place: Enter or the button checks
 * them as the conditions form does (count, local review, references) and
 * runs them with the result's other conditions. The review, suggestions and
 * errors open under the field. Escape returns to the result's tickers.
 * The result's own tickers do not run again: with `onDone` (the drawer)
 * they open it as they are, without it there is nothing to run.
 */
export function SummaryTickers({ spec, ready, onDone }: {
  spec: SummaryTickerSpec; ready: boolean; onDone?: (field: HTMLInputElement) => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const shown = spec.value?.join(", ");
  const [text, setText] = useState(shown ?? "");
  const [error, setError] = useState<string | null>(null);
  const [focused, setFocused] = useState(false);
  const [checking, setChecking] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  const latest = useRef(text);
  latest.current = text;
  const panel = useId();
  // A new result shows its own tickers; while one loads the submitted text stays.
  useEffect(() => {
    if (shown === undefined) return;
    setText(shown);
    setError(null);
  }, [shown]);
  const review = useTickerReview(text);
  const tickers = parseTickers(text);
  const limit = spec.single ? 1 : MAX_TICKERS;
  const tooMany = tickers.length > limit;
  const locked = !ready || !!spec.busy || checking;
  const changed = shown !== undefined && tickers.join(", ") !== shown;
  const blocked = !!review.error || (!!review.data && !review.data.valid);
  const open = changed && (focused || blocked || tooMany || !!error);
  const idle = !changed && !onDone;
  const edit = (value: string) => { setText(value); setError(null); };
  const run = async () => {
    if (locked || !tickers.length || tooMany || idle) return;
    if (!changed) {
      if (spec.value && field.current) {
        spec.onRun(spec.value, undefined, false);
        onDone?.(field.current);
      }
      return;
    }
    const submitted = text;
    setChecking(true);
    try {
      const checked = await review.check();
      if (!checked?.valid) return;
      if (spec.single && checked.items.length !== 1) {
        setError(t("ui.analysis.tickers.single"));
        return;
      }
      const references = spec.references && await requireReferences(queryClient,
        spec.references.benchmark, spec.references.sector);
      if (latest.current !== submitted) return;
      spec.onRun(checked.items.map((item) => item.symbol), references || undefined, true);
      if (field.current) onDone?.(field.current);
    } catch (failure) {
      if (latest.current === submitted) setError((failure as Error).message);
    } finally {
      setChecking(false);
    }
  };
  return (
    <div className="relative flex max-w-full min-w-0"
      onFocus={() => setFocused(true)}
      onBlur={(event) => {
        if (event.currentTarget.contains(event.relatedTarget)) return;
        setFocused(false);
        if (changed && tickers.length && !tooMany) void review.check();
      }}>
      <Input ref={field} data-summary-item="tickers" value={text} title={text}
        aria-label={t("ui.analysis.form.tickers")} aria-describedby={open ? panel : undefined}
        aria-busy={checking || !!spec.busy} readOnly={locked}
        placeholder={spec.single ? "AAPL" : "MSFT, AAPL"} spellCheck={false} autoComplete="off"
        onChange={(event) => edit(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.nativeEvent.isComposing) {
            event.preventDefault();
            void run();
          } else if (event.key === "Escape" && changed) {
            event.stopPropagation();
            edit(shown ?? "");
          }
        }}
        className={cn("min-w-0 rounded-r-none border-r-0 font-semibold uppercase",
          "placeholder:font-normal placeholder:normal-case read-only:text-muted-foreground")}
        // As wide as its codes within bounds; a longer list scrolls inside and shows on hover.
        style={{ width: `calc(${Math.min(Math.max(text.length, spec.single ? 8 : 10),
          spec.single ? 12 : 26)}ch + 2.25rem)` }} />
      <Button type="button" size="control" data-ticker-action title={spec.hint}
        disabled={locked || !tickers.length || tooMany || idle} onClick={() => void run()}
        className="rounded-l-none">
        {checking || spec.busy ? <LoaderCircle className="motion-safe:animate-spin" /> : <Play />}
        {t("ui.analysis.summary.run")}
      </Button>
      {open && (
        <div id={panel} data-summary-review
          className={cn("absolute top-full left-0 z-30 mt-1 w-80 max-w-[calc(100vw-2rem)] space-y-1.5",
            "rounded-control bg-popover p-3 text-popover-foreground shadow-lg ring-1 ring-border")}>
          <p className={cn("text-caption text-muted-foreground", tooMany && "text-destructive")}>
            {spec.single ? spec.hint
              : t("ui.analysis.form.tickers_hint", { count: tickers.length, max: MAX_TICKERS })}
          </p>
          {tooMany && spec.single && (
            <p className="text-table text-destructive">{t("ui.analysis.tickers.single")}</p>
          )}
          <TickerReview text={text} review={review} onCorrect={edit} />
          {error && <p role="alert" className="text-table text-destructive">{error}</p>}
        </div>
      )}
    </div>
  );
}
