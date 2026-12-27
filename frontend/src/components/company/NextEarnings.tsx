import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { locale } from "@/i18n";
import { client, unwrap } from "@/lib/api-client";
import { isGuest } from "@/lib/access";
import { formatDay, formatEt } from "@/lib/format";
import { todayEt } from "@/lib/insiderPrefs";
import { cn } from "@/lib/utils";
import { Skeleton } from "@/components/ui/skeleton";
import { dateFormat } from "@/lib/intl";

const DAY_MS = 86_400_000;

/** A stock's next known earnings (the first code of a company listed under several). */
export function useNextEarnings(ticker: string | null | undefined) {
  const symbol = ticker?.split(",")[0].trim() || null;
  return useQuery({
    enabled: !!symbol && !isGuest(),
    queryKey: ["next-earnings", symbol],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/market/{symbol}/next-earnings",
      { params: { path: { symbol: symbol! } }, signal })),
    staleTime: 5 * 60_000,
  });
}

/**
 * The overview's next earnings on one line: the day and, once confirmed, the time (US Eastern;
 * the session on hover), whether it is confirmed or expected, and how many days ahead; the same
 * date as the side panel's earnings mark and the coming events. The hint without one (and for a guest, who does not see
 * the owner's dates); a placeholder while the company or the date is read.
 */
export function NextEarnings({ ticker, none, wrap = false }: {
  ticker: string | null | undefined; none: string; wrap?: boolean;
}) {
  const { t } = useTranslation();
  const read = useNextEarnings(ticker);
  // The hint and the date are one line each, as the wait is, so the cards below keep their place.
  const hint = <p className="text-table text-muted-foreground" data-next-earnings="none">{none}</p>;
  if (ticker === undefined || (read.isPending && read.fetchStatus !== "idle")) return <Skeleton className="h-5 w-48" />;
  const found = read.data;
  if (!found && read.error)
    return <p className="truncate text-table text-muted-foreground" title={read.error.message} data-next-earnings="failed">{read.error.message}</p>;
  if (!found?.day) return hint;
  const ahead = Math.round((Date.parse(`${found.day}T00:00:00Z`) - Date.parse(`${todayEt()}T00:00:00Z`)) / DAY_MS);
  const weekday = dateFormat(locale(), { weekday: "short", timeZone: "UTC" })
    .format(new Date(`${found.day}T00:00:00Z`));
  const status = found.expected ? "expected" : "confirmed";
  const session = found.session ? t(`ui.entity.overview.earnings_session.${found.session}`) : null;
  const days = ahead <= 0 ? t("ui.entity.overview.earnings_today") : ahead === 1 ? t("ui.entity.overview.earnings_tomorrow")
    : t("ui.entity.overview.earnings_days", { count: ahead });
  // One line: the day, the time (its session on hover; the time says it), the mark, how far ahead.
  // ``wrap``: in a narrow card the line wraps between its parts instead of cutting them.
  return <p className={cn("flex min-w-0 items-baseline gap-x-2 text-body [&>*]:whitespace-nowrap",
    wrap ? "flex-wrap" : "overflow-hidden whitespace-nowrap")}
    title={[session, t("ui.entity.overview.earnings_info")].filter(Boolean).join(" · ")}
    data-next-earnings={status} data-day={found.day}>
    <span className="font-medium tabular-nums">{formatDay(found.day)} {weekday}</span>
    {found.at && <span className="tabular-nums" data-next-earnings-time>{formatEt(found.at, { date: false })}</span>}
    <span className="rounded-sm bg-muted px-1.5 text-caption text-muted-foreground">{t(`ui.entity.overview.earnings_${status}`)}</span>
    <span className="text-caption text-muted-foreground">{days}</span>
  </p>;
}
