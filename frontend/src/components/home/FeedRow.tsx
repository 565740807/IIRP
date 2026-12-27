import { createContext, memo, useContext, useState, type MouseEvent, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ChevronDown } from "lucide-react";
import { tm } from "@/i18n";
import { COLUMN_GAP, feedColumns, FILED, lineColumns, type FeedColumns } from "@/lib/feedColumns";
import type { FeedGroup } from "@/lib/feedStream";
import { formatCompact, formatDay, formatEt, formatLocal, formatMoney } from "@/lib/format";
import { codeKey, filedTicker, lineTrade, primarySummary, readableCase, rolesText, side } from "@/lib/insider";
import type { PriceComparison } from "@/lib/insiderOverview";
import { sourceContext } from "@/lib/navigation";
import { TickerMarks } from "@/lib/tickerMarks";
import { cn } from "@/lib/utils";
import type { Windows } from "@/lib/windows";
import { IndexMarks } from "@/components/insider/IndexMarks";
import { CurrentPrice, PriceCheckNote, TradePrice } from "@/components/insider/InsiderPrice";
import { WindowCell } from "@/components/insider/WindowCell";
import { Button } from "@/components/ui/button";
import { reachStyle } from "@/components/ui/control";
import { opensLargeView } from "@/components/ui/large-view";
import { Tag } from "@/components/ui/tag";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { TradeSide } from "@/components/ui/trade-side";
import { WatchMark } from "@/components/watchlist/Watch";

type TraderGroup = FeedGroup["trader_groups"][number];
type Summary = TraderGroup["summary"][number];
const SHOWN = 3;

/** What the rows share: the prices of the visible rows, the changes before and after, and the columns. */
export const FeedPrices = createContext<Record<string, PriceComparison>>({});
export const FeedWindows = createContext<{ windows: Windows | null; n: number }>({ windows: null, n: 5 });
export const FeedColumnChoice = createContext<FeedColumns>(feedColumns(null, {}));

/** Opens a trade beside the page. */
export const FeedTrade = createContext<(id: string) => void>(() => {});

/** Words with more behind them, on hover, keyboard focus or a tap. */
function Hint({ tip, className, children, ...data }: { tip: ReactNode; className?: string; children: ReactNode }
  & Record<`data-${string}`, unknown>) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span tabIndex={0} className={cn("cursor-default", className)} {...data}>{children}</span>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs flex-col items-start">{tip}</TooltipContent>
    </Tooltip>
  );
}

function Amount({ summary, price }: { summary: Summary; price?: PriceComparison }) {
  const { t } = useTranslation();
  const direction = side(summary);
  // A price unlike the market's (mismatch) or a trade worth more than the company (outsized):
  // the backend leaves these rows out of the counted amount and gives the as-filed one.
  const suspect = price?.price_check === "mismatch" || price?.price_check === "outsized";
  const amount = suspect ? price.reported_amount ?? price.amount : price?.amount ?? summary.known_amount;
  if (amount == null || Number(amount) === 0) return <span className="text-muted-foreground">—</span>;
  const sign = direction === "buy" ? 1 : direction === "sell" ? -1 : 0;
  const money = (value: string, trimZeros = false) => formatMoney(sign ? sign * Number(value) : value, {
    signed: sign !== 0, trimZeros,
    // A filing that names no currency is shown in US dollars (Form 4 amounts are USD).
    currency: summary.currency && summary.currency !== "USD" ? summary.currency : undefined,
  });
  // As filed, without the buy/sell color, so the line reads as not counted.
  if (suspect) return (
    <Hint data-amount-as-filed className="text-muted-foreground" tip={<>
      <p className="font-medium tabular-nums">{t("ui.feed.suspect_amount", { amount: money(amount, true) })}</p>
      <PriceCheckNote price={price} />
      {price.reported_amount != null && price.amount != null && Number(price.amount) !== 0
        && <p>{t("ui.feed.counted_amount", { amount: money(price.amount, true) })}</p>}
    </>}>{money(amount)}</Hint>
  );
  return <>
    {price?.amount_estimated
      && <span className="mr-0.5 text-caption text-muted-foreground">{t("ui.overview.estimated")}</span>}
    <span className={cn("font-medium", direction === "buy" ? "text-up" : direction === "sell" && "text-down")}>
      {money(amount)}</span>
    {summary.missing_price_rows > 0 && !price?.amount_estimated
      && <Hint tip={t("ui.feed.partial_amount")} className="text-muted-foreground">*</Hint>}
  </>;
}

