import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { client, unwrap } from "@/lib/api-client";
import { formatDay, formatDayRange, formatMoney } from "@/lib/format";
import { readableCase, rolesText, side as sideOf } from "@/lib/insider";
import type { CompanyOverview } from "@/lib/insiderOverview";
import { sourceContext } from "@/lib/navigation";
import { cn } from "@/lib/utils";
import { ChartSpace } from "@/components/layout/chart-space";
import { Button } from "@/components/ui/button";
import { reachStyle } from "@/components/ui/control";
import { FactList, type Fact } from "@/components/ui/fact-list";
import { ReadState } from "@/components/ui/read-state";
import { SignedValue } from "@/components/ui/signed-value";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { TradeSide } from "@/components/ui/trade-side";
import { TrendChart } from "@/components/ui/trend-chart";
import { MarketCap } from "@/components/size/SizeFilters";
import { CurrentPrice, TradePrice } from "../InsiderPrice";
import { insiderMarkers } from "../markers";
import { money } from "../tradeText";
import type { Side } from "./columns";

const ROWS = 200;
const DAY_MS = 86_400_000;
/** Sessions of context before the first trade in the chart. */
const LEAD_DAYS = 90;

/** What a company's insiders did over the row's days: its totals, the price with their trades on
 * it, and the open-market trades themselves, read when the row is chosen. */
export function CompanyPreview({ row, side, narrowed }: {
  row: CompanyOverview;
  /** One side of the market, or both. */
  side: Side | null;
  /** A filter leaves some of the company's trades out of the totals; the list below has them all. */
  narrowed: boolean;
}) {
  const { t } = useTranslation();
  const location = useLocation();
  const [start, end] = [row.start_date, row.end_date];
  const trades = useQuery({
    queryKey: ["overview-trades", row.issuer_id, start, end],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/companies/{entity_id}", { params: { path: { entity_id: row.issuer_id },
      query: { start_date: start ?? "", end_date: end ?? "", limit: ROWS } }, signal })),
    enabled: !!start && !!end,
  });
  const items = useMemo(() => (trades.data?.data.items ?? [])
    .filter((item) => sideOf(item) && (!side || sideOf(item) === side)), [trades.data, side]);
  const from = start && new Date(Date.parse(`${start}T00:00:00Z`) - LEAD_DAYS * DAY_MS).toISOString().slice(0, 10);
  const bars = useQuery({
    queryKey: ["insider-bars", row.ticker, from],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/insider/bars",
      { params: { query: { ticker: row.ticker!, start_date: from! } }, signal })),
    enabled: !!row.ticker && !!from,
  });
  const markers = useMemo(() => insiderMarkers(items, bars.data?.bars ?? [], t), [items, bars.data, t]);
  const name = readableCase(row.name);
  const figures = (["buy", "sell"] as const).filter((which) => (!side || which === side) && row[`${which}_people`] > 0);
  const facts: Fact[] = [
    ...figures.map((which): Fact => ({ key: which, label: <TradeSide side={which} />, value: <>
      {formatMoney(row[`${which}_amount`])}
      <span className="block text-caption text-muted-foreground">{t("ui.overview.stats.people", { count: row[`${which}_people`] })}</span></> })),
    ...figures.map((which): Fact => ({ key: `${which}_price`, label: t(`ui.overview.average.${which}`), value: <TradePrice price={row[`${which}_price`]} average /> })),
    { key: "current", label: t("ui.overview.column.current"),
      value: <CurrentPrice price={row.buy_price.current_price != null && side !== "sell" ? row.buy_price : row.sell_price} /> },
    { key: "cap", label: t("ui.overview.column.market_cap"), value: <MarketCap value={row.market_cap} basis={row.market_cap_basis} /> },
    { key: "dates", label: t("ui.overview.column.dates"), value: formatDayRange([start, end]) },
  ];
  return (
    <article className="flex flex-col gap-4 text-body" data-company-preview={row.issuer_id}>
      <div>
        <p className="flex flex-wrap items-baseline gap-x-2 font-semibold">
          <Link to={`/companies/${row.issuer_id}`} state={sourceContext(location)} className={cn("hover:underline", reachStyle)}>{name}</Link>
          <span className="text-table font-normal text-muted-foreground">{row.ticker ?? "—"}</span>
        </p>
        <p className="text-display font-semibold tracking-tight tabular-nums">
          {side ? formatMoney(row[`${side}_amount`]) : <SignedValue as="money" value={row.net_amount} />}
        </p>
        <p className="text-table text-muted-foreground">{side ? t(`ui.overview.preview.${side}`) : t("ui.overview.stats.net")}</p>
      </div>
      {row.ticker && (bars.isPending || bars.data?.bars.length) ? <ChartSpace className="min-h-40 flex-none">
        <ReadState read={bars} skeleton="chart" fill>
          {(data) => <TrendChart bars={data.bars} markers={markers} label={t("ui.entity.chart_title", { ticker: row.ticker })} />}
        </ReadState>
      </ChartSpace> : null}
      <FactList facts={facts} />
      <section className="flex flex-col gap-2">
        <h3 className="text-block font-semibold">{t("ui.overview.preview.trades")}</h3>
        {narrowed && <p className="text-caption text-muted-foreground">{t("ui.overview.preview.all_trades")}</p>}
        <ReadState read={trades} skeleton="list" empty={() => !items.length && { title: t("ui.entity.empty") }}>
          {() => (
            <Table label={t("ui.overview.preview.trades")} ground="around">
              <TableHeader><TableRow>
                <TableHead name>{t("ui.overview.column.insider")}</TableHead>
                <TableHead numeric>{t("ui.overview.column.date")}</TableHead>
                <TableHead numeric>{t("ui.overview.column.amount")}</TableHead>
              </TableRow></TableHeader>
              <TableBody>{items.map((item) => (
                <TableRow key={item.id}>
                  <TableCell name>
                    {item.owners.slice(0, 1).map((owner) => <Link key={owner.id} to={`/people/${owner.id}`} state={sourceContext(location)}
                      className={cn("inline-block font-medium hover:underline", reachStyle)}>{readableCase(owner.name)}</Link>)}
                    <span className="block text-caption text-muted-foreground">
                      {item.owners[0] && rolesText(item.owners[0])}
                      {item.owners.length > 1 && ` · ${t("ui.feed.more_owners", { count: item.owners.length - 1 })}`}</span>
                  </TableCell>
                  <TableCell numeric>
                    <Link to={`/transactions/${item.id}`} state={sourceContext(location)} className={cn("underline underline-offset-2", reachStyle)}>
                      {formatDay(item.transaction_date, { numeric: true, recent: true })}</Link>
                  </TableCell>
                  <TableCell numeric>
                    <TradeSide side={sideOf(item)} markOnly />{" "}{item.amount == null ? "—" : money(item.amount, item.currency)}
                  </TableCell>
                </TableRow>
              ))}</TableBody>
            </Table>
          )}
        </ReadState>
        {trades.data?.data.next_cursor && <p className="text-caption text-muted-foreground">
          {t("ui.entity.truncated", { count: ROWS })}</p>}
      </section>
      <Button asChild size="control">
        <Link to={`/companies/${row.issuer_id}?tab=insider`} state={sourceContext(location)}>
          {t("ui.detail.open_company", { name: row.ticker ?? name })}</Link>
      </Button>
    </article>
  );
}
