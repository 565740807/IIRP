import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { formatDay, formatMoney } from "@/lib/format";
import { usePageVisible, useRefreshIntervals } from "@/lib/refresh";
import { cn } from "@/lib/utils";
import type { ListColumn } from "@/components/ui/data-list";
import { SignedValue } from "@/components/ui/signed-value";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

export type InsiderSectors = Schemas["SectorActivityOutput"];
type Totals = Schemas["SectorActivityTotals"] & { ungrouped?: number; sic_companies?: number };

/** Days of the sector tables' Insider column. */
export const INSIDER_DAYS = 30;

/** Open-market Insider totals by saved sector and industry group (local reads only), at the overview's pace. */
export function useInsiderSectors(enabled: boolean) {
  const visible = usePageVisible();
  const intervals = useRefreshIntervals();
  return useQuery({
    queryKey: ["insider-sectors", INSIDER_DAYS],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/insider/sectors", { params: { query: { days: INSIDER_DAYS } }, signal })),
    enabled,
    refetchInterval: enabled && visible ? intervals.overview_poll_seconds * 1000 : false,
  });
}

/** The net amount a row sorts by; rows without any trade sort last. */
export function insiderNet(totals: Totals | undefined) {
  return totals && totals.companies > 0 && totals.net_amount != null ? Number(totals.net_amount) : undefined;
}

type NetProps = { totals: Totals | undefined; data: InsiderSectors | undefined; group?: { sector: string } };

/**
 * What a net amount is made of: its days, both sides, how many companies, how many of them are
 * placed by their SIC code, and the companies left out. ``group``: only companies with a GICS
 * sub-industry count.
 */
export function InsiderNetFacts({ totals, data, group }: NetProps & { data: InsiderSectors }) {
  const { t } = useTranslation();
  const approximated = totals?.sic_companies ?? 0;
  const ungrouped = group ? data.sectors.find((item) => item.id === group.sector)?.ungrouped ?? 0 : 0;
  return <>
    <p className="font-medium">{t("ui.sectors.insider_window", { start: formatDay(data.start_date), end: formatDay(data.end_date) })}</p>
    {totals && totals.companies > 0 ? <>
      {totals.buy_companies > 0 && <p className="tabular-nums">{t("ui.sectors.insider_buy", { amount: formatMoney(totals.buy_amount, { trimZeros: true }), count: totals.buy_companies })}</p>}
      {totals.sell_companies > 0 && <p className="tabular-nums">{t("ui.sectors.insider_sell", { amount: formatMoney(totals.sell_amount, { trimZeros: true }), count: totals.sell_companies })}</p>}
      <p>{t("ui.sectors.insider_companies", { count: totals.companies })}</p>
      {approximated > 0 && <p>{t("ui.overview.stats.sic_mark")} {t("ui.overview.stats.sic_part", { count: approximated })}</p>}
    </> : <p>{t("ui.sectors.insider_none")}</p>}
    {totals && totals.missing_price_rows > 0 && <p>* {t("ui.overview.partial_amount")}</p>}
    {totals && totals.price_mismatch_rows > 0 && <p>{t("ui.overview.mismatch_excluded", { count: totals.price_mismatch_rows })}</p>}
    {ungrouped > 0 && <p>{t("ui.sectors.insider_ungrouped", { count: ungrouped })}</p>}
    {data.unclassified.companies > 0 && <p>{t("ui.sectors.insider_unclassified", { count: data.unclassified.companies })}</p>}
  </>;
}

/** Net open-market purchases minus sales, "*" when a price is missing, "≈" when some companies are
 * placed in the sector by their SIC code. */
export function InsiderNetValue({ totals, className }: { totals: Totals | undefined; className?: string }) {
  const { t } = useTranslation();
  const approximated = totals?.sic_companies ?? 0;
  return (
    <span data-insider-net className={cn("whitespace-nowrap", className)}>
      <SignedValue as="money" value={insiderNet(totals)} />
      {totals && totals.missing_price_rows > 0 && <span className="text-warn">*</span>}
      {approximated > 0 && <span className="ml-0.5 text-muted-foreground" data-insider-sic={approximated}>
        {t("ui.overview.stats.sic_mark")}</span>}
    </span>
  );
}

export function InsiderNetCell({ totals, data, group }: NetProps) {
  if (!data) return <span className="text-muted-foreground">—</span>;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="inline-block cursor-default"><InsiderNetValue totals={totals} /></span>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs flex-col items-start gap-1">
        <InsiderNetFacts totals={totals} data={data} group={group} />
      </TooltipContent>
    </Tooltip>
  );
}

/** The last column of both lists. */
export function insiderColumn<T>(t: TFunction, data: InsiderSectors | undefined,
  of: (row: T) => { totals: Totals | undefined; group?: { sector: string } } | null): ListColumn<T> {
  return {
    id: "insider", min: 144, numeric: true, priority: 1,
    head: t("ui.sectors.column.insider", { count: INSIDER_DAYS }),
    info: t("ui.sectors.insider_rule", { count: INSIDER_DAYS }),
    sort: (row) => insiderNet(of(row)?.totals) ?? null,
    cell: (row) => {
      const found = of(row);
      return found && <InsiderNetCell {...found} data={data} />;
    },
  };
}
