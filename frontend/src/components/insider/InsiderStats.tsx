import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { Schemas } from "@/lib/api-client";
import {
  formatDay, formatDayRange, formatMoney, formatNumber,
} from "@/lib/format";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { InfoTip } from "@/components/ui/info";
import { LargeView } from "@/components/ui/large-view";
import { SignedValue } from "@/components/ui/signed-value";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { TradeSide } from "@/components/ui/trade-side";

type Stats = Schemas["OverviewStats"];
type Side = Schemas["StatsSide"];
type Part = Omit<Schemas["StatsSector"], "sic_companies"> & { sector?: string; sic_companies?: number };

function share(value: string | null | undefined) {
  return value == null ? "—" : `${formatNumber(value, 1)}%`;
}

function partName(t: (key: string) => string, part: Part, short = false) {
  if (part.sector == null) {
    return part.id === "unclassified" ? t("ui.overview.sector.unclassified")
      : t(short ? `ui.sectors.short.${part.id}` : `ui.sectors.name.${part.id}`);
  }
  if (part.id === "ungrouped") return t("ui.overview.stats.ungrouped");
  return part.id === "sic" ? t("ui.overview.stats.sic") : t(`ui.sectors.group.${part.id}`);
}

/** "≈" after a sector that includes companies placed by their SIC code; its count on hover. */
function SicMark({ part }: { part: Part }) {
  const { t } = useTranslation();
  if (!part.sic_companies) return null;
  const label = t("ui.overview.stats.sic_part", { count: part.sic_companies });
  return <span className="ml-0.5 text-muted-foreground" title={label} aria-label={label}
    data-stats-sic={part.sic_companies}>{t("ui.overview.stats.sic_mark")}</span>;
}

/** One side: amount, trades, filers, companies, then its 10b5-1 part and left-out trades. */
function SideTotals({ side, kind, plans }: { side: Side; kind: "buy" | "sell"; plans: boolean }) {
  const { t } = useTranslation();
  return <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5" data-stats-side={kind}>
    <TradeSide side={kind}>{t(`ui.overview.stats.${kind}`)}</TradeSide>
    <span className="text-block font-semibold tabular-nums" data-stats-amount>
      {side.amount_estimated && <span className="mr-1 text-caption font-normal text-muted-foreground">{t("ui.overview.estimated")}</span>}
      {formatMoney(side.amount)}
    </span>
    <span className="text-muted-foreground tabular-nums" data-stats-counts>
      {(["trades", "people", "companies"] as const)
        .map((name) => t(`ui.overview.stats.${name}`, { count: side[name] })).join(" · ")}
      {plans && side.plan_trades > 0 && <span data-stats-plans>{" · "}
        {t("ui.overview.stats.plans", { amount: formatMoney(side.plan_amount), count: side.plan_trades })}</span>}
    </span>
    {side.price_mismatch_rows > 0 && <span className="text-warn">
      † {t("ui.overview.mismatch_excluded", { count: side.price_mismatch_rows })}
    </span>}
  </div>;
}

/** The parts on one line, the largest first: what each bought and sold of the whole. Those
 * without room are out of sight; the larger view has them all. */
function PartsLine({ parts, label }: { parts: Part[]; label: string }) {
  const { t } = useTranslation();
  return <div className="flex h-[1.5em] min-w-0 flex-1 flex-wrap content-start gap-x-3 gap-y-2 overflow-hidden" data-stats-parts>
    <span className="text-muted-foreground">{label}</span>
    {parts.length === 0 && <span className="text-muted-foreground">—</span>}
    {parts.map((part) => <span key={`${part.sector}-${part.id}`} className="whitespace-nowrap tabular-nums"
      data-stats-part={part.id}>
      {partName(t, part, true)}<SicMark part={part}/>{" "}
      <TradeSide side="buy" markOnly/>{share(part.buy_share)}{" "}
      <TradeSide side="sell" markOnly/>{share(part.sell_share)}
    </span>)}
  </div>;
}

function PartRow({ part, nested }: { part: Part; nested?: boolean }) {
  const { t } = useTranslation();
  return <TableRow data-stats-row={part.id} className={nested ? "text-muted-foreground" : "font-semibold"}>
    <TableCell name className={cn(nested && "pl-6")}>{partName(t, part)}<SicMark part={part}/></TableCell>
    <TableCell numeric>{part.companies}</TableCell>
    <TableCell numeric>{formatMoney(part.buy_amount)}</TableCell>
    <TableCell numeric>{share(part.buy_share)}</TableCell>
    <TableCell numeric>{formatMoney(part.sell_amount)}</TableCell>
    <TableCell numeric>{share(part.sell_share)}</TableCell>
  </TableRow>;
}

