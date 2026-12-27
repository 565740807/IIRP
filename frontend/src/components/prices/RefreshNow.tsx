import { useTranslation } from "react-i18next";
import { useMaySave } from "@/lib/access";
import type { QueryKey } from "@tanstack/react-query";
import { LoaderCircle, RotateCw, TriangleAlert } from "lucide-react";
import { tm } from "@/i18n";
import { formatDay, formatEt, formatLocal, formatNumber, formatSignedPercent } from "@/lib/format";
import { refreshRunning, usePriceRefresh, useSecondsLeft, type TodayCandle } from "@/lib/priceRefresh";
import { todayLabel } from "@/components/insider/PriceChart";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

/**
 * "Update now" at the top right of a daily chart: fetches this symbol's latest
 * daily bars (only the sessions still missing) and its quote at once, then the
 * chart and prices read them again. Beside it: "Updated HH:MM", the step while
 * it runs, or why it did not finish. One request per symbol per cooldown; while
 * cooling down the button is disabled and its tooltip says how long to wait. Each symbol
 * has its own: a request for the last one, its answer and its error stay with it.
 */
export function RefreshNow(props: RefreshNowProps) {
  return <SymbolRefresh key={props.symbol} {...props} />;
}

type RefreshNowProps = {
  symbol: string | null | undefined;
  start?: string | null;
  reads?: QueryKey[];
  className?: string;
};

function SymbolRefresh({ symbol, start, reads, className }: RefreshNowProps) {
  const { t } = useTranslation();
  const { state, request } = usePriceRefresh(symbol, { start, reads });
  const wait = useSecondsLeft(state?.cooldown_until);
  // A guest without an identity sees the state only: the server refuses them a request.
  const maySave = useMaySave();
  if (!symbol) return null;
  const running = refreshRunning(state?.status) || request.isPending;
  const cooling = !running && wait > 0;
  const tip = cooling ? t("ui.price_refresh.cooldown", { seconds: wait })
    : running ? t("ui.price_refresh.running_tip")
    : t("ui.price_refresh.tip", { minutes: Math.round((state?.cooldown_seconds ?? 120) / 60) });
  const finished = state?.finished_at && ["done", "partial", "failed"].includes(state.status) ? state.finished_at : null;
  return (
    <span className={cn("inline-flex min-w-0 items-center gap-2 text-xs text-muted-foreground", className)} data-refresh-now={symbol}>
      {running ? (
        <span className="inline-flex items-center gap-1.5 whitespace-nowrap" role="status" data-refresh-state="running">
          <LoaderCircle className="size-3.5 motion-safe:animate-spin" />
          {state?.status === "running" && state.step
            ? t(`ui.price_refresh.step.${state.step}`, { done: Math.min(state.done + 1, state.total), total: state.total })
            : t("ui.price_refresh.queued")}
        </span>
      ) : state?.status === "failed" || state?.status === "partial" ? (
        <span className="inline-flex min-w-0 items-center gap-1 text-warn" data-refresh-state="failed" title={tm(state.reason) || undefined}>
          <TriangleAlert className="size-3.5 shrink-0" />
          <span className="truncate">{t("ui.price_refresh.failed", { reason: tm(state.reason) || t("ui.price_refresh.no_reason") })}</span>
        </span>
      ) : finished ? (
        <span className="whitespace-nowrap" data-refresh-state="done"
          title={[t("ui.time.local", { time: formatLocal(finished) }),
            state?.bars === "current" && state.complete_through ? t("ui.price_refresh.bars_current", { day: formatDay(state.complete_through, { year: false }) }) : null,
          ].filter(Boolean).join(" · ")}>
          {t("ui.price_refresh.updated", { time: formatEt(finished, { date: false }) })}
        </span>
      ) : null}
      {maySave && <Tooltip>
        <TooltipTrigger asChild>
          {/* A disabled button gets no pointer events; the wrapper keeps the tooltip. */}
          <span tabIndex={cooling ? 0 : -1} className="inline-flex">
            <Button type="button" size="control" variant="outline" disabled={running || cooling} onClick={() => request.mutate()}
              aria-label={t("ui.price_refresh.button")} data-refresh-button>
              <RotateCw className={cn(running && "motion-safe:animate-spin")} />
              {t("ui.price_refresh.button")}
            </Button>
          </span>
        </TooltipTrigger>
        <TooltipContent side="bottom" className="max-w-xs">{tip}</TooltipContent>
      </Tooltip>}
      {request.error && <span className="text-destructive">{request.error.message}</span>}
    </span>
  );
}

/**
 * The legend entry of the provisional candle with its latest price and change,
 * shown only while the chart draws it (newer than the chart's last saved bar).
 */
export function TodayLegend({ today, last, className }: { today: TodayCandle | null | undefined; last: string | null | undefined; className?: string }) {
  const { t } = useTranslation();
  if (!today || (last && today.date <= last)) return null;
  const change = today.change_percent;
  return (
    <span className={cn("inline-flex items-center gap-1.5 whitespace-nowrap", className)} data-today-legend={today.state}
      title={todayLabel(today, t).replace("<br/>", " · ")}>
      <span className="inline-block h-3 w-2 rounded-[2px] border border-dashed border-foreground/60 bg-foreground/10" aria-hidden />
      {today.state === "intraday"
        ? t("ui.price_refresh.legend.intraday", { time: formatEt(today.quoted_at ?? today.fetched_at, { date: false }) })
        : t("ui.price_refresh.legend.closing", { day: formatDay(today.date, { year: false }) })}
      <span className="tabular-nums text-foreground">{formatNumber(today.close, 2)}</span>
      {change != null && <span className={cn("tabular-nums", change > 0 ? "text-up" : change < 0 ? "text-down" : "")}>{formatSignedPercent(change)}</span>}
    </span>
  );
}
