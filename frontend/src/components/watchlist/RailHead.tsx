import type { ComponentProps, MouseEvent } from "react";
import { useTranslation } from "react-i18next";
import { ArrowDown, ArrowUpDown, PanelLeft, PanelLeftClose, Undo2 } from "lucide-react";
import { useSandbox } from "@/lib/access";
import { formatEt } from "@/lib/format";
import { setRailOpen, useRail, type RailSort } from "@/lib/viewPrefs";
import { etDay, type WatchBoard } from "@/lib/watchlist";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { COLUMNS } from "./RailRow";
import { WatchlistAddForm } from "./WatchlistAdd";

/** A head-line button with its explanation on hover and keyboard focus. */
function HeadButton({ tip, className, ...props }: ComponentProps<typeof Button> & { tip: string }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button variant="ghost" size="xs" {...props}
          className={cn("h-auto gap-0.5 px-0 py-0.5 text-caption font-normal hover:bg-transparent touch-input:min-h-control", className)} />
      </TooltipTrigger>
      <TooltipContent side="bottom" className="max-w-60">{tip}</TooltipContent>
    </Tooltip>
  );
}

/**
 * The column line, which also sorts: "Change" sorts by today's change (the arrow shows it) and,
 * while it does, "Custom" in place of the name column returns to the reader's own order, the only
 * one that can be dragged.
 */
export function RailHead({ sort, choose }: { sort: RailSort; choose: (next: RailSort) => void }) {
  const { t } = useTranslation();
  const byChange = sort === "change";
  return (
    <div className={cn(COLUMNS, "mx-1.5 border-b text-caption text-muted-foreground")}>
      {byChange ? (
        <HeadButton tip={t("ui.watchlist.rail.sort.custom_tip")} data-rail-sort-custom
          onClick={() => choose("custom")} className="justify-self-start">
          <Undo2 aria-hidden />{t("ui.watchlist.rail.sort.custom")}
        </HeadButton>
      ) : <span>{t("ui.watchlist.rail.column.name")}</span>}
      <span className="whitespace-nowrap touch-input:group-data-editing/rail:invisible" title={t("ui.watchlist.rail.column.trend_tip")}>{t("ui.watchlist.rail.column.trend")}</span>
      <HeadButton aria-pressed={byChange} data-rail-sort-change
        tip={t(`ui.watchlist.rail.sort.${byChange ? "sorted_by_change" : "by_change"}`)}
        onClick={() => choose(byChange ? "custom" : "change")}
        className={cn("justify-self-end", byChange && "font-semibold text-foreground")}>
        {t("ui.watchlist.rail.column.change")}
        {byChange ? <ArrowDown aria-hidden /> : <ArrowUpDown className="opacity-50" aria-hidden />}
      </HeadButton>
    </div>
  );
}

/**
 * Shows or puts away the watched stocks: in their own head while they stand beside the page, and
 * in the top bar (``bar``) while they do not; one choice with the "[" key.
 */
export function RailToggle({ bar = false }: { bar?: boolean }) {
  const { t } = useTranslation();
  const { compact, open } = useRail();
  if (bar ? !compact && open : compact) return null;
  const label = t(`ui.watchlist.rail.${open ? "collapse" : "expand"}`);
  const press = (event: MouseEvent) => {
    setRailOpen(!open);
    // From the keyboard the focus moves on to the button that undoes this one, which is gone now.
    if (event.detail === 0 && !compact) requestAnimationFrame(() => document
      .querySelector<HTMLElement>(`[data-rail-toggle=${bar ? "head" : "bar"}]`)?.focus());
  };
  return (
    <IconButton label={label} title={`${label} · ${t("ui.watchlist.rail.toggle_key")}`} aria-expanded={open}
      aria-controls="watchlist-rail" data-rail-toggle={bar ? "bar" : "head"} onClick={press}>
      {bar ? <PanelLeft /> : <PanelLeftClose />}
    </IconButton>
  );
}

export function EmptyRail() {
  const { t } = useTranslation();
  // A guest's list keeps nothing long-term: it goes with their other saved data.
  const guest = useSandbox();
  return (
    <div className="space-y-2 px-2 py-4 text-caption text-muted-foreground" data-watchlist-empty>
      <p className="text-body font-medium text-foreground">{t("ui.watchlist.rail.empty_title")}</p>
      <p>{t("ui.watchlist.rail.empty_text")}</p>
      <ol className="list-decimal space-y-1 pl-4">
        <li>{t("ui.watchlist.rail.empty_type")}</li>
        <li>{t("ui.watchlist.rail.empty_star")}</li>
        <li>{t("ui.watchlist.rail.empty_paste")}</li>
      </ol>
      <WatchlistAddForm />
      <p>{t(guest ? "ui.watchlist.rail.empty_prices_guest" : "ui.watchlist.rail.empty_prices")}</p>
    </div>
  );
}

/**
 * "After hours · updated 5:14 PM ET" (with the date when that was not today), and the existing
 * "Delayed" mark when a price lags.
 */
export function RailFooter({ board }: { board: WatchBoard }) {
  const { t } = useTranslation();
  const delayed = board.items.some((item) => item.quote.delayed);
  const updated = board.updated_at;
  return (
    <p className="flex items-center gap-1.5 border-t px-4 py-1.5 text-caption text-muted-foreground" data-watchlist-footer>
      {/* One run of text, so a long line wraps between words. */}
      <span className="min-w-0">
        {t(`ui.watchlist.rail.period.${board.period}`)}
        {updated && ` · ${t("ui.watchlist.rail.updated", {
          time: formatEt(updated, { date: etDay(updated) !== etDay(board.as_of) }) })}`}
      </span>
      {delayed && <span className="ml-auto shrink-0 font-medium text-warn">{t("ui.market.delayed")}</span>}
    </p>
  );
}
