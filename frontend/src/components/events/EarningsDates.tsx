import { useTranslation } from "react-i18next";
import type { EventItem } from "@/lib/events";
import { formatLocal } from "@/lib/format";
import { tm } from "@/i18n";
import { EarningsDateList } from "@/components/events/EarningsDateList";
import { useEarningsDates, type EarningsDatesOptions } from "@/components/events/useEarningsDates";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState, ProgressBar } from "@/components/ui/states";
import { InfoTip } from "@/components/ui/info";
import { Field } from "@/components/ui/field";
import { Input, NumberInput } from "@/components/ui/input";
import { LargeView } from "@/components/ui/large-view";
import { TickerReview } from "@/components/analysis/TickerReview";
import { wholeNumber } from "@/components/ui/draft-input";

/** What asks for the rest of the dates, by how the last look for them ended. */
const AGAIN: Record<string, "retry_failed" | "continue_remaining" | "resume"> = {
  FAILED: "retry_failed", PARTIAL: "retry_failed", CANCELLED: "continue_remaining", PAUSED: "resume",
};

/** Source records stay local; the editable copy becomes an ordinary saved event set. */
export function EarningsDates({ onAnalyze, ...options }: EarningsDatesOptions & {
  onAnalyze?: (events: EventItem[]) => void;
}) {
  const { t } = useTranslation();
  const { busy = false, error = null, verifySymbol } = options;
  const {
    symbol, setSymbol, years, setYears, batch, batchSymbol, open, setOpen, remove,
    setRestored, review, request, query, running, dropped, events, control, progress, unresolved,
    missingFiscal, canAnalyze, failed, sourceErrors, manualAllowed, edit,
  } = useEarningsDates(options);
  const analyze = () => {
    if (canAnalyze) onAnalyze?.(events.map(({ originalKey: _key, ...row }) =>
      row.fiscal_year && row.fiscal_quarter ? row : { ...row, fiscal_year: null, fiscal_quarter: null }));
  };
  const look = () => running ? setOpen(true) : request.mutate();
  const status = query.data?.status;
  const messages = [control.error?.message, query.error?.message,
    ...(failed ? [] : query.data?.errors ?? []), error?.message].filter(Boolean);
  return (
    <section className={verifySymbol ? "inline-block" : "space-y-2.5"}
      onClick={verifySymbol ? (event) => event.stopPropagation() : undefined}>
      {verifySymbol ? (
        <Button size="control" variant="secondary" disabled={request.isPending} onClick={look}>
          {t("ui.events.dates.verify")}
        </Button>
      ) : (
        <>
          <h3 className="flex items-center gap-1 text-block font-semibold">
            {t("ui.events.dates.title")}<InfoTip>{t("ui.events.dates.method")}</InfoTip>
          </h3>
          <Field stack name={t("ui.analysis.form.tickers")}>
            <Input aria-label={t("ui.events.dates.symbol")} disabled={request.isPending} value={symbol}
              spellCheck={false} autoComplete="off" className="w-full uppercase"
              onChange={({ target }) => { setSymbol(target.value.toUpperCase()); request.reset(); }}
              onBlur={(event) => {
                if (!event.relatedTarget?.hasAttribute("data-ticker-action") && symbol.trim()) void review.check();
              }} />
          </Field>
          <TickerReview text={symbol} review={review} onCorrect={(value) => { setSymbol(value); request.reset(); }} />
          <Field name={t("ui.events.prompt.years")}>
            <NumberInput aria-label={t("ui.events.dates.years")} type="number" min={1} max={30} className="w-20"
              disabled={request.isPending} value={years} accepts={(value) => wholeNumber(value, 1, 30)}
              onValue={(value) => setYears(Number(value))} />
          </Field>
          <Button data-ticker-action size="control" className="w-full" onClick={look}
            disabled={request.isPending || !symbol.trim() || years < 1 || years > 30}>
            {t("ui.events.dates.fetch")}
          </Button>
        </>
      )}
      {batch && (
        <Button variant="secondary" size="control" className={verifySymbol ? "ml-2" : "w-full"} onClick={() => setOpen(true)}>
          {t("ui.events.dates.review", { count: events.length, symbol: batchSymbol })}
        </Button>
      )}
      {request.error && <p role="alert" className="text-table text-destructive">{request.error.message}</p>}
      <LargeView open={open} onOpenChange={setOpen} title={`${batchSymbol} · ${t("ui.events.dates.title")}`}>
        <div className="flex min-h-0 flex-1 flex-col gap-3">
          <p className="text-table text-muted-foreground">
            {t(verifySymbol ? "ui.events.dates.verify_hint" : "ui.events.dates.edit_hint")}
          </p>
          {!failed && (
            <div role="status" data-testid="earnings-date-progress"
              className="flex flex-wrap items-center justify-between gap-2 rounded-control bg-muted px-3.5 py-2.5 text-table">
              <div className="min-w-0 space-y-1">
                <p>{!running ? t(`ui.events.dates.state.${status ?? "QUEUED"}`)
                  : !progress?.total || progress.discovering ? t("events.dates.discovering")
                    : progress.remaining_seconds == null ? t("ui.events.dates.checked", progress)
                      : t("events.dates.checking_progress", { ...progress, seconds: progress.remaining_seconds })}</p>
                {progress?.waiting_retry && <p>{t("events.dates.header_retry", { count: progress.total - progress.checked })}</p>}
                {(running || progress) && <p className="text-caption text-muted-foreground">
                  {running ? t("ui.events.dates.background_note") : t("ui.events.dates.checked", progress)}</p>}
                {running && !events.length && <ProgressBar done={progress?.checked}
                  total={progress?.discovering ? null : progress?.total} />}
              </div>
              {running && (
                <Button variant="outline" size="control" onClick={() => control.mutate("cancel")}
                  disabled={control.isPending || status === "CANCEL_REQUESTED"}>{t("ui.events.dates.stop")}</Button>
              )}
              {status && status in AGAIN && (
                <Button variant="outline" size="control" disabled={control.isPending}
                  onClick={() => control.mutate(AGAIN[status])}>{t("ui.events.dates.retry_fetch")}</Button>
              )}
            </div>
          )}
          {running && !events.length ? (
            <div className="space-y-2" role="status" aria-label={t("ui.events.dates.loading")}>
              {[1, 2, 3].map((key) => <Skeleton key={key} className="h-12 w-full" />)}
            </div>
          ) : failed ? (
            <ErrorState error={t("ui.events.dates.failed")}
              hint={<>
                {sourceErrors.length > 0 && <span className="block">{sourceErrors.join(" · ")}</span>}
                {t("ui.events.dates.failed_hint")}
              </>}
              retry={() => control.mutate("retry_failed")} retrying={control.isPending} />
          ) : (
            <>
              {!running && !events.length && (
                <EmptyState compact title={t(verifySymbol ? "ui.events.dates.verify_empty" : "ui.events.dates.empty")} />
              )}
              {dropped > 0 && (
                <p role="status" data-testid="earnings-date-dropped"
                  className="flex flex-wrap items-center gap-2 text-table text-muted-foreground">
                  {t("ui.events.dates.dropped", { count: dropped })}
                  <Button variant="link" size="control" className="min-w-control px-0" onClick={() => setRestored(true)}>
                    {t("ui.events.dates.restore")}
                  </Button>
                </p>
              )}
              {!!events.length && <EarningsDateList events={events} manualAllowed={manualAllowed} edit={edit} remove={remove} />}
            </>
          )}
          {messages.map((message, i) => (
            <p key={i} role="alert" className="text-table text-destructive">{tm(message!)}</p>
          ))}
          {query.error && (
            <Button variant="outline" size="control" className="self-start" disabled={query.isFetching}
              onClick={() => void query.refetch()}>{t("ui.events.dates.retry")}</Button>
          )}
          <div className="flex flex-wrap items-center justify-end gap-x-3 gap-y-2 text-caption">
            <span className="mr-auto text-muted-foreground">
              {t("ui.events.dates.fetched", { time: formatLocal(query.data?.fetched_at) })}
            </span>
            {onAnalyze && (
              <>
                {unresolved > 0 && <span role="status" className="text-doubt">
                  {t(running && !progress?.discovering && progress?.pending_remaining_seconds != null
                    ? "ui.events.dates.unresolved" : "ui.events.dates.unresolved_stopped",
                  { count: unresolved, seconds: progress?.pending_remaining_seconds })}</span>}
                {progress?.discovery_incomplete && <span role="status" className="text-doubt">
                  {t(status === "CANCELLED" ? "ui.events.dates.discovery_stopped" : "ui.events.dates.discovery_partial")}</span>}
                {!progress?.discovering && missingFiscal > 0 && <span role="status" className="text-muted-foreground">
                  {t("ui.events.dates.missing_fiscal", { count: missingFiscal })}</span>}
                <Button size="control" disabled={busy || !canAnalyze} onClick={analyze}>{t("ui.analysis.form.run")}</Button>
              </>
            )}
          </div>
        </div>
      </LargeView>
    </section>
  );
}
