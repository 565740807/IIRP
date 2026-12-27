import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { client, unwrap } from "@/lib/api-client";
import { formatEt, formatNumber } from "@/lib/format";
import { usePageVisible } from "@/lib/refresh";
import { Card } from "@/components/ui/card";
import { FactList } from "@/components/ui/fact-list";
import { ReadState } from "@/components/ui/read-state";

/**
 * The optional Tiingo source of Settings & data: off without a personal token (with the series
 * still holding its bars, if any); with one, this month's codes, today's and the last hour's
 * requests against the free plan's limits, and how many series hold its bars (and how many
 * bars in all), how many former members' saved bars need none, how many it has no usable
 * history for, and how many are still to check. Read only; the worker's idle round asks.
 */
export function TiingoSource() {
  const { t } = useTranslation();
  const visible = usePageVisible();
  const query = useQuery({
    queryKey: ["tiingo-source"],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/long-prices/tiingo", { signal })),
    refetchInterval: visible ? 60_000 : false,
  });
  const used = (count: number, limit: number) =>
    t("ui.data.tiingo.used", { count: formatNumber(count, 0), limit: formatNumber(limit, 0) });
  return (
    <Card title={t("ui.data.tiingo.title")} info={t("ui.data.tiingo.note")}>
      <ReadState read={query}>
        {(data) => <div data-tiingo className="text-table text-muted-foreground">
          {!data.enabled ? <>
            <p>{t("ui.data.tiingo.off")}</p>
            {data.saved > 0 && <p>{t("ui.data.tiingo.kept", {
              saved: formatNumber(data.saved, 0), records: formatNumber(data.records, 0),
            })}</p>}
          </> : <>
            <FactList facts={[
              { key: "symbols", label: t("ui.data.tiingo.symbols"), value: used(data.symbols, data.symbols_limit) },
              { key: "today", label: t("ui.data.tiingo.today"), value: used(data.requests_today, data.requests_day_limit) },
              { key: "hour", label: t("ui.data.tiingo.hour"),
                value: <span className={data.requests_hour >= data.requests_hour_limit ? "text-warn" : undefined}>
                  {used(data.requests_hour, data.requests_hour_limit)}</span> },
            ]} />
            <p className="border-t pt-1.5">
              {t("ui.data.tiingo.series", {
                saved: formatNumber(data.saved, 0), records: formatNumber(data.records, 0),
                covered: formatNumber(data.covered, 0),
                unavailable: formatNumber(data.unavailable, 0),
                unchecked: formatNumber(data.unchecked, 0),
              })}
              {data.retry_at && <> · {t("ui.data.tiingo.waiting", { time: formatEt(data.retry_at) })}</>}
            </p>
          </>}
        </div>}
      </ReadState>
    </Card>
  );
}
