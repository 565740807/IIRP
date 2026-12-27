import type { ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { tm } from "@/i18n";
import type { Schemas } from "@/lib/api-client";
import type { Span } from "@/lib/entityChart";
import { directionClass, formatDay, formatEt, formatLocal, formatNumber, formatSigned } from "@/lib/format";
import { sourceHref } from "@/lib/navigation";
import { pageKey } from "@/lib/pages";
import { cn } from "@/lib/utils";
import { ChartControls } from "@/components/entity/EntityChart";
import { EntityHead, ReadPrice } from "@/components/entity/EntityHead";
import { SignedValue } from "@/components/ui/signed-value";
import { Skeleton } from "@/components/ui/skeleton";
import { WatchStar } from "@/components/watchlist/Watch";

type Quote = Schemas["MarketDetailOutput"]["quote"];
/** Stocks and funds can be watched; indexes (^GSPC), futures (ES=F) and rates cannot. */
const STOCK_CODE = /^[A-Za-z0-9]{1,10}([.-][A-Za-z0-9]{1,5}){0,2}$/;

/** The value in its unit with the day's change: in percent and points, a yield's in basis points. */
function Value({ quote }: { quote: Quote }) {
  const { t } = useTranslation();
  const rate = quote.kind === "yield";
  return <>
    <b className="font-semibold tracking-tight tabular-nums" data-market-value>
      {quote.value == null ? "—" : formatNumber(quote.value, 2)}{rate && quote.value != null && "%"}</b>
    {quote.unit && <span className="text-table text-muted-foreground">{tm(quote.unit)}</span>}
    <span className="flex items-baseline gap-x-2 text-block font-semibold tabular-nums" data-market-change>
      {rate ? <span className={directionClass(quote.change_bp)}>
        {quote.change_bp == null ? "—" : t("ui.market.bp", { value: formatSigned(quote.change_bp, 1) })}</span> : <>
        <SignedValue value={quote.change_percent} digits={2} />
        {quote.change != null && <SignedValue value={quote.change} as="number" digits={2} />}
      </>}
    </span>
  </>;
}

/** Whether the market is open, and the time the value is from. */
function State({ quote }: { quote: Quote }) {
  const { t } = useTranslation();
  const state = quote.freshness;
  const late = state === "delayed" || state === "missing";
  return <>
    <span data-market-state={state} className={cn("inline-flex items-center gap-1.5 whitespace-nowrap",
      state === "live" && "text-ok", late && "text-warn")}>
      <span className={cn("size-1.5 rounded-full", state === "live" ? "bg-ok" : late ? "bg-warn" : "bg-muted-foreground")} aria-hidden />
      {t(`ui.market_detail.state.${state}`)}
    </span>
    {quote.status !== "DAILY" && quote.source_time
      ? <span className="whitespace-nowrap" title={t("ui.time.local", { time: formatLocal(quote.source_time) })}>{formatEt(quote.source_time)}</span>
      : quote.as_of && <span className="whitespace-nowrap">{formatDay(quote.as_of)}</span>}
  </>;
}

/** The head of an index's, a fund's, a future's or a yield's page: see EntityHead. Its way back is
 * the page it was opened from, as it was left. */
export function MarketHead({ symbol, name, quote, spans, actions }: {
  symbol: string;
  name: string;
  /** Undefined while it is read; null when it could not be. */
  quote: Quote | null | undefined;
  spans: readonly Span[];
  actions?: ReactNode;
}) {
  const { t } = useTranslation();
  const { state } = useLocation();
  const to = sourceHref(state, "/");
  const from = pageKey(new URL(to, "http://localhost").pathname);
  const rate = quote?.kind === "yield";
  return (
    <EntityHead name={name} back={{ to, state: (state as { fromState?: unknown } | null)?.fromState,
      label: from === "not_found" ? t("ui.market_detail.back") : t(`ui.page.${from}`) }}
      marks={<>
        {name !== symbol && <span data-market-code className="tabular-nums">{symbol}</span>}
        {STOCK_CODE.test(symbol) && <WatchStar ticker={symbol}
          className="touch-hit -mx-1 -my-1 [--touch-hit-x:7px] [--touch-hit-y:7px]" />}
      </>}
      price={<ReadPrice format={(value) => `${formatNumber(value, 2)}${rate ? "%" : ""}`}>
        {quote ? <Value quote={quote} /> : quote === undefined
          && <Skeleton className="h-[0.8em] w-48 self-center" />}</ReadPrice>}
      time={quote && <State quote={quote} />}
      news={quote?.reason && quote.freshness !== "live"
        && <span className="min-w-0 truncate text-warn" title={tm(quote.reason)}>{tm(quote.reason)}</span>}
      controls={<ChartControls spans={spans} />} actions={actions} />
  );
}
