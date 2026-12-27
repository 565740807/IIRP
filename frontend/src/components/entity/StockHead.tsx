import { Fragment, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { Moon } from "lucide-react";
import { useTranslation } from "react-i18next";
import { tm } from "@/i18n";
import { useMaySave } from "@/lib/access";
import { IndexMarks } from "@/components/insider/IndexMarks";
import { OtherClasses } from "@/components/insider/OtherClasses";
import { TodayChip } from "@/components/analysis/TodayLine";
import { SignedValue } from "@/components/ui/signed-value";
import { Skeleton } from "@/components/ui/skeleton";
import { RetryButton } from "@/components/ui/states";
import { Tag } from "@/components/ui/tag";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { WatchStar } from "@/components/watchlist/Watch";
import { EntitySlot } from "@/lib/entityExtensions";
import { formatDay, formatEt, formatLocal, formatPrice } from "@/lib/format";
import { useStockQuotes } from "@/lib/insiderOverview";
import { cn } from "@/lib/utils";
import { overnightTrade, useStockToday } from "@/lib/overnight";
import { useOriginCrumb } from "@/lib/pages";
import { tickerKey, TickerMarks } from "@/lib/tickerMarks";
import { extendedLine, useWatchBoard } from "@/lib/watchlist";
import { markHref, type Mark } from "@/lib/watchlistSignals";
import type { useSeasonality } from "@/components/company/Seasonality";
import { useIncludeToday } from "@/lib/viewPrefs";
import type { EntityHistoryRead } from "./useEntityHistory";
import { ChartControls, TradesSpan } from "./EntityChart";
import { EntityHead, ReadPrice } from "./EntityHead";

/**
 * When the price beside the name is from: "Intraday 10:59 AM ET" in the regular session, else the
 * close the change ends on ("Close Oct 9"), or a quote from before that close with its time.
 */
function PriceTime({ ticker }: { ticker: string }) {
  const { t } = useTranslation();
  const data = useStockToday(ticker).data;
  if (data?.price == null) return null;
  const today = data.today;
  // Only an intraday price can lag; a close is final (a stale after-hours quote leaves it as is).
  const delayed = today.mode === "intraday" && today.delayed;
  const when = today.mode === "intraday"
    ? t("ui.entity.stock.intraday", { time: formatEt(today.as_of, { date: false }) })
    : data.quoted_at
      ? t("ui.entity.stock.quoted", { time: formatEt(data.quoted_at, { date: false }) })
      : t("ui.entity.stock.close", { day: formatDay(today.end_date) });
  const tip = [delayed && tm(data.reason),
    data.fetched_at && t("ui.time.local", { time: formatLocal(data.fetched_at) })].filter(Boolean).join(" · ");
  return (
    <span data-price-time title={data.quoted_at ? t("ui.entity.stock.quoted_tip") : tip}
      className={cn("whitespace-nowrap", delayed && "text-warn")}>
      {delayed ? t("ui.entity.stock.delayed", { when }) : when}
    </span>
  );
}

/** The latest trade of the night, or the pre-market or after-hours price of a watched stock:
 * what the regular price beside it does not say yet. */
function OtherHours({ ticker }: { ticker: string }) {
  const { t } = useTranslation();
  const today = useStockToday(ticker).data;
  const board = useWatchBoard(false).data;
  const item = board?.items.find((row) => row.ticker === tickerKey(ticker));
  const overnight = today?.overnight;
  const night = overnightTrade(overnight, today?.currency);
  if (overnight && !night) return (
    <Tag data-stock-overnight={overnight.state}><Moon aria-hidden />{t(`ui.overnight.${overnight.state}`)}</Tag>
  );
  const extended = item && !overnight ? extendedLine(item, board!.period) : null;
  const shown = night ?? extended;
  if (!shown) return null;
  return (
    <span data-stock-overnight={night ? "trade" : undefined} data-stock-extended={night ? undefined : ""}
      title={shown.title}
      className="inline-flex shrink-0 items-baseline gap-x-1.5 text-foreground whitespace-nowrap">
      <span className="inline-flex items-center gap-1 self-center text-muted-foreground">
        {night && <Moon className="size-3" aria-hidden />}
        {night ? overnight!.ended ? t("ui.overnight.ended", { time: night.time }) : t("ui.overnight.label")
          : extended!.label}
      </span>
      <span className="font-semibold tabular-nums">{shown.price}</span>
      <span className={`tabular-nums ${shown.tone}`}>{shown.change}</span>
      {night && !overnight!.ended && <span className="text-muted-foreground tabular-nums">{night.time}</span>}
    </span>
  );
}

/** When the price is from, and the price outside the regular session beside it. */
export function PriceNote({ ticker }: { ticker: string }) {
  return <><PriceTime ticker={ticker} /><OtherHours ticker={ticker} /></>;
}

/**
 * A stock's price with today's change, both the server's; new quotes come from the shared stock
 * quote request, so the header adds no other kind of request. Without a price it says so in a few
 * words, with the reason on hover. The line keeps its height while it is read.
 */
export function StockPrice({ ticker }: { ticker: string | null | undefined }) {
  const { t } = useTranslation();
  const query = useStockToday(ticker);
  const request = useStockQuotes(ticker ? [ticker] : [], [["stock-today", ticker ?? ""]]);
  const data = query.data;
  if (!data) {
    if (ticker === null) return null;
    return query.error ? (
      <span role="alert" data-stock-price="error" className="inline-flex items-center gap-2 text-body text-destructive">
        {t("ui.entity.stock.quote_error")}
        <RetryButton retry={() => void query.refetch()} retrying={query.isFetching} />
      </span>
    ) : <Skeleton data-stock-price="loading" className="h-[0.8em] w-48 self-center" />;
  }
  const { today } = data;
  const state = data.price == null ? "missing" : data.quoted_at ? "quoted" : today.mode;
  return (
    <span data-stock-price={state} className="contents">
      {data.price == null ? (
        <span title={tm(data.reason) || undefined} className="inline-flex items-baseline gap-2">
          <b className="font-semibold">—</b>
          <span className="text-table text-muted-foreground">{t("ui.entity.stock.no_quote")}</span>
        </span>
      ) : <>
        <b className="font-semibold tracking-tight tabular-nums">{formatPrice(data.price, data.currency)}</b>
        <SignedValue value={today.value} as="ratio" digits={2} className="text-block font-semibold" />
      </>}
      {request.error && (
        <span className="inline-flex items-center gap-1 text-table text-warn">
          {t("ui.entity.stock.request_error")}
          <RetryButton retry={request.retry} />
        </span>
      )}
    </span>
  );
}

// The marks written out; the rest are behind "+N".
const SHOWN = 3;

/** "New: …": what the watchlist noted of the stock before this page was opened, each opening its
 * block; none for a guest, who has no watchlist. */
function News({ marks, id }: { marks: readonly Mark[]; id: string }) {
  const { t } = useTranslation();
  if (!useMaySave() || !marks.length) return null;
  const words = (mark: Mark) => tm(mark.text).split("\n");
  const rest = marks.slice(SHOWN);
  return (
    <p data-stock-news className="flex min-w-0 items-baseline gap-x-3.5">
      <span className="sr-only">{t("ui.entity.news")}</span>
      <span className="min-w-0 truncate">
        {marks.slice(0, SHOWN).map((mark, index) => <Fragment key={index}>
          {index > 0 && " · "}
          <Link to={mark.href ?? markHref({ ticker: "", issuer_id: id }, mark.anchor)}
            data-stock-news-mark={mark.kind} title={words(mark).join(" · ")}
            className="transition-colors duration-press hover:text-foreground hover:underline">
            {words(mark)[0]}
          </Link>
        </Fragment>)}
      </span>
      {rest.length > 0 && (
        <Tooltip>
          <TooltipTrigger className="shrink-0 tabular-nums">+{rest.length}</TooltipTrigger>
          <TooltipContent side="bottom" className="block max-w-72">
            {rest.map((mark, index) => <p key={index}>{words(mark).join(" · ")}</p>)}
          </TooltipContent>
        </Tooltip>
      )}
    </p>
  );
}

/** A stock's head: see EntityHead. What the company is (its sector, its SEC number) is in the
 * overview's facts. */
export function StockHead({ read, marks, today, fetch }: {
  read: EntityHistoryRead;
  marks: readonly Mark[];
  today: ReturnType<typeof useSeasonality>["data"];
  /** The SEC button. */
  fetch: ReactNode;
}) {
  const { t } = useTranslation();
  const back = useOriginCrumb();
  const [withToday, setWithToday] = useIncludeToday();
  const { data, history, id, name, nameLoading, code, windows } = read;
  // A company that could not be read has no code to wait for.
  const ticker = data || !history.error ? data?.entity.ticker : null;
  const prices = windows.ticker(ticker);
  const shown = ticker ?? code;
  return (
    <EntityHead back={back} name={nameLoading ? <Skeleton className="h-5 w-44" /> : name}
      marks={<>
        {shown && <span data-stock-code className="tabular-nums">{shown}</span>}
        <IndexMarks indexes={data?.entity.indexes} />
        {ticker && <WatchStar ticker={ticker} className="touch-hit -mx-1 -my-1 [--touch-hit-x:7px] [--touch-hit-y:7px]" />}
        {ticker && <OtherClasses ticker={ticker} others={data?.entity.other_classes} />}
        {prices && !prices.confirmed && prices.status === "ready"
          && <Tag title={t("ui.entity.pending_tip")}>{t("ui.entity.pending")}</Tag>}
      </>}
      time={ticker && <><PriceNote ticker={ticker} /><TickerMarks ticker={ticker} /></>}
      price={<ReadPrice format={(value) => formatPrice(value)}><StockPrice ticker={ticker} /></ReadPrice>}
      news={<News marks={marks} id={id} />}
      controls={<ChartControls />}
      actions={<>
        <TradesSpan />
        <TodayChip control today={today?.today} on={withToday} onChange={setWithToday}
          refreshing={!!today?.refreshing} />
        <EntitySlot name="actions" />
        {fetch}
      </>} />
  );
}
