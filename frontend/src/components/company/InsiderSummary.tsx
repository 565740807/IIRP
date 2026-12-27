import type { UseQueryResult } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { Schemas } from "@/lib/api-client";
import { formatDay, formatMoney, formatNumber } from "@/lib/format";
import { readableCase, rolesText } from "@/lib/insider";
import { cn } from "@/lib/utils";
import { StackedBar } from "@/components/ui/bars";
import { FactList } from "@/components/ui/fact-list";
import { ReadState } from "@/components/ui/read-state";
import { Skeleton } from "@/components/ui/skeleton";
import { TradeSide } from "@/components/ui/trade-side";

export type Summary = Schemas["InsiderSummaryOutput"];

/** Loading: the two amounts, the bar and the facts at the height they will have. */
const SHAPE = (
  <div data-insider-loading className="grid gap-2">
    <div className="flex justify-between gap-4">
      <Skeleton className="h-16 w-2/5" /><Skeleton className="h-16 w-2/5" />
    </div>
    <Skeleton className="h-3 w-full" />
    {Array.from({ length: 3 }, (_, index) => <Skeleton key={index} className="h-8 w-full" />)}
  </div>
);

/**
 * A counted amount with its marks: "Est." when part of it was priced from the trade
 * day's bar, "*" when trades without any price were left out.
 */
export function Amount({ amount, estimated, missing }: {
  amount: string | null | undefined;
  estimated: boolean;
  missing: number;
}) {
  const { t } = useTranslation();
  return <>
    {estimated && <span title={t("ui.overview.estimate_method")}
      className="mr-0.5 text-caption font-normal text-muted-foreground">
      {t("ui.overview.estimated")}</span>}
    {formatMoney(amount, { trimZeros: true })}
    {missing > 0 && <span title={t("ui.overview.partial_amount")} className="text-warn">*</span>}
  </>;
}

/** A side's counted amount: none traded is 0, traded without any known price "—". */
function sideAmount(side: Summary["sell"]) {
  return side.trades
    ? <Amount amount={side.amount} estimated={side.estimated}
      missing={side.missing_price_rows} />
    : formatNumber(0, 0);
}

/** The sentence for six months without a purchase or sale, or before any fetch. */
export function emptyText(status: string | null | undefined) {
  return status === "NOT_FETCHED" ? "ui.entity.empty_not_fetched"
    : "ui.entity.overview.recent_empty";
}

/** One side: its amount and how many people it is of. */
function Side({ kind, side }: { kind: "sell" | "buy"; side: Summary["sell"] }) {
  const { t } = useTranslation();
  return (
    <div data-insider-tile={kind} className={cn("min-w-0", kind === "sell" && "text-right")}>
      <TradeSide side={side.trades ? kind : null} className="text-table">
        {t(`ui.entity.overview.${kind}`)}</TradeSide>
      <p className={cn("text-figure font-semibold tabular-nums",
        side.trades > 0 && (kind === "buy" ? "text-up" : "text-down"))}>{sideAmount(side)}</p>
      <p className="text-caption text-muted-foreground">
        {t("ui.entity.overview.people", { count: side.people })}</p>
    </div>
  );
}

/**
 * Six months of open-market purchases and sales: bought and sold with the people on each side,
 * then the trade days, the 10b5-1 share of the amount and the top seller. The server counts
 * everything (insider-summary); trades left out of the amounts, without a price or with one that
 * fails the check, are named in a line each. Without trades it says why in the words of the
 * trades' block, so it waits for the company's fetch status (``undefined`` while that loads).
 */
export function InsiderSummary({ read, status }: {
  read: UseQueryResult<Summary, Error>; status: string | null | undefined;
}) {
  const { t } = useTranslation();
  return (
    <ReadState read={read} skeleton={SHAPE} pending={!!read.data && !read.data.trades && status === undefined}
      empty={(data) => !data.trades && { title: t(emptyText(status)) }}>
      {(data) => <>
        <div className="flex justify-between gap-4">
          <Side kind="buy" side={data.buy} />
          <Side kind="sell" side={data.sell} />
        </div>
        <StackedBar className="mt-2 mb-1.5" label={t("ui.entity.overview.balance")} parts={[
          { key: "buy", name: t("ui.entity.overview.buy"), value: data.buy.amount, tone: "up" },
          { key: "sell", name: t("ui.entity.overview.sell"), value: data.sell.amount, tone: "down" },
        ]} />
        <FactList facts={[
          { key: "days", label: t("ui.entity.overview.trade_days"), value: <>
            {data.trade_days} <span className="text-muted-foreground">· {t("ui.entity.overview.latest",
              { day: formatDay(data.last_date, { numeric: true, recent: true }) })}</span></> },
          { key: "plan", label: <span title={t("ui.trades.plan_tip")}>{t("ui.trades.plan")}</span>, value: <>
            {data.plan_share == null ? "—" : `${formatNumber(data.plan_share, 1)}%`}{" "}
            <span className="text-muted-foreground">{t("ui.entity.overview.by_amount")}</span></> },
          ...data.top_seller ? [{ key: "top", label: t("ui.entity.overview.top_seller"),
            value: <TopSeller seller={data.top_seller} /> }] : [],
        ]} />
        {data.missing_price_rows > 0 && (
          <p data-insider-missing className="mt-1 text-caption text-warn" title={t("ui.overview.partial_amount")}>
            {t("ui.entity.overview.missing_price", { count: data.missing_price_rows })}
          </p>
        )}
        {data.price_mismatch_rows > 0 && (
          <p data-insider-mismatch className="mt-1 text-caption text-warn">
            {t("ui.overview.mismatch_excluded", { count: data.price_mismatch_rows })}
          </p>
        )}
      </>}
    </ReadState>
  );
}

/** The insider who sold the most, by counted amount, with role, amount and trades. */
function TopSeller({ seller }: { seller: NonNullable<Summary["top_seller"]> }) {
  const { t } = useTranslation();
  const role = rolesText(seller);
  return (
    <span data-top-seller>
      <span data-top-seller-name>{readableCase(seller.name)}</span>
      {role && <span data-top-seller-role className="text-muted-foreground"> · {role}</span>}
      {" · "}{formatMoney(seller.amount, { trimZeros: true })}
      <span className="text-muted-foreground"> · {t("ui.entity.overview.trades", { count: seller.trades })}</span>
    </span>
  );
}
