import { useTranslation } from "react-i18next";
import { locale } from "@/i18n";
import type { Schemas } from "@/lib/api-client";
import { formatDay, formatEt, formatLocal } from "@/lib/format";
import type { SectorPerformance } from "@/lib/sectors";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

type NdxItem = Schemas["NdxSectorItem"];
type TodayPeriods = Pick<SectorPerformance["items"][number]["periods"], "today">;
type TodayData = { items: readonly { periods?: TodayPeriods | null }[] };

/** "Intraday · updated 10:31 AM ET" or "Oct 9 close vs Oct 8 close". */
export function TodayBasis({ data }: { data: TodayData }) {
  const { t } = useTranslation();
  const today = data.items.map((item) => item.periods?.today).find((change) => change?.value != null);
  if (!today) return <span>{t("ui.sectors.waiting")}</span>;
  if (today.mode === "intraday") {
    const time = data.items.map((item) => item.periods?.today.as_of).filter(Boolean).sort().at(-1);
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          <span className="inline-flex cursor-default items-center gap-1.5">
            <span className="size-1.5 rounded-full bg-ok" aria-hidden />
            {t("ui.sectors.intraday", { time: formatEt(time, { date: false }) })}
          </span>
        </TooltipTrigger>
        <TooltipContent>{t("ui.sectors.intraday_rule", { day: formatDay(today.start_date) })} · {t("ui.time.local", { time: formatLocal(time) })}</TooltipContent>
      </Tooltip>
    );
  }
  return <span>{t("ui.sectors.closed_basis", { end: formatDay(today.end_date), start: formatDay(today.start_date) })}</span>;
}

/** How a Nasdaq-100 sector's change is estimated: its members with a quote, the largest
 * contributions and when it was last updated. */
export function NdxDetails({ item }: { item: NdxItem }) {
  const { t } = useTranslation();
  return <div className="max-w-80 space-y-1" data-ndx-details>
    <p>{t("ui.sectors.ndx_estimate")}</p>
    <p>{t("ui.sectors.ndx_coverage", { count: item.member_count, quoted: item.quoted_count })}</p>
    <p>{t("ui.sectors.ndx_fallback", { count: item.missing_shares_count, used: item.fallback_count })}</p>
    <p>{t("ui.sectors.ndx_contributors")}</p>
    {item.contributors.map(row => <p key={row.symbol} className="tabular-nums">
      {row.symbol} · {new Intl.NumberFormat(locale(), { style: "percent", maximumFractionDigits: 2,
        signDisplay: "exceptZero" }).format(Number(row.contribution))}
    </p>)}
    <p>{item.updated_at
      ? t("ui.sectors.ndx_updated", { time: formatEt(item.updated_at) })
      : t("ui.sectors.waiting")}</p>
    {item.today.delayed && <p>{t("ui.sectors.ndx_delayed")}</p>}
  </div>;
}
