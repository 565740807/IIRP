import { useEffect, useMemo, useRef, useState } from "react";
import { LoaderCircle } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { tm } from "@/i18n";
import type { Schemas } from "@/lib/api-client";
import { formatDay, formatEt, formatLocal } from "@/lib/format";
import { useStockQuotes } from "@/lib/insiderOverview";
import { useStockToday, type Overnight } from "@/lib/overnight";
import { useWatchBoard } from "@/lib/watchlist";
import { homeQuery } from "@/lib/queries";
import { indexFuturesTrading } from "@/lib/marketHours";
import { useDisplaySettings } from "@/lib/display";
import { usePageVisible, useRefresh, useRefreshIntervals } from "@/lib/refresh";

/**
 * What the market strips read and say, apart from how they are laid out: the quotes of the
 * instruments chosen in the settings, whether the market is live, closed, updating or delayed,
 * and the overnight trades of the indexes' ETFs. Every place that uses them shares the same reads.
 */
export type Quote = Schemas["HomeQuote"];

// The index tiles that show their ETF's overnight trade, and the ETF.
const NIGHT_ETFS: Record<string, string> = { "^GSPC": "SPY", "^NDX": "QQQ" };

/** In the overnight hours (as the watchlist board says), SPY's and QQQ's overnight trading for
 * the index tiles, asked through the shared stock quote request; nothing at other times. */
export function useNightEtfs(on: boolean) {
  const spy = useStockToday(on ? "SPY" : null);
  const qqq = useStockToday(on ? "QQQ" : null);
  useStockQuotes(on ? ["QQQ", "SPY"] : [], [["stock-today", "SPY"], ["stock-today", "QQQ"]]);
  const found: Record<string, Overnight | null | undefined> = { SPY: spy.data?.overnight, QQQ: qqq.data?.overnight };
  return (symbol: string): [string, Overnight | null | undefined] | undefined =>
    on && NIGHT_ETFS[symbol] ? [NIGHT_ETFS[symbol], found[NIGHT_ETFS[symbol]]] : undefined;
}

/**
 * Delayed quotes grouped by reason: one sentence when they share it
 * ("5 quotes delayed: …"), otherwise one group per reason with its names.
 */
function delayGroups(delayed: Quote[]) {
  const groups = new Map<string, string[]>();
  for (const quote of delayed) {
    const reason = tm(quote.reason);
    groups.set(reason, [...(groups.get(reason) ?? []), tm(quote.name)]);
  }
  return [...groups.entries()].map(([reason, names]) => ({ reason, names }));
}

/** The status line's parts: whether the market is live, closed, updating or delayed, and when the
 * quotes were updated (local time and which quotes are late on hover). */
export function useStatusParts(quotes: Quote[], updating: boolean) {
  const { t } = useTranslation();
  // From 20:00 before a session to 04:00 the market trades overnight: not "closed" (the side
  // panel's read, when it has one; never a request of its own).
  const night = useWatchBoard(false).data?.period === "overnight";
  const delayed = quotes.filter((quote) => quote.freshness === "delayed");
  // Open or closed refers to the US stock market (S&P 500 session), not VIX or gold hours.
  const reference = quotes.find((quote) => quote.symbol === "^GSPC") ?? quotes[0];
  const updated = quotes.map((quote) => quote.fetched_at).filter(Boolean).sort().at(-1);
  if (!reference) return null;
  const closed = reference.freshness === "closed" || (reference.freshness !== "live" && reference.market_open === false);
  const groups = delayGroups(delayed);
  const delayedText = groups.length === 1
    ? t("ui.market.delayed_all", { count: delayed.length, reason: groups[0]?.reason })
    : t("ui.market.delayed_some", { count: delayed.length });
  const state = updating && delayed.length ? (
    <span className="inline-flex items-center gap-1.5">
      <LoaderCircle className="size-3 motion-safe:animate-spin" aria-hidden />
      {t("ui.market.updating")}
    </span>
  ) : delayed.length ? (
    // Narrower than 1536 px a long reason is cut, whole on hover, so the line keeps to one line.
    <span className="inline-flex min-w-0 max-w-96 items-center gap-1.5 rounded bg-warn-soft px-1.5 py-0.5 font-medium text-warn 2xl:max-w-none"
      title={delayedText} data-market-delayed>
      <span className="size-1.5 shrink-0 rounded-full bg-warn motion-safe:animate-breathe" aria-hidden />
      <span className="truncate">{delayedText}</span>
    </span>
  ) : closed ? (
    <span>{t(night ? "ui.market.overnight" : "ui.market.closed", { day: formatDay(reference.as_of, { year: false }) })}</span>
  ) : (
    <span className="inline-flex items-center gap-1.5">
      <span className="size-1.5 rounded-full bg-ok" aria-hidden />
      {t("ui.market.live")}
    </span>
  );
  const time = updated && t("ui.market.updated", { time: formatEt(updated) });
  // Which quotes are late and since when.
  const late = updated && <>
    <p>{t("ui.time.local", { time: formatLocal(updated) })}</p>
    {!updating && groups.length > 1 && groups.map((group) => (
      <p key={group.reason}>{t("ui.market.delay_group", { names: group.names.join(t("format.list_separator")), reason: group.reason })}</p>
    ))}
    {!updating && delayed.length > 0 && (
      <p>{t("ui.market.last_updated", { time: formatEt(delayed.map((quote) => quote.fetched_at).filter(Boolean).sort()[0]) })}</p>
    )}
  </>;
  return { state, time, late };
}

/**
 * Until the first update after opening has finished, saved quotes may look
 * delayed only because nobody has asked for new ones yet; show "Updating…".
 */
function useFirstUpdate(fetching: boolean) {
  const { refreshing } = useRefresh();
  const seen = useRef(false);
  const [done, setDone] = useState(false);
  useEffect(() => {
    if (refreshing) seen.current = true;
    else if (seen.current && !fetching) setDone(true);
  }, [refreshing, fetching]);
  // A check that never starts (offline service) must not keep the spinner forever.
  useEffect(() => {
    const timer = window.setTimeout(() => setDone(true), 20_000);
    return () => window.clearTimeout(timer);
  }, []);
  return !done;
}

/** The clock, re-read every minute: futures appear and disappear with their hours. */
function useMinute() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

/** The strip's quotes, read again while the page is visible; index futures only while they trade
 * outside US stock hours. ``updating``: the first update after opening is not over yet. */
export function useStripQuotes() {
  const visible = usePageVisible();
  const intervals = useRefreshIntervals();
  const query = useQuery({
    ...homeQuery,
    refetchInterval: visible ? intervals.home_poll_seconds * 1000 : false,
  });
  const display = useDisplaySettings();
  const now = useMinute();
  const offHours = useMemo(
    () => new Set((display.data?.instruments ?? []).filter((item) => item.off_hours_only).map((item) => item.symbol)),
    [display.data],
  );
  const quotes = (query.data?.market ?? []).filter((quote) => !offHours.has(quote.symbol) || indexFuturesTrading(now, quote.source_time));
  const updating = useFirstUpdate(query.isFetching);
  return { query, quotes, updating };
}
