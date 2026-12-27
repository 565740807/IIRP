import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Moon } from "lucide-react";
import { decodeMessage, tm } from "@/i18n";
import { useMaySave } from "@/lib/access";
import { directionClass, formatPrice, formatSignedRatio } from "@/lib/format";
import { readableCase } from "@/lib/insider";
import { useStockQuotes } from "@/lib/insiderOverview";
import { sourceContext } from "@/lib/navigation";
import { useReaches } from "@/lib/pageWidth";
import { cn } from "@/lib/utils";
import {
  BOARD_KEY, extendedLine, overnightQuote, rowChange, useSeenAll, type BoardItem, type WatchBoard,
} from "@/lib/watchlist";
import { useWatchMarks } from "@/lib/watchMarks";
import {
  changedFirst, changesOf, isNews, leadingMark, markHref, stockHref, type Mark,
} from "@/lib/watchlistSignals";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ReadState } from "@/components/ui/read-state";
import { Sparkline } from "@/components/ui/sparkline";
import { RefreshError } from "@/components/ui/states";
import { Tag } from "@/components/ui/tag";

// How long the modules' marks are waited for before the list says that there is nothing.
const WAIT_MS = 6_000;
// From this width, for letters of this size, the reasons stand beside the stock; in a narrower list
// they have the line under it.
const BESIDE = 430;
const TEXT = 13;

const hrefOf = (item: BoardItem, mark: Mark) => mark.href ?? markHref(item, mark.anchor);

// The board's own marks in fewer words: what their kind's name beside them does not say.
const BRIEF: Record<string, string> = {
  "watchlist.mark.move": "ui.home.changes.move",
  "watchlist.mark.earnings": "ui.home.changes.earnings",
  "watchlist.mark.earnings_expected": "ui.home.changes.earnings_expected",
  "watchlist.mark.insider": "ui.home.changes.insider",
};

/** A mark's first line, brief where it has a brief wording, and how many lines follow. */
function words(mark: Mark) {
  const message = decodeMessage(mark.text);
  const brief = message && BRIEF[message.code];
  const [first, ...more] = tm(brief ? JSON.stringify({ ...message, code: brief }) : mark.text).split("\n");
  return { text: first, more: more.length };
}

/** One reason a stock is listed: what kind, in a few words, and "New" since the stock was last
 * seen; it leads to its block of the stock's page. */
function Reason({ item, mark }: { item: BoardItem; mark: Mark }) {
  const { t } = useTranslation();
  const location = useLocation();
  const { text, more } = words(mark);
  const label = mark.label ?? t(`ui.home.changes.kind.${mark.kind}`);
  return (
    <li className="leading-snug" data-change={mark.kind} data-layout-ok="one sentence that wraps, with its tag at the end">
      <span className="mr-1.5 text-caption text-muted-foreground">{label}</span>
      <Link to={hrefOf(item, mark)} state={sourceContext(location)} title={tm(mark.text)}
        className="underline-offset-3 wrap-break-word hover:underline">{text}</Link>
      {more > 0 && <span className="ml-1 text-caption text-muted-foreground" title={tm(mark.text)}>+{more}</span>}
      {isNews(mark) && <Tag tone="strong" className="ml-1.5" data-change-new>{t("ui.home.changes.new")}</Tag>}
    </li>
  );
}

/** The price and change a watched stock shows now: the overnight trade in its hours, with the
 * pre-market or after-hours price under them. */
function Price({ item, period }: { item: BoardItem; period: WatchBoard["period"] }) {
  const { t } = useTranslation();
  const night = overnightQuote(item, period);
  const change = rowChange(item, period);
  const extended = extendedLine(item, period);
  return (
    <span className="grid shrink-0 justify-items-end tabular-nums" title={night?.title}>
      <span className="inline-flex items-center gap-1">
        {night && <Moon className="size-2.5 text-muted-foreground" aria-label={t("ui.overnight.label")} />}
        {night?.price ?? (item.quote.price == null ? "—" : formatPrice(item.quote.price, item.quote.currency))}</span>
      <span className={directionClass(change)}>{formatSignedRatio(change, 2)}</span>
      {extended && <span className="text-caption text-muted-foreground" title={extended.title}>
        {extended.label} <span className={extended.tone}>{extended.change}</span></span>}
    </span>
  );
}

type Row = { item: BoardItem; marks: readonly Mark[] };

