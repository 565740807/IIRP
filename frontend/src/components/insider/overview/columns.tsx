import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import type { Schemas } from "@/lib/api-client";
import { formatDay, formatDayRange, formatMoney, formatSignedPercent } from "@/lib/format";
import type { CompanyOverview, OverviewTrade } from "@/lib/insiderOverview";
import type { ListColumn } from "@/components/ui/data-list";
import { SignedValue } from "@/components/ui/signed-value";
import { MarketCap } from "@/components/size/SizeFilters";
import { Filers } from "../Filers";
import { CurrentPrice, TradePrice } from "../InsiderPrice";
import { RoutineMark } from "../RoutineMark";
import { SplitMark } from "../SplitMark";
import { CompanyCell } from "../TradeCells";
import type { Tab } from "./filters";

/** A row of the overview: a trade, or what a company's insiders did. */
export type OverviewRow = (CompanyOverview | OverviewTrade) & { key: string };
export const isTrade = (row: CompanyOverview | OverviewTrade): row is OverviewTrade => "owners" in row;
export type Side = "buy" | "sell";
/** The side a tab lists; the companies' tab lists both. */
export const tabSide = (tab: Tab): Side | null =>
  tab === "companies" ? null : tab === "cluster_sales" || tab === "large_sales" ? "sell" : "buy";

function Amount({ amount, estimated, signed = false }: { amount?: string | null; estimated?: boolean; signed?: boolean }) {
  const { t } = useTranslation();
  return <>
    {estimated && <span className="mr-1 text-caption text-muted-foreground">{t("ui.overview.estimated")}</span>}
    {signed ? <SignedValue as="money" value={amount} /> : formatMoney(amount)}
  </>;
}

/** After an amount: trades without a price, and trades left out for a suspect price. */
function AmountNotes({ row }: { row: CompanyOverview }) {
  const { t } = useTranslation();
  return <>
    {row.missing_price_rows > 0 && <span title={t("ui.overview.partial_amount")} className="ml-0.5 text-warn">*</span>}
    {row.price_mismatch_rows > 0 && <span className="ml-0.5 text-warn"
      title={t("ui.overview.mismatch_excluded", { count: row.price_mismatch_rows })}>†</span>}
  </>;
}

type Column<Row> = ListColumn<Row>;
const company = <Row extends Schemas["CompanyOverview"] | OverviewTrade>(head: string): Column<Row> =>
  ({ id: "company", head, min: 200, grow: 2.4, cell: (row) => <CompanyCell company={row} /> });
const cap = <Row extends CompanyOverview | OverviewTrade>(head: string): Column<Row> =>
  ({ id: "market_cap", head, min: 80, grow: 0.2, priority: 5, numeric: true,
    cell: (row) => <MarketCap value={row.market_cap} basis={row.market_cap_basis} /> });

/** The columns of a tab; those that do not fit give way, and the preview has what they hold. */
export function useOverviewColumns(tab: Tab): ListColumn<OverviewRow>[] {
  const { t } = useTranslation();
  return useMemo(() => {
    const head = (key: string) => t(`ui.overview.column.${key}`);
    const side = tabSide(tab);
    if (tab === "companies") {
      const columns: Column<CompanyOverview>[] = [
        company(head("company")),
        { id: "net_amount", head: head("net_amount"), min: 96, grow: 0.3, priority: 0, numeric: true, cell: (row) => <>
          <Amount amount={row.net_amount} estimated={row.amount_estimated} signed /><AmountNotes row={row} /></> },
        { id: "buy_people", head: head("buy_people"), min: 60, grow: 0.1, priority: 3, numeric: true, cell: (row) => row.buy_people },
        { id: "buy_amount", head: head("buy_amount"), min: 88, grow: 0.2, priority: 1, numeric: true,
          cell: (row) => <Amount amount={row.buy_amount} estimated={row.buy_price.estimated} /> },
        { id: "sell_people", head: head("sell_people"), min: 60, grow: 0.1, priority: 3, numeric: true, cell: (row) => row.sell_people },
        { id: "sell_amount", head: head("sell_amount"), min: 88, grow: 0.2, priority: 1, numeric: true,
          cell: (row) => <Amount amount={row.sell_amount} estimated={row.sell_price.estimated} /> },
        { id: "current", head: head("current"), min: 138, grow: 0.2, priority: 2, numeric: true, cell: (row) =>
          <CurrentPrice price={row.buy_price.current_price != null ? row.buy_price : row.sell_price} relation={false} narrow /> },
        cap(head("market_cap")),
      ];
      return columns as ListColumn<OverviewRow>[];
    }
    if (tab === "cluster_buys" || tab === "cluster_sales") {
      const own = (row: CompanyOverview) => side === "sell" ? row.sell_price : row.buy_price;
      const columns: Column<CompanyOverview>[] = [
        company(head("company")),
        { id: "people", head: head("people"), min: 48, grow: 0.1, priority: 0, numeric: true,
          cell: (row) => side === "sell" ? row.sell_people : row.buy_people },
        { id: "amount", head: head("amount"), min: 88, grow: 0.3, priority: 0, numeric: true, cell: (row) => <>
          <Amount amount={side === "sell" ? row.sell_amount : row.buy_amount} estimated={row.amount_estimated} /><AmountNotes row={row} /></> },
        { id: "average_price", head: head("average_price"), min: 100, grow: 0.2, priority: 3, numeric: true, cell: (row) => <TradePrice price={own(row)} average /> },
        { id: "current", head: head("current"), min: 138, grow: 0.3, priority: 1, numeric: true, cell: (row) => <CurrentPrice price={own(row)} relation={false} narrow /> },
        { id: "dates", head: head("dates"), min: 152, grow: 0.2, priority: 2, numeric: true,
          cell: (row) => <span className="text-muted-foreground">{formatDayRange([row.start_date, row.end_date])}</span> },
        cap(head("market_cap")),
      ];
      return columns as ListColumn<OverviewRow>[];
    }
    const holdings = tab === "holding_increases";
    const columns: Column<OverviewTrade>[] = [
      company(head("company")),
      { id: "insider", head: head("insider"), min: 150, grow: 1.4, priority: 1, cell: (row) => (
        <span className="flex min-w-0 items-center gap-1.5">
          <Filers owners={row.owners} line /><RoutineMark pattern={row.pattern} compact="always" /></span>) },
      { id: "amount", head: head("amount"), min: 80, grow: 0.2, priority: 0, numeric: true, cell: (row) => <Amount amount={row.amount} estimated={row.amount_estimated} /> },
      holdings
        ? { id: "holding_change", head: head("holding_change"), min: 84, grow: 0.2, priority: 0, numeric: true, cell: (row) => formatSignedPercent(row.holding_change) }
        : { id: "trade_price", head: head("trade_price"), min: 100, grow: 0.2, priority: 3, numeric: true,
          cell: (row) => <><TradePrice price={row.price} /><SplitMark note={row.split} /></> },
      { id: "current", head: head("current"), min: 138, grow: 0.2, priority: 2, numeric: true, cell: (row) => <CurrentPrice price={row.price} relation={false} narrow /> },
      { id: "date", head: head("date"), min: 60, grow: 0.1, priority: 0, numeric: true, link: true,
        cell: (row) => <span className="text-muted-foreground">{formatDay(row.date, { numeric: true, recent: true })}</span> },
      cap(head("market_cap")),
    ];
    return columns as ListColumn<OverviewRow>[];
  }, [t, tab]);
}
