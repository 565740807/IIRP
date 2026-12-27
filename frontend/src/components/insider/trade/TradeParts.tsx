import { useRef, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ExternalLink } from "lucide-react";
import i18n from "@/i18n";
import { client, unwrap } from "@/lib/api-client";
import {
  formatAccepted, formatDay, formatEt, formatLocal, formatNumber, formatSignedRatio,
} from "@/lib/format";
import { actionLabel, plainKey, readableCase, side } from "@/lib/insider";
import { sourceContext } from "@/lib/navigation";
import { useTodayCandle } from "@/lib/priceRefresh";
import { etDay } from "@/lib/watchlist";
import { cn } from "@/lib/utils";
import { ChartSpace } from "@/components/layout/chart-space";
import { Button } from "@/components/ui/button";
import { reachStyle } from "@/components/ui/control";
import type { Fact } from "@/components/ui/fact-list";
import { ReadState } from "@/components/ui/read-state";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { TradeSide } from "@/components/ui/trade-side";
import { TrendChart } from "@/components/ui/trend-chart";
import { BandLegend } from "@/components/insider/PriceChart";
import { SplitMark } from "@/components/insider/SplitMark";
import { DateAnomaly, money, plan, price, type Trade } from "@/components/insider/tradeText";
import { WindowCell } from "@/components/insider/WindowCell";
import { ChartWait } from "@/components/prices/PriceWaitNote";
import { RefreshNow, TodayLegend } from "@/components/prices/RefreshNow";
import type { ReadTrade, TradeRecord } from "./useTrade";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/** The filing's index page on sec.gov. */
function filingUrl(row: Trade) {
  return `https://www.sec.gov/Archives/edgar/data/${Number(row.issuer_id)}/`
    + `${row.accession.replace(/-/g, "")}/${row.accession}-index.html`;
}

/** What the row is in plain words, how it is held and what is held afterwards. */
export function tradeSentence(row: TradeRecord, t: Translate, language: string = i18n.language) {
  const shares = formatNumber(row.shares, 0, language);
  const after = formatNumber(row.shares_after, 0, language);
  const at = row.price != null && side(row)
    ? t("ui.plain.at", { price: price(row.price, row.currency, language), amount: money(row.amount, row.currency, false, language, true) })
    : "";
  const parts = [t(plainKey(row), { shares, at, action: actionLabel(row, t), after })];
  if (row.direct_or_indirect === "D") parts.push(t("ui.plain.ownership.direct"));
  if (row.direct_or_indirect === "I")
    parts.push(row.nature_of_ownership ? t("ui.plain.ownership.indirect", { nature: row.nature_of_ownership }) : t("ui.plain.ownership.indirect_plain"));
  if (row.code && row.shares_after != null) parts.push(t("ui.plain.after", { after }));
  return parts.join(t("ui.plain.join"));
}

function ownership(row: Trade, t: Translate) {
  if (row.direct_or_indirect === "D") return t("ui.trades.direct");
  if (row.direct_or_indirect !== "I") return null;
  return row.nature_of_ownership
    ? t("ui.trades.indirect_by", { nature: row.nature_of_ownership }) : t("ui.trades.indirect");
}

