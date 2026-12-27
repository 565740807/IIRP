import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { LoaderCircle, RotateCw } from "lucide-react";
import { locale, tm } from "@/i18n";
import { client, unwrap } from "@/lib/api-client";
import { formatEt } from "@/lib/format";
import { pollInterval, usePageVisible } from "@/lib/refresh";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ReadState } from "@/components/ui/read-state";

/** "Every Saturday 08:00 ET" in the reader's language, from the server's weekday and time. */
function weeklyTime(weekday: string, time: string) {
  const index = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"].indexOf(weekday);
  const [hour, minute] = time.split(":").map(Number);
  // 2024-01-01 was a Monday; only the weekday name and clock time are shown.
  const day = new Date(Date.UTC(2024, 0, 1 + index, hour, minute));
  return {
    weekday: new Intl.DateTimeFormat(locale(), { weekday: "long", timeZone: "UTC" }).format(day),
    time: new Intl.DateTimeFormat(locale(), { hour: "numeric", minute: "2-digit", timeZone: "UTC" }).format(day),
  };
}

/** The S&P 500 and Nasdaq-100 lists: size, last update, next weekly time, and update now. */
export function IndexLists() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const visible = usePageVisible();
  const query = useQuery({
    queryKey: ["index-constituents"],
    queryFn: () => unwrap(client.GET("/api/v1/index-constituents")),
    refetchInterval: (state) =>
      pollInterval(visible, !!state.state.data?.items.some((item) => item.running), 10_000),
  });
  const update = useMutation({
    mutationFn: () => unwrap(client.POST("/api/v1/index-constituents/refresh")),
    onSuccess: (data) => queryClient.setQueryData(["index-constituents"], data),
  });
  const { data } = query;
  const running = !!data?.items.some((item) => item.running);
  return (
    <Card title={t("ui.index_lists.title")} info={t("ui.index_lists.note")}
      note={data && t("ui.index_lists.schedule", weeklyTime(data.weekday, data.time))}
      actions={data && (
        <Button size="control" variant="outline" disabled={running || update.isPending} onClick={() => update.mutate()}>
          {running || update.isPending ? <LoaderCircle className="motion-safe:animate-spin" /> : <RotateCw />}
          {running ? t("ui.index_lists.updating") : t("ui.index_lists.update_now")}
        </Button>
      )}>
      <ReadState read={query}>
        {({ items }) => (
          <ul className="-my-2 divide-y">
            {items.map((item) => (
              <li key={item.index_name} className="flex flex-wrap items-baseline gap-x-4 gap-y-0.5 py-2 text-caption text-muted-foreground">
                <span className="text-body font-medium text-foreground">{t(`ui.index_lists.name.${item.index_name}`)}</span>
                <span className="tabular-nums">{t("ui.index_lists.members", { count: item.members })}</span>
                <span>{t("ui.index_lists.updated", { time: item.updated_at ? formatEt(item.updated_at) : t("ui.index_lists.never") })}</span>
                <span>{t("ui.index_lists.next", { time: formatEt(item.next_run_at) })}</span>
                {item.error && <span className="basis-full text-warn">{t("ui.index_lists.failed", { reason: tm(item.error) })}</span>}
              </li>
            ))}
          </ul>
        )}
      </ReadState>
      {update.error && <p role="alert" className="mt-2 text-caption text-destructive">{update.error.message}</p>}
    </Card>
  );
}
