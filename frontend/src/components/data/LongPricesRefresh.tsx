import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { CheckCircle2, LoaderCircle, RotateCw } from "lucide-react";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { formatDay, formatEt } from "@/lib/format";
import { pollInterval, usePageVisible } from "@/lib/refresh";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ReadState } from "@/components/ui/read-state";
import { ProgressBar } from "@/components/ui/states";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

const KEY = ["long-prices-refresh"];

/** Whole minutes, at least one, for an estimate in seconds. */
const minutes = (seconds: number | null | undefined) => Math.max(1, Math.round((seconds ?? 0) / 60));

/** What an update does now, did, or would do. */
function Progress({ data }: { data: Schemas["LongRefreshState"] }) {
  const { t } = useTranslation();
  const last = formatDay(data.last_session, { year: false });
  if (data.status === "running") return (
    <div className="grid gap-1.5" role="status">
      <p className="flex items-center gap-2">
        <LoaderCircle className="size-4 shrink-0 motion-safe:animate-spin" aria-hidden />
        {t(data.origin === "daily" ? "ui.data.long_refresh.running_daily" : "ui.data.long_refresh.running",
          { done: data.done, total: data.total, minutes: minutes(data.estimate_seconds) })}
      </p>
      <ProgressBar done={data.done} total={data.total} />
    </div>
  );
  if (data.status === "done" || data.status === "partial") return (
    <p className={data.failed ? "text-warn" : undefined}>
      <CheckCircle2 className="mr-1.5 inline size-4 align-[-3px]" aria-hidden />
      {t(data.failed ? "ui.data.long_refresh.done_partial" : "ui.data.long_refresh.done",
        { day: last, time: formatEt(data.finished_at, { date: false }), failed: data.failed })}
    </p>
  );
  return <p>{data.due === 0 ? t("ui.data.long_refresh.current", { day: last })
    : t("ui.data.long_refresh.estimate", { count: data.due, minutes: minutes(data.estimate_seconds) })}</p>;
}

/**
 * The long-term daily prices: how far the series are, the
 * daily update time, and "Update daily prices now", which brings every series
 * to the latest completed session at once (estimate first, then progress). A
 * second click while an update runs only shows that update; in the US session
 * only the previous close can be saved, which the row says.
 */
export function LongPricesRefresh() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const visible = usePageVisible();
  const query = useQuery({
    queryKey: KEY,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/long-prices/refresh", { signal })),
    refetchInterval: (state) =>
      pollInterval(visible, state.state.data?.status === "running", 10_000),
  });
  const update = useMutation({
    mutationFn: () => unwrap(client.POST("/api/v1/long-prices/refresh")),
    onSuccess: (data) => queryClient.setQueryData(KEY, data),
  });
  const { data } = query;
  const running = data?.status === "running";
  const last = formatDay(data?.last_session, { year: false });
  const nothing = !running && data?.due === 0;
  return (
    <Card title={t("ui.data.long_refresh.title")} info={data && t("ui.data.long_refresh.note", { time: data.daily_time })}
      actions={data && (
        <Tooltip>
          <TooltipTrigger asChild>
            <span tabIndex={running || nothing ? 0 : -1} className="inline-flex">
              <Button size="control" variant="outline" disabled={running || nothing || update.isPending}
                onClick={() => update.mutate()} data-long-refresh-button>
                {running || update.isPending ? <LoaderCircle className="motion-safe:animate-spin" /> : <RotateCw />}
                {t("ui.data.long_refresh.button")}
              </Button>
            </span>
          </TooltipTrigger>
          <TooltipContent side="bottom" className="max-w-xs">
            {running ? t("ui.data.long_refresh.running_tip")
              : nothing ? t("ui.data.long_refresh.current_tip", { day: last, time: data.daily_time }) : t("ui.data.long_refresh.tip", { day: last })}
          </TooltipContent>
        </Tooltip>
      )}>
      <ReadState read={query}>
        {(data) => (
          <div className="grid gap-1.5 text-body" data-long-refresh={data.status}>
            <Progress data={data} />
            <p className="text-caption text-muted-foreground">
              {t("ui.data.long_refresh.summary", { count: data.symbols, day: data.complete_through ? formatDay(data.complete_through, { year: false }) : "—", time: data.daily_time })}
            </p>
            {data.session_open && (
              <p className="text-caption text-muted-foreground" data-session-open>{t("ui.data.long_refresh.session_open", { day: last })}</p>
            )}
          </div>
        )}
      </ReadState>
      {update.error && <p role="alert" className="mt-2 text-caption text-destructive">{update.error.message}</p>}
    </Card>
  );
}
