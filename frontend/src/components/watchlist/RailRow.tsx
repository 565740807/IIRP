import type { MouseEvent, ReactElement } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { directionClass, formatEt, formatPrice, formatSignedRatio } from "@/lib/format";
import { readableCase } from "@/lib/insider";
import {
  extendedLine, overnightQuote, rowChange, type BoardItem, type WatchBoard,
} from "@/lib/watchlist";
import { stockHref } from "@/lib/watchlistSignals";
import { cn } from "@/lib/utils";
import { Sparkline } from "@/components/ui/sparkline";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { CodeLine, type RowMarks } from "./RailMarks";
import { RemoveButton } from "./RailRemove";

// Name and code, the last forty closes, price and change: the column line and every row share
// these columns, after room on the left for the drag handle. For fingers, a list being edited has
// its larger handles and remove buttons at the sides, and no lines.
export const COLUMNS = cn("grid grid-cols-[minmax(0,1fr)_var(--rail-line)_var(--rail-price)]",
  "items-center gap-x-1.5 pr-2 pl-4 touch-input:group-data-editing/rail:[--rail-line:0px]",
  "touch-input:group-data-editing/rail:px-12");
// An overnight price up to "$999.99" has its mark before it; a longer one has it on a small line
// above, so the column keeps its width.
const NIGHT_FITS = "$999.99".length;
const NAME = "line-clamp-2 min-w-0 self-end font-semibold break-words";

/** The stopped note is the row's description: shown on hover and on keyboard focus, and read out. */
function QuietNote({ children }: { children: ReactElement }) {
  const { t } = useTranslation();
  return (
    <Tooltip>
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipContent side="right" className="max-w-60">{t("ui.watchlist.rail.quiet_tip")}</TooltipContent>
    </Tooltip>
  );
}

/** The price, or in the overnight hours the overnight trade's with its mark. */
function Price({ item, period }: { item: BoardItem; period: WatchBoard["period"] }) {
  const { t } = useTranslation();
  const { quote } = item;
  const night = overnightQuote(item, period);
  if (!night) {
    return <span className="self-end text-right" data-watch-price title={quote.as_of ? formatEt(quote.as_of) : undefined}>
      {quote.price == null ? "—" : formatPrice(quote.price, quote.currency)}</span>;
  }
  const stacked = night.price.length > NIGHT_FITS;
  return (
    <span title={night.title} data-watch-price data-watch-overnight={item.ticker}
      className={cn("flex self-end justify-self-end whitespace-nowrap", stacked ? "flex-col items-end" : "items-baseline gap-0.5")}>
      <span className="text-xs leading-4 text-muted-foreground" aria-label={t("ui.overnight.label")} data-watch-overnight-mark>
        <span aria-hidden>{t("ui.watchlist.rail.overnight_mark")}</span></span>
      {night.price}
    </span>
  );
}

/**
 * One watched stock's row: its name over its code and marks, a small line of its last forty
 * closes (colored by its two ends), and its price over today's change in the up / down colors (in
 * the overnight hours the overnight trade's, its time, session and source on hover). In the
 * extended hours a line under them has the pre-market or after-hours price and its change. The
 * row is one link to the stock's home; the mark icons are links of their own in a layer over its
 * code line, and the drag handle and the remove button sit beside it in the list item.
 */
export function RailRow({ item, period, current, marks: all, remove, opened }: {
  item: BoardItem;
  period: WatchBoard["period"];
  current: boolean;
  marks: RowMarks;
  remove: (event: MouseEvent) => void;
  opened: () => void;
}) {
  // The overnight trade's change when there is one: the change the panel also sorts by.
  const change = rowChange(item, period);
  const name = item.name ? readableCase(item.name, item.ticker) : null;
  const extended = extendedLine(item, period);
  // A stock whose prices stopped has no recent line; its note and marks take the room.
  const wide = item.quiet && "col-span-2";
  // Beside the note there is room for two icons; the hover of either lists every mark.
  const marks = item.quiet ? { ...all, shown: all.shown.slice(0, 2) } : all;
  const link = (
    <Link to={stockHref(item)} data-quote-symbol={item.ticker} data-watch-row={item.ticker}
      data-prefetch-company={item.issuer_id} onClick={opened}
      aria-current={current ? "page" : undefined}
      className={cn(COLUMNS, "rounded-lg py-1.5 text-table leading-4.5 tabular-nums outline-none touch-input:py-2.5 touch-input:leading-5",
        "focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
        current ? "bg-popover shadow-xs" : "group-hover:bg-muted")}>
      <span data-watch-name title={name ?? undefined} className={cn(NAME, wide)}>{name ?? item.ticker}</span>
      {!item.quiet && <span className="row-span-2 touch-input:group-data-editing/rail:invisible">
        <Sparkline values={item.trend?.closes ?? []} /></span>}
      <Price item={item} period={period} />
      <span className={cn("min-w-0 self-start", wide)}><CodeLine item={item} named={!!name} marks={marks} part="text" /></span>
      <span className={cn("self-start justify-self-end text-caption leading-4 font-semibold", directionClass(change))}
        data-watch-change={item.ticker}>
        {formatSignedRatio(change, 2)}
      </span>
      {extended && (
        // Its own columns: the session with its time is longer than the name's.
        <span className="col-span-3 flex justify-between gap-1 text-caption leading-4 text-muted-foreground">
          <span className="min-w-0 truncate" title={extended.title} data-watch-extended={item.ticker}>{extended.label}</span>
          <span className="ml-auto">{extended.price}</span>
          <span className={cn("min-w-13 text-right", extended.tone)}>{extended.change}</span>
        </span>
      )}
    </Link>
  );
  return (
    <>
      {item.quiet ? <QuietNote>{link}</QuietNote> : link}
      {marks.shown.length > 0 && (
        // The same columns over the row, so the icons sit where the code line left their room.
        <span data-watch-marks={item.ticker} onClick={opened} className={cn(COLUMNS, "pointer-events-none absolute inset-0",
          "py-1.5 text-table leading-4.5 touch-input:py-2.5 touch-input:leading-5")}>
          <span aria-hidden className={cn(NAME, wide, "invisible")}>{name ?? item.ticker}</span>
          <span className={cn("col-start-1 row-start-2 min-w-0 self-start", wide)}>
            <CodeLine item={item} named={!!name} marks={marks} part="icons" /></span>
          {extended && <span aria-hidden className="invisible col-start-1 row-start-3 text-caption leading-4">·</span>}
        </span>
      )}
      <RemoveButton ticker={item.ticker} remove={remove} />
    </>
  );
}