/** What the filing states about the trade, one line each. */
export function tradeFacts({ row, context, dateOnly }: ReadTrade, t: Translate): Fact[] {
  const flag = plan(row.raw_10b5_1_flag);
  return [
    { key: "action", label: t("ui.trades.action"), value: <TradeSide side={side(row)}
      className="whitespace-normal">{actionLabel(row, t)}</TradeSide> },
    { key: "traded", label: t("ui.trades.traded"), value: <>
      {formatDay(row.transaction_date, { numeric: true, year: true })}<DateAnomaly row={row} className="ml-1.5" /></> },
    { key: "accepted", label: t("ui.detail.accepted"),
      value: <span title={dateOnly ? t("ui.trades.filing_date_only") : t("ui.time.local", { time: formatLocal(row.accepted_at) })}>
        {formatAccepted(row.accepted_at, row.accepted_at_basis, { numeric: true })}</span> },
    { key: "lag", label: t("ui.detail.lag"), value: context.disclosure_lag_calendar_days == null ? null
      : t("ui.detail.lag_days", { count: context.disclosure_lag_calendar_days }) },
    { key: "shares", label: t("ui.trades.shares"), value: formatNumber(row.shares, 0) },
    { key: "price", label: t("ui.trades.price"), value: row.price == null ? null : <>
      {price(row.price, row.currency)}<SplitMark note={row.split} currency={row.currency} /></> },
    { key: "amount", label: t("ui.trades.amount"), value: row.amount == null ? null : money(row.amount, row.currency) },
    { key: "after", label: t("ui.trades.after"), value: row.shares_after == null ? null : <>
      {formatNumber(row.shares_after, 0)}
      {row.holding_change != null && <span className="ml-1.5 text-muted-foreground">
        {formatSignedRatio(row.holding_change)}</span>}</> },
    { key: "ownership", label: t("ui.trades.ownership"), value: ownership(row, t) },
    { key: "plan", label: t("ui.trades.plan"), info: t("ui.trades.plan_tip"), value: flag && t(`ui.trades.plan_${flag}`) },
    { key: "security", label: t("ui.detail.security"), value: <>{row.security_title ?? "—"}
      {row.table === "II" && ` · ${t("ui.detail.derivative")}`}</> },
    { key: "form", label: t("ui.detail.form"), value: row.form },
    { key: "source", label: t("ui.detail.source"), value: <a href={filingUrl(row)} target="_blank" rel="noreferrer"
      className={cn("inline-flex items-center gap-1 underline underline-offset-2", reachStyle)}>
      {t("ui.detail.sec_filing", { accession: row.accession })}<ExternalLink className="size-3" aria-hidden /></a> },
  ];
}

/**
 * The prices around the trade: a line with the trade marked (a preview), or candles with the days of
 * the trade and the filing and the n sessions around them shaded. In their place, why there are none.
 */
export function TradePrices({ read, kind }: { read: ReadTrade; kind: "line" | "candles" }) {
  const { t } = useTranslation();
  const { context, lines, bands, markers, prices, ask, asks } = read;
  const box = useRef<HTMLDivElement>(null);
  const bars = context.bars ?? [];
  const last = bars.at(-1)?.date ?? null;
  const today = useTodayCandle(bars.length ? context.ticker : null, last, box);
  const candles = kind === "candles";
  return (
    <div ref={box} data-trade-prices={kind} className="flex min-w-0 flex-1 flex-col gap-2">
      <ChartSpace size={candles ? "tall" : "normal"} className={candles ? undefined : "min-h-40 flex-none"}>
        {bars.length ? (
          <TrendChart bars={bars} kind={kind} today={today} label={t("ui.detail.price_title", { ticker: context.ticker, n: read.n })}
            {...(candles ? { lines, bands } : { markers })} />
        ) : (
          <div className="grid h-full place-items-center px-2 text-center text-table text-muted-foreground">
            <ChartWait ticker={context.ticker} status={prices.status} reason={context.reason} asks={asks}
              windows={{ error: ask.error, stalled: false, retry: () => ask.mutate() }} />
          </div>
        )}
      </ChartSpace>
      {candles && bars.length > 0 && <BandLegend bands={bands} />}
      {candles && <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-caption text-muted-foreground">
        {context.price_fetched_at && <span>{t("ui.entity.prices_as_of", { time: formatEt(context.price_fetched_at) })}</span>}
        <TodayLegend today={today} last={last} />
        <RefreshNow className="ml-auto" symbol={context.ticker} start={bars[0]?.date} reads={[["transaction", read.row.id]]} />
      </div>}
    </div>
  );
}