/** What was done: bought or sold, else the filing's code in words, leading to the trade (`id`); the
 * line's other codes behind "+MF". */
function Action({ summary, others, id }: { summary: Summary; others: Summary[]; id?: string }) {
  const { t } = useTranslation();
  const words = (item: Summary) => t(codeKey(item), { defaultValue: tm(item.kind) });
  const label = summary.table === "II" ? t("ui.feed.derivative", { action: words(summary) }) : words(summary);
  const direction = side(summary);
  const location = useLocation();
  const open = useContext(FeedTrade);
  const what = <TradeSide side={direction} title={label} className="min-w-0">{direction ? undefined : label}</TradeSide>;
  const click = (event: MouseEvent<HTMLElement>) => {
    if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    // Safari leaves a clicked link without the focus, which comes back here on closing.
    event.currentTarget.focus();
    open(id!);
  };
  return (
    <span className="flex min-w-0 items-baseline gap-1">
      {id ? <Link to={`/transactions/${id}`} state={sourceContext(location)} onClick={click} data-trade-open={id}
        aria-haspopup="dialog" className={cn("min-w-0 underline-offset-2 hover:underline", reachStyle)}>{what}</Link> : what}
      {others.length > 0 && (
        <Hint className="shrink-0 rounded-sm bg-muted px-1 text-caption text-muted-foreground" tip={<>
          {t("ui.feed.also")}{" "}
          {others.map((other) => `${words(other)}${other.shares != null
            ? ` ${t("ui.feed.shares", { shares: formatCompact(other.shares) })}` : ""}`).join(" · ")}
        </>}>+{others.map((other) => other.code ?? "?").join("")}</Hint>
      )}
    </span>
  );
}

function Owners({ owners }: { owners: TraderGroup["owners"] }) {
  const { t } = useTranslation();
  const location = useLocation();
  const [first, ...rest] = owners;
  if (!first) return <span className="truncate text-muted-foreground">{t("ui.feed.owner_unknown")}</span>;
  const name = readableCase(first.name);
  const roles = rolesText(first);
  return (
    <span className="flex min-w-0 items-baseline gap-1.5">
      <span className="min-w-0 truncate" title={roles ? `${name} · ${roles}` : name}>
        <Link to={`/people/${first.id}`} state={sourceContext(location)} className="hover:underline">{name}</Link>
        {roles && <span className="text-caption text-muted-foreground"> · {roles}</span>}
      </span>
      {rest.length > 0 && (
        <Hint className="shrink-0 text-caption text-muted-foreground tabular-nums" tip={
          `${t("ui.feed.more_owners", { count: rest.length })}: ${rest
            .map((owner) => readableCase(owner.name)).join(t("format.item_separator"))}`}>+{rest.length}</Hint>
      )}
    </span>
  );
}

/** One insider's trades of a day: who, what and how much; then the price then and now, the
 * changes before and after, and the day. */
