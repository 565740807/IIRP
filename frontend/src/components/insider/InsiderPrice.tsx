import { createContext, useContext } from "react";
import { useTranslation } from "react-i18next";
import { Globe, TriangleAlert } from "lucide-react";
import { formatCompact, formatDay, formatNumber, formatPrice, formatSignedPercent, directionClass } from "@/lib/format";
import type { PriceComparison } from "@/lib/insiderOverview";
import { cn } from "@/lib/utils";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

/** Ratio from which the backend marks a reported price as a mismatch; it comes with each response. */
export const MismatchRatio = createContext<string | null>(null);

/**
 * The backend's check of a price against the market: mismatch, an amount above the company's
 * market cap, or not yet checked. Compact rows show the first two as an icon only; the tooltip
 * carries the words.
 */
function PriceCheckTag({ price, compact = false }: { price?: PriceComparison | null; compact?: boolean }) {
  const { t } = useTranslation();
  if (price?.price == null) return null;
  if (price.price_check === "mismatch" || price.price_check === "outsized") {
    const label = t(`ui.overview.price_check.${price.price_check}`, { ratio: formatCompact(price.mismatch_ratio) });
    if (compact) return <TriangleAlert className="size-3 shrink-0 self-center text-warn" aria-label={label}/>;
    return <span className="mr-1 rounded bg-secondary px-1 text-xs text-warn">{label}</span>;
  }
  if (price.price_check === "unchecked" && !compact) {
    return <span className="mr-1 text-xs text-muted-foreground">
      {t("ui.overview.price_check.unchecked")}
    </span>;
  }
  return null;
}

export function PriceCheckNote({ price }: { price?: PriceComparison | null }) {
  const { t } = useTranslation();
  const limit = useContext(MismatchRatio);
  // Missing and $0 prices (option exercises, awards) have nothing to check.
  if (price?.price == null || price.price_check === "not_applicable") return null;
  const ratio = formatCompact(price.mismatch_ratio);
  return <>
    {price.price_check === "mismatch" && <p>{t("ui.overview.price_check.mismatch_rule", { ratio })}</p>}
    {price.price_check === "outsized" && <p>{t("ui.overview.price_check.outsized_rule", { ratio })}</p>}
    {price.price_check === "unchecked" && <p>{t("ui.overview.price_check.unchecked_rule")}</p>}
    {limit != null && <p className="opacity-75">{t("ui.overview.price_check.rule", { ratio: formatCompact(limit) })}</p>}
  </>;
}

/**
 * A trade's price with its market check. Compact (feed rows) keeps to its
 * column: a smaller font for long numbers, then truncation, full text on hover.
 */
export function TradePrice({ price, average = false, compact = false }: { price?: PriceComparison | null; average?: boolean; compact?: boolean }) {
  const { t } = useTranslation();
  const range = price?.range_low != null && price.range_high != null;
  const rangeKey = price?.estimated ? "ui.overview.day_range" : "ui.overview.weighted_range";
  const text = formatPrice(price?.price);
  return <Tooltip>
    <TooltipTrigger asChild>
      {compact
        ? <span className="flex min-w-0 cursor-default items-baseline justify-end gap-0.5 whitespace-nowrap tabular-nums">
          <PriceCheckTag price={price} compact/>
          <span className="min-w-0 truncate">{text}</span>
        </span>
        : <span className="cursor-default whitespace-nowrap tabular-nums">
          <PriceCheckTag price={price}/>
          {price?.estimated && <span className="mr-1 text-xs text-muted-foreground">{t("ui.overview.estimated")}</span>}
          {text}
        </span>}
    </TooltipTrigger>
    <TooltipContent className="max-w-xs flex-col items-start">
      {compact && price?.price != null && <p className="font-medium tabular-nums">{text}</p>}
      {average && <p>{t("ui.overview.average_method")}</p>}
      <p>{t(price?.estimated ? "ui.overview.estimate_method" : "ui.overview.reported_price")}</p>
      {range && <p>{t(rangeKey, { low: formatPrice(price.range_low), high: formatPrice(price.range_high) })}</p>}
      <PriceCheckNote price={price}/>
    </TooltipContent>
  </Tooltip>;
}

