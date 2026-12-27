import { useTranslation } from "react-i18next";
import { TriangleAlert } from "lucide-react";
import { Link, useLocation } from "react-router-dom";
import { tm } from "@/i18n";
import type { FeedGroup } from "@/lib/feedStream";
import { formatCompact, formatMoney } from "@/lib/format";
import { codeKey, filedTicker, readableCase, side } from "@/lib/insider";
import type { PriceComparison } from "@/lib/insiderOverview";
import { sourceContext } from "@/lib/navigation";
import { TickerMarks } from "@/lib/tickerMarks";
import { cn } from "@/lib/utils";
import { Tag } from "@/components/ui/tag";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { TradeSide } from "@/components/ui/trade-side";
import { WatchMark } from "@/components/watchlist/Watch";
import { rowLink } from "./Filers";
import { IndexMarks } from "./IndexMarks";
import { PriceCheckNote } from "./InsiderPrice";

type TradeSummary = FeedGroup["trader_groups"][number]["summary"][number];

/**
 * A company in a row of trades: its name and code, whether it is watched, the index lists it is
 * on and the installed features' marks. The name opens its page.
 */
export function CompanyCell({ company, children }: {
  company: {
    issuer_id: string; name?: string | null; ticker?: string | null; issuer_ticker_raw?: string | null;
    indexes?: readonly string[];
  };
  children?: React.ReactNode;
}) {
  const { t } = useTranslation();
  const location = useLocation();
  const name = readableCase(company.name ?? company.ticker ?? company.issuer_id);
  const filed = filedTicker(company.ticker, company.issuer_ticker_raw);
  return (
    <span className="flex min-w-0 items-center gap-1.5">
      <Link to={`/companies/${company.issuer_id}`} state={sourceContext(location)}
        className={cn("flex min-w-0 items-baseline gap-1.5 hover:underline", rowLink)}>
        <span className="min-w-0 truncate font-semibold" title={name}>{name}</span>
        <span data-code className="relative shrink-0 text-caption text-muted-foreground tabular-nums"
          title={filed ? t("ui.ticker.filed", { raw: filed }) : undefined}>
          {company.ticker ?? company.issuer_ticker_raw ?? "—"}
        </span>
      </Link>
      {/* The marks give way to the name: those without room fall to a second line, out of sight. */}
      <span className={cn("flex h-5 max-w-[calc(100%-7rem)] shrink-0 flex-wrap content-start items-center gap-x-1.5 gap-y-2 overflow-hidden", rowLink)}>
        {children}
        <WatchMark ticker={company.ticker} />
        <IndexMarks indexes={company.indexes} />
        <TickerMarks ticker={company.ticker} compact />
      </span>
    </span>
  );
}

/** What was done: bought, sold, or SEC's words in short; other codes of the same trade as "+M F", named on hover. */
export function ActionCell({ summary, others }: { summary: TradeSummary; others: readonly TradeSummary[] }) {
  const { t } = useTranslation();
  const direction = side(summary);
  const label = direction ? t(`ui.trade_side.${direction}`) : t(codeKey(summary), { defaultValue: tm(summary.kind) });
  return (
    <span className="flex min-w-0 items-baseline gap-1">
      <TradeSide side={direction} className="min-w-0 [&>span:last-child]:truncate">
        {summary.table === "II" ? t("ui.feed.derivative", { action: label }) : label}
      </TradeSide>
      {others.length > 0 && (
        <Tooltip>
          <TooltipTrigger className={cn("shrink-0 rounded-sm bg-muted px-1 text-caption text-muted-foreground tabular-nums", rowLink)}>
            +{others.map((other) => other.code ?? "?").join("")}
          </TooltipTrigger>
          <TooltipContent className="max-w-xs">
            {t("ui.feed.also")}{" "}
            {others.map((other) => `${t(codeKey(other), { defaultValue: tm(other.kind) })}`
              + (other.shares != null ? ` ${t("ui.feed.shares", { shares: formatCompact(other.shares) })}` : ""))
              .join(" · ")}
          </TooltipContent>
        </Tooltip>
      )}
    </span>
  );
}

/**
 * The value of a filed line. The server leaves rows out of it whose price is unlike the market's
 * or worth more than the company: then the amount as filed stands there in grey, with the reason.
 */
export function AmountCell({ summary, price }: { summary: TradeSummary; price?: PriceComparison }) {
  const { t } = useTranslation();
  const suspect = price?.price_check === "mismatch" || price?.price_check === "outsized";
  const amount = suspect ? price.reported_amount ?? price.amount : price?.amount ?? summary.known_amount;
  if (amount == null || Number(amount) === 0) return <span className="text-muted-foreground">—</span>;
  // A filing that names no currency is in US dollars.
  const currency = summary.currency && summary.currency !== "USD" ? summary.currency : undefined;
  const money = (value: string, trimZeros = false) => formatMoney(value, { trimZeros, currency });
  const text = money(amount);
  if (suspect) return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span data-amount-as-filed tabIndex={0} className="inline-flex items-center gap-1 text-muted-foreground">
          <TriangleAlert className="size-3 shrink-0 text-warn" aria-hidden />{text}
        </span>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs flex-col items-start">
        <p className="font-medium tabular-nums">{t("ui.feed.suspect_amount", { amount: money(amount, true) })}</p>
        <PriceCheckNote price={price} />
        {price.reported_amount != null && price.amount != null && Number(price.amount) !== 0
          && <p>{t("ui.feed.counted_amount", { amount: money(price.amount, true) })}</p>}
      </TooltipContent>
    </Tooltip>
  );
  return (
    <span>
      {price?.amount_estimated && <span className="mr-0.5 text-caption text-muted-foreground">
        {t("ui.overview.estimated")}</span>}
      {text}
      {summary.missing_price_rows > 0 && !price?.amount_estimated && (
        <Tooltip>
          <TooltipTrigger className={cn("text-muted-foreground", rowLink)}>*</TooltipTrigger>
          <TooltipContent>{t("ui.feed.partial_amount")}</TooltipContent>
        </Tooltip>
      )}
    </span>
  );
}

/** The name of a mark that a filing was amended, or that it has just come. */
export function FiledMark({ mark }: { mark: "new" | "updated" | "amended" }) {
  const { t } = useTranslation();
  if (mark === "amended") return <Tag className="shrink-0">{t("ui.feed.amendment")}</Tag>;
  return <Tag tone="strong" className="shrink-0">{t(`ui.feed.mark.${mark}`)}</Tag>;
}