function Line({ trader, anomaly, group }: { trader: TraderGroup; anomaly?: string; group: FeedGroup }) {
  const { t } = useTranslation();
  const { windows, n } = useContext(FeedWindows);
  const price = useContext(FeedPrices)[`${group.revision_id}:${trader.id}`];
  const columns = useContext(FeedColumnChoice);
  const main = primarySummary(trader.summary);
  const others = trader.summary.filter((summary) => summary !== main);
  const window = windows?.get({ ticker: group.ticker, date: anomaly ? null : trader.transaction_date });
  const ticker = windows?.ticker(group.ticker);
  const { table } = columns;
  const cell = (key: string, name: string, content: ReactNode) => table
    ? <span key={key} className="text-right">{content}</span>
    : <span key={key} className="inline-flex items-baseline gap-1">
      <span>{name}</span><span className="text-foreground">{content}</span></span>;
  const change = (part: "before" | "after") => columns[part] && cell(part, t(`ui.window.${part}_head`, { n }),
    <WindowCell change={window?.[part]} ticker={ticker} side={part} n={n} compact={table} />);
  const shares = columns.shares && cell("shares", t("ui.feed.column.shares"),
    main?.shares != null ? formatCompact(main.shares) : "—");
  const prices = (
    <span key="prices" className="inline-flex min-w-0 items-baseline justify-end gap-1 whitespace-nowrap">
      <TradePrice price={price} compact />
      <span aria-hidden>→</span>
      <CurrentPrice price={price} compact relation={columns.compare} />
    </span>
  );
  const day = anomaly
    ? <Hint tip={anomaly}><Tag tone="warn">{t("ui.feed.date_anomaly")}</Tag></Hint>
    : formatDay(trader.transaction_date, { numeric: true, recent: true });
  const amount = main && <Amount summary={main} price={price} />;
  const trade = lineTrade(group.transactions, trader)?.id;
  // The whole line opens the trade too, beside what else on it can be pressed.
  const whole = trade ? { "data-trade-line": trade, onClick: (event: MouseEvent<HTMLElement>) => {
    // A word with more behind it shows that on a tap.
    if (opensLargeView(event) && !(event.target as Element).closest("[tabindex='0']"))
      event.currentTarget.querySelector<HTMLElement>("[data-trade-open]")?.click();
  } } : {};
  const line = cn("py-0.5", trade && "cursor-pointer rounded-control hover:bg-accent");
  if (table) return (
    <li {...whole} className={cn("grid items-baseline", line)} style={{ gridTemplateColumns: lineColumns(columns), columnGap: COLUMN_GAP }}>
      <Owners owners={trader.owners} />
      {main ? <Action summary={main} others={others} id={trade} /> : <span />}
      {shares}
      <span className="text-right whitespace-nowrap">{amount}</span>
      {prices}
      {change("before")}{change("after")}
      <span className="text-right whitespace-nowrap text-muted-foreground">{day}</span>
    </li>
  );
  return (
    <li {...whole} className={line}>
      <span className="flex min-w-0 items-baseline gap-2">
        <span className="min-w-0 flex-1"><Owners owners={trader.owners} /></span>
        {main && <Action summary={main} others={others} id={trade} />}
        <span className="min-w-[5.2em] text-right whitespace-nowrap">{amount}</span>
      </span>
      <span className="flex flex-wrap items-baseline gap-x-3 text-caption text-muted-foreground">
        {prices}{change("before")}{change("after")}
        {cell("traded", t("ui.feed.column.traded"), day)}
        {shares}
      </span>
    </li>
  );
}

/** The head of the table's columns, over the same grid as the lines. */
export function FeedHead() {
  const { t } = useTranslation();
  const { n } = useContext(FeedWindows);
  const columns = useContext(FeedColumnChoice);
  if (!columns.table) return null;
  const right = "text-right";
  return (
    <div aria-hidden data-feed-head className="flex pb-1.5 text-caption text-muted-foreground" style={{ columnGap: COLUMN_GAP }}>
      {columns.filed && <span className="shrink-0 text-table" style={{ width: `${FILED}em` }}>
        <span className="text-caption">{t("ui.feed.column.filed_short")}</span></span>}
      <span className="grid flex-1 text-table *:text-caption" style={{ gridTemplateColumns: lineColumns(columns), columnGap: COLUMN_GAP }}>
        <span>{t("ui.feed.column.insider")}</span>
        <span>{t("ui.feed.column.action")}</span>
        {columns.shares && <span className={right}>{t("ui.feed.column.shares")}</span>}
        <span className={right}>{t("ui.feed.column.amount")}</span>
        <span className={right}>{t("ui.feed.column.price_now")}</span>
        {columns.before && <span className={right} title={t("ui.window.before_head_long", { n })}>
          {t("ui.window.before_head", { n })}</span>}
        {columns.after && <span className={right} title={t("ui.window.after_head_long", { n })}>
          {t("ui.window.after_head", { n })}</span>}
        <span className={right}>{t("ui.feed.column.traded")}</span>
      </span>
    </div>
  );
}