/**
 * The current price and its change from the trade price; ``relation`` adds the higher / near / lower tag.
 * ``narrow`` (fixed-width table columns) shows the foreign-listing note as an icon; its hover explains it.
 */
export function CurrentPrice({ price, compact = false, relation = true, narrow = false }: { price?: PriceComparison | null; compact?: boolean; relation?: boolean; narrow?: boolean }) {
  const { t } = useTranslation();
  const suspect = price?.price_check === "mismatch" || price?.price_check === "outsized";
  return <Tooltip>
    <TooltipTrigger asChild>
      <span data-current-price className={cn("inline-flex cursor-default items-baseline justify-end gap-1 whitespace-nowrap tabular-nums")}>
        <span>{formatPrice(price?.current_price)}</span>
        {/* A suspect reported price makes the comparison meaningless. */}
        {!suspect && price?.change_percent != null && <span className={directionClass(price.change_percent)}>{formatSignedPercent(price.change_percent)}</span>}
        {!suspect && relation && price?.relation && <span className="rounded bg-secondary px-1 text-xs text-muted-foreground">{t(`ui.overview.relation.${price.relation}`)}</span>}
        {price?.foreign_listing && (compact || narrow
          ? <Globe className="size-3 shrink-0 self-center text-warn" aria-label={t("ui.overview.foreign_note")}/>
          : <span className="rounded border border-warn/40 px-1 text-xs text-warn">{t("ui.overview.foreign_tag")}</span>)}
      </span>
    </TooltipTrigger>
    <TooltipContent className="max-w-xs flex-col items-start">
      {price?.foreign_listing && <p className="font-medium">{t("ui.overview.foreign_note")}</p>}
      <p>{t(suspect ? "ui.overview.comparison_suspect" : "ui.overview.comparison_rule")}</p>
      {price?.estimated && <p>{t("ui.overview.comparison_estimated")}</p>}
      {price?.quote_status && <p>{t(`ui.overview.quote_status.${price.quote_status}`, { day: formatDay(price.quote_date) })}</p>}
    </TooltipContent>
  </Tooltip>;
}

/** A price and the company it is of. */
export type CompanyQuote = { company: string; price: PriceComparison };

/** The feed's prices with their companies: each price's key starts with its filing's revision. */
export function feedQuotes(items: Readonly<Record<string, PriceComparison>> | undefined,
  groups: readonly { revision_id: string; issuer_id: string }[] | undefined): CompanyQuote[] {
  const companies = new Map(groups?.map((group) => [group.revision_id, group.issuer_id]));
  return Object.entries(items ?? {}).map(([key, price]) => {
    const revision = key.split(":")[0];
    return { company: companies.get(revision) ?? revision, price };
  });
}

/** Saved close dates stay visible without doubling the height of each trade row. A company
 * may come with several prices; beyond two delayed dates the companies are counted instead. */
export function CurrentQuoteStatus({ quotes }: { quotes: readonly CompanyQuote[] }) {
  const { t } = useTranslation();
  const of = (status: PriceComparison["quote_status"]) =>
    quotes.filter(({ price }) => price.quote_status === status && price.quote_date);
  const days = (rows: readonly CompanyQuote[]) =>
    [...new Set(rows.map(({ price }) => price.quote_date!))].sort().map((day) => formatDay(day));
  const closed = days(of("closed"));
  const late = of("delayed");
  const delayed = days(late);
  return <>
    {closed.length > 0 && <span className="text-xs text-muted-foreground">{t("ui.overview.quote_status.closed", { day: closed.join(" · ") })}</span>}
    {delayed.length > 2 ? <Tooltip>
      <TooltipTrigger asChild><span data-quotes-delayed className="cursor-default text-xs text-warn">
        {t("ui.overview.quote_status.delayed_many", { n: formatNumber(new Set(late.map(({ company }) => company)).size, 0), day: delayed[0] })}</span></TooltipTrigger>
      <TooltipContent className="max-w-xs">{t("ui.overview.quote_status.delayed", { day: delayed.join(" · ") })}</TooltipContent>
    </Tooltip>
      : delayed.length > 0 && <span data-quotes-delayed className="text-xs text-warn">{t("ui.overview.quote_status.delayed", { day: delayed.join(" · ") })}</span>}
  </>;
}