/** Every sector with its industry groups under it. */
function PartsTable({ stats, label }: { stats: Stats; label: string }) {
  const { t } = useTranslation();
  const columns = ["sector", "companies", "buy_amount", "buy_share", "sell_amount", "sell_share"];
  return <Table label={label} ground="around">
    <TableHeader><TableRow>{columns.map((key) => <TableHead key={key} name={key === "sector"} numeric={key !== "sector"}>
      {t(`ui.overview.stats.column.${key}`)}
    </TableHead>)}</TableRow></TableHeader>
    <TableBody>{stats.sectors.map((sector) => [
      <PartRow key={sector.id} part={sector}/>,
      ...stats.groups.filter((group) => group.sector === sector.id)
        .map((group) => <PartRow key={`${sector.id}-${group.id}`} part={group} nested/>),
    ])}</TableBody>
  </Table>;
}

/** Why today's lists are empty: nothing filed yet today, or nothing that passes the filters. */
function EmptyToday({ stats }: { stats: Stats }) {
  const { t } = useTranslation();
  const filed = stats.latest_filing_day === stats.end_date;
  return <p className="text-muted-foreground" data-stats-empty-today>
    {filed ? t("ui.overview.stats.today_filtered") : t("ui.overview.stats.today_empty")}
    {!filed && stats.latest_filing_day && <span className="ml-1">{t("ui.overview.stats.latest_filing", {
      day: formatDay(stats.latest_filing_day),
    })}</span>}
  </p>;
}

/**
 * Totals of the trades the lists are drawn from, computed by the server from the same rows: each
 * side's amount, trades, filers and companies, the net amount and the sectors' shares (a chosen
 * sector's industry groups). The full table opens larger.
 */
export function InsiderStats({ stats, sector, plans }: {
  stats: Stats; sector: string; plans: boolean;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const today = stats.basis === "accepted";
  const range = today ? t("ui.overview.stats.filed_on", { day: formatDay(stats.end_date) })
    : t("ui.overview.stats.traded", { range: formatDayRange([stats.start_date, stats.end_date]) });
  const byGroup = sector !== "all" && sector !== "unclassified";
  const parts: Part[] = (byGroup ? stats.groups : stats.sectors)
    .filter((part) => part.companies > 0);
  const empty = stats.buy.trades + stats.sell.trades === 0;
  const title = t("ui.overview.stats.title");
  return <section className="min-w-0 space-y-1 text-caption" data-insider-stats aria-label={title}>
    <div className="flex min-w-0 flex-wrap items-baseline gap-x-6 gap-y-1">
      {today && empty ? <EmptyToday stats={stats}/> : <>
        <SideTotals side={stats.buy} kind="buy" plans={plans}/>
        <SideTotals side={stats.sell} kind="sell" plans={plans}/>
        <span className="whitespace-nowrap tabular-nums" data-stats-net>
          <span className="text-muted-foreground">{t("ui.overview.stats.net")}</span>{" "}
          <SignedValue as="money" value={stats.net_amount} className="text-block font-semibold"/>
        </span>
      </>}
      <span className="flex items-center gap-1.5 text-muted-foreground tabular-nums" data-stats-range>
        {range}<InfoTip side="bottom">{t("ui.overview.stats.rule")}</InfoTip>
      </span>
    </div>
    {!(today && empty) && <div className="flex min-w-0 items-center gap-3">
      <PartsLine parts={parts} label={t(byGroup ? "ui.overview.stats.groups" : "ui.overview.stats.sectors")}/>
      <Button variant="link" size="control" onClick={() => setOpen(true)} data-stats-open className="-my-1.5 px-0 text-caption">
        {t("ui.overview.stats.all_sectors")}
      </Button>
    </div>}
    <LargeView open={open} onOpenChange={setOpen} title={title}>
      <div data-stats-focus className="space-y-3">
        <p className="text-table text-muted-foreground">{range}</p>
        <PartsTable stats={stats} label={title}/>
        {stats.sectors.some((part) => part.sic_companies > 0) &&
          <p className="text-caption text-muted-foreground" data-stats-sic-note>{t("ui.overview.stats.sic_note")}</p>}
      </div>
    </LargeView>
  </section>;
}
