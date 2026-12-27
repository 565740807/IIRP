import { useTranslation } from "react-i18next";
import { Check, CircleAlert, LoaderCircle } from "lucide-react";
import { tm } from "@/i18n";
import type { Schemas } from "@/lib/api-client";
import { cn } from "@/lib/utils";
import { Card } from "@/components/ui/card";
import { ProgressBar, RetryButton } from "@/components/ui/states";

type Item = Schemas["TickerProgress"];
const STEPS = ["download", "compute", "done"] as const;

/** One ticker's steps, the current one in the color of the text: download prices → compute → done. */
function Row({ item }: { item: Item }) {
  const { t } = useTranslation();
  const at = STEPS.indexOf(item.step as (typeof STEPS)[number]);
  return (
    <li data-progress={item.symbol} data-step={item.step}
      className="grid min-h-row grid-cols-[5rem_minmax(0,1fr)] items-center gap-3 border-t py-1 text-table first:border-t-0">
      <span className="truncate font-semibold tabular-nums" title={item.symbol}>{item.symbol}</span>
      {item.step === "failed" ? (
        <span className="flex min-w-0 items-start gap-1.5 text-destructive">
          <CircleAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          <span className="min-w-0">
            {t("ui.analysis.progress.failed")}{item.reason ? ` · ${tm(item.reason)}` : ""}
          </span>
        </span>
      ) : (
        <ol className="flex flex-wrap items-center gap-x-4 gap-y-1">
          {item.step === "queued" && (
            <li className="text-muted-foreground">{t("ui.analysis.progress.queued")}</li>
          )}
          {STEPS.map((step, index) => {
            const done = at > index || item.step === "done";
            const current = at === index && !done;
            return (
              <li key={step} aria-current={current ? "step" : undefined}
                className={cn("inline-flex items-center gap-1",
                  current ? "font-semibold" : "text-muted-foreground")}>
                {current ? <LoaderCircle className="size-3.5 motion-safe:animate-spin" aria-hidden />
                  : done ? <Check className="size-3.5" aria-hidden /> : null}
                {t(`ui.analysis.progress.${step}`)}
              </li>
            );
          })}
        </ol>
      )}
    </li>
  );
}

/**
 * Step-by-step progress of a research, one row per ticker. It stays while any
 * ticker is still working or has failed, and leaves once all are done.
 */
export function Progress({ items, onRetry, retrying }: { items: Item[]; onRetry?: () => void; retrying?: boolean }) {
  const { t } = useTranslation();
  if (!items.some((item) => item.step !== "done")) return null;
  const done = items.filter((item) => item.step === "done").length;
  const failed = items.some((item) => item.step === "failed");
  return (
    <div aria-live="polite">
      <Card id="progress" title={t("ui.analysis.progress.title")}
        note={t("ui.analysis.progress.count", { done, total: items.length })}
        actions={failed && onRetry && (
          <RetryButton size="control" retry={onRetry} retrying={retrying} label={t("ui.analysis.progress.retry")} />
        )}>
        <ProgressBar done={done} total={items.length} />
        <ul className="mt-1.5 max-h-72 overflow-y-auto">
          {items.map((item) => <Row key={item.symbol} item={item} />)}
        </ul>
      </Card>
    </div>
  );
}