/** A company's filings accepted on one US Eastern day: when, the company and its marks, and a
 * line for each insider, the first three until the rest is asked for. */
export const FeedRow = memo(function FeedRow({ group, mark }: { group: FeedGroup; mark: "new" | "updated" | null }) {
  const { t } = useTranslation();
  const location = useLocation();
  const [expanded, setExpanded] = useState(false);
  const columns = useContext(FeedColumnChoice);
  const anomalies = new Map<string, string>();
  for (const row of group.transactions) {
    if (row.date_anomaly && row.transaction_date)
      anomalies.set(row.transaction_date, t("ui.feed.date_anomaly_detail", {
        trade: formatDay(row.date_anomaly.transaction_date),
        accepted: formatDay(row.date_anomaly.accepted_date),
      }));
  }
  const traders = group.trader_groups;
  const hidden = traders.length - SHOWN;
  const company = readableCase(group.company ?? group.ticker ?? group.issuer_id);
  const filedAs = filedTicker(group.ticker, group.issuer_ticker_raw);
  const link = { to: `/companies/${group.issuer_id}`, state: sourceContext(location) };
  return (
    <article data-group-id={group.id} className="flex border-t py-2 text-table tabular-nums" style={{ columnGap: COLUMN_GAP }}>
      {columns.filed && (
        <Hint className="shrink-0 leading-tight text-muted-foreground" data-feed-filed
          tip={t("ui.feed.filed_tip", { time: formatLocal(group.accepted_at) })}>
          <span className="block" style={{ width: `${FILED}em` }}>
            {formatEt(group.accepted_at, { numeric: true, recent: true, time: false, zone: false })}
            <span className="block text-caption whitespace-nowrap">{formatEt(group.accepted_at, { date: false, zone: false })}</span>
          </span>
        </Hint>
      )}
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-1.5 gap-y-0.5">
          <Link {...link} data-row-link className="min-w-0 font-semibold wrap-break-word hover:underline">{company}</Link>
          <span className="text-caption text-muted-foreground"
            title={filedAs ? t("ui.ticker.filed", { raw: filedAs }) : undefined}>
            {group.ticker ?? group.issuer_ticker_raw ?? "—"}</span>
          <WatchMark ticker={group.ticker} />
          <IndexMarks indexes={group.indexes} />
          <TickerMarks ticker={group.ticker} compact />
          {group.amendment_count > 0 && <Tag>{t("ui.feed.amendment")}</Tag>}
          {mark && <Tag tone="strong" data-feed-mark={mark}>{t(`ui.feed.mark.${mark}`)}</Tag>}
        </div>
        <ul>
          {(expanded ? traders : traders.slice(0, SHOWN)).map((trader) => (
            <Line key={trader.id} trader={trader} group={group}
              anomaly={trader.transaction_date ? anomalies.get(trader.transaction_date) : undefined} />
          ))}
        </ul>
        {(hidden > 0 || group.next_trader_cursor) && (
          <div className="flex items-center gap-3">
            {hidden > 0 && (
              <Button variant="ghost" size="control" onClick={() => setExpanded((open) => !open)} aria-expanded={expanded}
                className="-ml-2 px-2 text-caption font-normal text-muted-foreground">
                <ChevronDown className={cn("size-3.5 transition-transform duration-pop", expanded && "rotate-180")} />
                {expanded ? t("ui.feed.show_less") : t("ui.feed.show_more", { count: hidden })}
              </Button>
            )}
            {group.next_trader_cursor && (
              <span className="text-caption text-muted-foreground">
                <Link {...link} className="hover:text-foreground hover:underline">{t("ui.feed.all_at_company")}</Link></span>
            )}
          </div>
        )}
      </div>
    </article>
  );
});