/** The change over the n sessions before and after, from the trade day and from the filing. */
export function TradeWindows({ read }: { read: ReadTrade }) {
  const { t } = useTranslation();
  const { n, windows, prices, dateOnly } = read;
  const label = t("ui.detail.windows", { n });
  return <>
    <Table label={label} ground="around">
      <TableHeader><TableRow>
        <TableHead name>{t("ui.detail.basis.head")}</TableHead>
        <TableHead numeric title={t("ui.window.before_head_long", { n })}>{t("ui.window.before_head", { n })}</TableHead>
        <TableHead numeric title={t("ui.window.after_head_long", { n })}>{t("ui.window.after_head", { n })}</TableHead>
      </TableRow></TableHeader>
      <TableBody>
        {windows.map(({ basis, day, before, after }) => (
          <TableRow key={basis} data-basis={basis}>
            <TableCell name>
              {t(`ui.detail.basis.${basis}`)}
              <span className="block text-caption text-muted-foreground">
                {day ? t("ui.detail.basis.baseline", { day: formatDay(day) }) : t("ui.detail.basis.none")}
              </span>
            </TableCell>
            <TableCell numeric><WindowCell side="before" n={n} ticker={prices} change={before} /></TableCell>
            <TableCell numeric><WindowCell side="after" n={n} ticker={prices} change={after} /></TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
    {dateOnly && <p data-testid="filing-date-only" className="mt-2 text-caption text-muted-foreground">
      {t("ui.trades.filing_date_only")}</p>}
  </>;
}

/** The filing's own notes to the row; nothing without any. */
export function Footnotes({ row }: { row: TradeRecord }) {
  return (
    <ol className="space-y-1.5 text-table">
      {row.footnotes?.map((note) => (
        <li key={note.id} className="flex gap-2">
          <span className="shrink-0 text-muted-foreground">{note.id}</span>
          <span className="min-w-0 [overflow-wrap:anywhere]">{note.text}</span>
        </li>
      ))}
    </ol>
  );
}

const PAGE = 500;

/** The other rows of a filing: the company's filings SEC accepted that day, this accession alone. */
async function filingRows(row: Trade, signal: AbortSignal) {
  const day = etDay(row.accepted_at!);
  const rows: Trade[] = [];
  let cursor = "";
  do {
    const { data } = await unwrap(client.GET("/api/v1/companies/{entity_id}", { params: { path: { entity_id: row.issuer_id },
      query: { start_date: day, end_date: day, date_basis: "accepted", limit: PAGE, ...(cursor ? { cursor } : {}) } }, signal }));
    rows.push(...data.items.filter((item) => item.accession === row.accession && item.id !== row.id));
    cursor = data.next_cursor ?? "";
  } while (cursor);
  return rows;
}

/** The rest of the filing the trade is in, read when the reader asks for it. */
export function SameFiling({ row, empty }: { row: Trade; empty?: ReactNode }) {
  const { t } = useTranslation();
  const location = useLocation();
  const [open, setOpen] = useState(false);
  const read = useQuery({
    queryKey: ["filing-rows", row.accession, row.id],
    queryFn: ({ signal }) => filingRows(row, signal),
    enabled: open,
  });
  if (!row.accepted_at) return empty;
  if (!open) return <Button variant="outline" size="control" className="self-start" data-same-filing
    onClick={() => setOpen(true)}>{t("ui.detail.same_filing.open")}</Button>;
  const label = t("ui.detail.same_filing.title");
  return (
    <ReadState read={read} skeleton="list" empty={(rows) => !rows.length && { title: t("ui.detail.same_filing.none") }}>
      {(rows) => (
        <Table label={label} ground="around" data-same-filing-rows>
          <TableHeader><TableRow>
            <TableHead name>{t("ui.trades.action")}</TableHead>
            <TableHead numeric>{t("ui.trades.traded")}</TableHead>
            <TableHead numeric>{t("ui.trades.shares")}</TableHead>
            <TableHead numeric>{t("ui.trades.price")}</TableHead>
          </TableRow></TableHeader>
          <TableBody>{rows.map((item) => (
            <TableRow key={item.id}>
              <TableCell name>
                <Link to={`/transactions/${item.id}`} state={sourceContext(location)} className="hover:underline">
                  <TradeSide side={side(item)} className="whitespace-normal">{actionLabel(item, t)}</TradeSide>
                </Link>
                {item.owners.length > 0 && <span className="block text-caption text-muted-foreground">
                  {item.owners.map((owner) => readableCase(owner.name)).join(t("format.item_separator"))}</span>}
              </TableCell>
              <TableCell numeric>{formatDay(item.transaction_date, { numeric: true })}</TableCell>
              <TableCell numeric>{formatNumber(item.shares, 0)}</TableCell>
              <TableCell numeric>{item.price == null ? "—" : price(item.price, item.currency)}</TableCell>
            </TableRow>
          ))}</TableBody>
        </Table>
      )}
    </ReadState>
  );
}

/** Whether a relation between an amended row and its original waits for the reader's decision. */
export const undecided = (row: TradeRecord) =>
  (row.amendments ?? []).filter((relation) => relation.action.startsWith("UNCONFIRMED"));
