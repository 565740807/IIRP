import { useTranslation } from "react-i18next";
import { tm } from "@/i18n";
import { directionClass, formatDay, formatSignedRatio } from "@/lib/format";
import type { TickerPrices } from "@/lib/windows";
import { cn } from "@/lib/utils";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { ProvisionalTag } from "@/components/analysis/TodayLine";

type Change = { value?: string | null; start_date?: string | null; end_date?: string | null; status: string };
type Prices = Pick<TickerPrices, "status"> & { reason?: string | null };

/**
 * One before- or after-n change: signed and colored (up or down color);
 * empty with the expected date when that session has not come yet, "intraday"
 * before today's close, a quiet dash while prices are being fetched.
 */
export function WindowCell({
  change,
  ticker,
  side,
  n,
  className,
  basis = "trade",
  compact = false,
}: {
  change: Change | null | undefined;
  ticker: Prices | undefined;
  side: "before" | "after";
  n: number;
  className?: string;
  /** The day the window starts from: the trade date, or the day the trade was published. */
  basis?: "trade" | "published";
  /** A narrow column: the provisional mark is an icon, its word in the tooltip. */
  compact?: boolean;
}) {
  const { t } = useTranslation();
  const range = change?.start_date && change?.end_date
    ? t("ui.window.range", { start: formatDay(change.start_date), end: formatDay(change.end_date) })
    : "";
  const base = cn("inline-flex justify-end tabular-nums", className);
  // A provisional value ends on today's unfinished session: the same number with a neutral mark.
  if (change?.status === "available" || change?.status === "provisional")
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          <span className={cn(base, "cursor-default items-center font-medium")}>
            <span className={directionClass(change.value)}>{formatSignedRatio(change.value)}</span>
            {change.status === "provisional" && <ProvisionalTag compact={compact} />}
          </span>
        </TooltipTrigger>
        <TooltipContent className="max-w-xs">
          {t(basis === "published" ? `ui.window.published_${side}_tip` : `ui.window.${side}_tip`,
            { n, range })}
          {change.status === "provisional" && (
            <span className="block">{t("ui.today.tag")} · {t("ui.today.tag_tip")}</span>
          )}
        </TooltipContent>
      </Tooltip>
    );
  // Prices still on their way: a quiet dash (the reason on hover), never a column of spinners.
  if (ticker?.status === "fetching" || (!change && ticker?.status === "not_fetched"))
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          <span className={cn(base, "cursor-default text-muted-foreground/70")} aria-label={t("ui.window.fetching")}>—</span>
        </TooltipTrigger>
        <TooltipContent>{t("ui.window.fetching")}</TooltipContent>
      </Tooltip>
    );
  const label = change?.status === "daily_update_pending" ? t("ui.window.daily_update_pending")
    : change?.status === "intraday" ? t("ui.window.intraday") : "—";
  const reason =
    change?.status === "daily_update_pending"
      ? t("ui.window.daily_update_pending")
      : change?.status === "pending"
      ? t("ui.window.pending", { day: formatDay(side === "after" ? change.end_date : change.start_date) })
      : change?.status === "intraday"
        ? t("ui.window.intraday_tip")
        : ticker?.status === "unavailable"
          ? tm(ticker.reason) || t("ui.window.unavailable")
          : change?.status === "missing"
            ? t("ui.window.missing", { range })
            : ticker?.status === "not_fetched" || change?.status === "no_prices"
              ? t("ui.window.not_fetched")
              : t("ui.window.no_ticker");
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className={cn(base, "cursor-default text-muted-foreground", (change?.status === "intraday" || change?.status === "daily_update_pending") && "text-xs font-medium text-warn")}>{label}</span>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs">{reason}</TooltipContent>
    </Tooltip>
  );
}