function ChangeRow({ row: { item, marks }, period, beside }: {
  row: Row; period: WatchBoard["period"]; beside: boolean;
}) {
  const { t } = useTranslation();
  const state = sourceContext(useLocation());
  const lead = leadingMark(marks);
  // For a finger the row is one target, over its links; they stay for a mouse, the keyboard and
  // a screen reader.
  const under = "touch-input:pointer-events-none";
  return (
    <li className={cn("relative flex items-center gap-x-3 gap-y-1 border-t py-2 first:border-t-0", !beside && "flex-wrap")}
      data-changed-stock={item.ticker}>
      <Link to={hrefOf(item, lead)} state={state} tabIndex={-1} aria-hidden data-row-link
        className="absolute inset-0 hidden touch-input:block" />
      <span className={cn(beside ? "w-[7.5em] shrink-0" : "w-0 flex-1", under)}>
        <Link to={stockHref(item)} state={state} className="font-semibold wrap-break-word hover:underline">
          {item.name ? readableCase(item.name, item.ticker) : item.ticker}</Link>
        <span className="block text-caption text-muted-foreground">{item.ticker}
          {item.quiet && <Tag tone="warn" className="ml-1.5" title={t("ui.watchlist.rail.quiet_tip")}>
            {t("ui.watchlist.rail.quiet")}</Tag>}</span>
      </span>
      <Sparkline values={item.trend?.closes ?? []} width={48} />
      <ul className={cn("min-w-0 space-y-0.5", beside ? "flex-1" : "order-last basis-full", under)}>
        {marks.map((mark, index) => <Reason key={index} item={item} mark={mark} />)}
      </ul>
      <Price item={item} period={period} />
    </li>
  );
}

function ChangeList({ rows, period }: { rows: readonly Row[]; period: WatchBoard["period"] }) {
  const { t } = useTranslation();
  const list = useRef<HTMLUListElement>(null);
  const beside = useReaches(list, BESIDE, TEXT);
  return (
    <ul ref={list} aria-label={t("ui.home.changes.title")}>
      {rows.map((row) => <ChangeRow key={row.item.ticker} row={row} period={period} beside={beside} />)}
    </ul>
  );
}

/** Whether a while has passed: a module that cannot be read never answers. */
function useWaited() {
  const [waited, setWaited] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setWaited(true), WAIT_MS);
    return () => window.clearTimeout(timer);
  }, []);
  return waited;
}

function Changes() {
  const { t } = useTranslation();
  const { board, marks, settled } = useWatchMarks();
  const waited = useWaited();
  const seen = useSeenAll();
  const items = board.data?.items ?? [];
  const rows = changedFirst(items.map((item): Row => ({ item, marks: changesOf(marks(item).all) })));
  const news = rows.reduce((sum, row) => sum + row.marks.filter(isNews).length, 0);
  // The side panel asks for these too while it is open; the page sends one request for both.
  useStockQuotes(items.filter((item) => rows.some((row) => row.item === item)).map((item) => item.ticker), [BOARD_KEY]);
  const asOf = board.data?.as_of;
  return (
    <Card id="changes" title={t("ui.home.changes.title")} scroll bodyClassName="text-table"
      note={rows.length > 0 && [t("ui.home.changes.count", { shown: rows.length, count: items.length }),
        news > 0 && t("ui.home.changes.since", { count: news })].filter(Boolean).join(" · ")}
      actions={news > 0 && asOf && (
        <Button variant="secondary" size="control" disabled={seen.isPending} onClick={() => seen.mutate(asOf)}
          title={t("ui.home.changes.seen_tip")} data-seen-all>{t("ui.home.changes.seen")}</Button>
      )}>
      {seen.error && <p className="mb-1.5 text-caption"><RefreshError error={seen.error} className="text-destructive" /></p>}
      <ReadState read={board} skeleton="list" fill pending={items.length > 0 && !rows.length && !settled && !waited}
        empty={() => !items.length ? { title: t("ui.home.changes.no_stocks"), reason: t("ui.watchlist.filter.empty") }
          : !rows.length && { title: t("ui.home.changes.none"), reason: t("ui.home.changes.none_reason") }}>
        {(data) => <ChangeList rows={rows} period={data.period} />}
      </ReadState>
    </Card>
  );
}

/**
 * The watched stocks with something to notice, each with its reasons: the board's own (a big
 * move, earnings within a week, Insider trades since the stock was last seen) and the installed
 * modules'. Not for a guest without an identity, who has no list.
 */
export function ChangesCard() {
  return useMaySave() ? <Changes /> : null;
}
