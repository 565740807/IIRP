import {
  useEffect, useRef, useState, type ComponentProps, type MouseEvent, type ReactNode,
} from "react";
import { useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Check, Pencil } from "lucide-react";
import { useFirstScreenReady } from "@/lib/firstScreen";
import { useStockQuotes, useVisibleStocks } from "@/lib/insiderOverview";
import {
  setRailOpen, togglesRail, useRail, useRailSector, useRailSort, type RailSort,
} from "@/lib/viewPrefs";
import {
  BOARD_KEY, byChange, inOrder, inSector, sectorCounts, useBoardAhead, useRemoving, useWatchOrder,
  withShownOrder, type BoardItem,
} from "@/lib/watchlist";
import { useWatchMarks } from "@/lib/watchMarks";
import { stockHref } from "@/lib/watchlistSignals";
import { useHoverPrefetch, useIdlePrefetch } from "@/lib/watchPrefetch";
import { IconButton } from "@/components/ui/icon-button";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { RetryButton } from "@/components/ui/states";
import { WatchlistAddButton } from "./WatchlistAdd";
import { EmptyRail, RailFooter, RailHead, RailToggle } from "./RailHead";
import { useRailRemove } from "./RailRemove";
import { RailRow } from "./RailRow";
import { RailSectors } from "./RailSectors";

export { RailToggle } from "./RailHead";

type Sortable = typeof import("./RailSortable")["SortableRows"];

/**
 * Dragging (and its library) loads once the rows list the reader's order; until then, or if it
 * fails to load (a newer build reloads the page), the rows show without handles.
 */
function useSortableRows(wanted: boolean) {
  const [rows, setRows] = useState<{ Rows: Sortable } | null>(null);
  useEffect(() => {
    if (!wanted || rows) return;
    let current = true;
    import("./RailSortable").then((module) => {
      if (current) setRows({ Rows: module.SortableRows });
    }, () => undefined);
    return () => { current = false; };
  }, [wanted, rows]);
  return rows?.Rows ?? null;
}

/** An open window that is not the drawer itself. */
const OTHER_WINDOW = "[role=dialog][data-state=open]:not([data-watchlist-rail], [data-watchlist-rail] *)";

/** The "[" key shows the watched stocks or puts them away. */
function useToggleKey(open: boolean) {
  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      // Under another window (the settings, a larger view) no drawer opens over it.
      if (!togglesRail(event) || document.querySelector(OTHER_WINDOW)) return;
      event.preventDefault();
      setRailOpen(!open);
    };
    document.addEventListener("keydown", press);
    return () => document.removeEventListener("keydown", press);
  }, [open]);
}

/** Rows that cannot be dragged: sorted by change, or until dragging loads. */
function PlainRows({ items, row }: { items: readonly BoardItem[]; row: (item: BoardItem) => ReactNode }) {
  const { t } = useTranslation();
  return (
    <ul aria-label={t("ui.watchlist.rail.label")}>
      {items.map((item) => <li key={item.ticker} className="group relative">{row(item)}</li>)}
    </ul>
  );
}

/**
 * The watched stocks, in the reader's order (dragged into place) or by today's change, as chosen
 * in the column line, all of them or one sector's, as chosen above it; both choices are remembered
 * in this browser. A row opens the stock's home and the open stock is highlighted; its mark icons
 * (the board's and installed features') open the company page at the block they point to. In the
 * reader's order only rows in view ask for quotes, by change every shown row does, through the
 * page's one shared quote request.
 *
 * Top to bottom: the head (title, count, add, put away), sector filters, the column line, the rows
 * and the footer with the quote time. For fingers the handles and remove buttons show after "Edit"
 * in the head. ``title`` draws the heading, ``opened`` hears that a stock was opened.
 */
function RailPanel({ sort, choose, title: Title, opened }: {
  sort: RailSort;
  choose: (next: RailSort) => void;
  title: (props: ComponentProps<"h2">) => ReactNode;
  opened: () => void;
}) {
  const { t } = useTranslation();
  const { pathname } = useLocation();
  const { board, marks: marksOf } = useWatchMarks();
  const list = useRef<HTMLDivElement>(null);
  const [editing, setEditing] = useState(false);
  const [chosenSector, chooseSector] = useRailSector();
  const order = useWatchOrder();
  const [orderError, setOrderError] = useState<string | null>(null);
  // While a new order is being saved, a board read that lands meanwhile still carries the
  // old one; the rows keep the new order until the save settles. So too for a removal.
  const removing = useRemoving();
  const listed = (order.isPending && order.variables
    ? inOrder(board.data?.items ?? [], order.variables) : board.data?.items ?? [])
    .filter((item) => !removing.includes(item.ticker));
  const waiting = !board.data && !board.error;
  const sectors = sectorCounts(listed);
  // A sector no watched stock is in any more (its last one was removed) shows every stock.
  const gone = !!board.data && chosenSector !== null
    && !sectors.some((sector) => sector.id === chosenSector);
  const sector = gone ? null : chosenSector;
  useEffect(() => {
    if (gone) chooseSector(null);
  }, [gone, chooseSector]);
  const shown = inSector(listed, sector);
  const period = board.data?.period ?? "closed";
  const items = sort === "change" ? byChange(shown, period) : shown;
  // Moved among the shown rows; the saved order is the whole list's, the hidden rows in place.
  const move = (tickers: string[]) => {
    setOrderError(null);
    order.mutate(withShownOrder(listed.map((item) => item.ticker), tickers),
      { onError: (error) => setOrderError(error.message) });
  };
  const removal = useRailRemove();
  // From the keyboard (a click without a pointer), the focus moves to the next row's link.
  const remove = (item: BoardItem) => (event: MouseEvent) => {
    const at = items.indexOf(item);
    const next = items[at + 1] ?? items[at - 1];
    removal.remove(item.ticker, listed.map((each) => each.ticker));
    if (event.detail === 0 && next) requestAnimationFrame(() => list.current?.querySelector<
      HTMLElement>(`[data-watch-row="${CSS.escape(next.ticker)}"]`)?.focus());
  };
  const row = (item: BoardItem) => <RailRow item={item} period={period} marks={marksOf(item)}
    current={pathname === stockHref(item)} remove={remove(item)} opened={opened} />;
  const prefetch = useHoverPrefetch();
  const draggable = sort === "custom" && items.length > 0;
  const SortableRows = useSortableRows(draggable);
  const DragRows = draggable ? SortableRows : null;
  // The rows are new elements when they gain their drag handles.
  const visible = useVisibleStocks(list, `${!!DragRows}|${items.map((item) => item.ticker).join()}`);
  // Sorting by change compares every shown row, so then every shown row asks for quotes
  // (still one request per refresh point); in list order only the rows in view do. The codes
  // go in list order, so a new sort after a refresh is not a new set of codes.
  const all = inSector(board.data?.items ?? [], sector).map((item) => item.ticker);
  useStockQuotes(sort === "change" ? all : visible.symbols, [BOARD_KEY]);
  return (
    <div className="group/rail flex min-h-0 flex-1 flex-col" data-editing={editing || undefined}
      aria-busy={board.data?.snapshotStale || undefined}>
      <div className="flex min-h-control items-center gap-1.5 py-2 pr-2 pl-4">
        <Title className="text-block font-semibold">{t("ui.watchlist.rail.title")}</Title>
        {board.data && <span className="text-caption text-muted-foreground tabular-nums" data-watchlist-count>{listed.length}</span>}
        {board.data?.snapshotStale && <span data-page-updating className="text-caption text-muted-foreground">{t("ui.wait.updating")}</span>}
        <span className="ml-auto" />
        <WatchlistAddButton />
        {listed.length > 0 && <IconButton label={t(`ui.watchlist.rail.${editing ? "edit_done" : "edit"}`)} pressed={editing}
          data-watchlist-edit onClick={() => setEditing(!editing)} className="hidden touch-input:inline-grid">
          {editing ? <Check /> : <Pencil />}</IconButton>}
        <RailToggle />
      </div>
      {/* What stands over and under the rows keeps its place while they are read. */}
      {(listed.length > 0 || waiting) && <RailSectors sectors={sectors} chosen={sector} choose={chooseSector} />}
      {(items.length > 0 || waiting) && <RailHead sort={sort} choose={(next) => {
        setOrderError(null);
        choose(next);
      }} />}
      {removal.notice}
      {orderError && (
        <p role="alert" data-watchlist-order-error className="border-b px-4 py-1.5 text-caption text-destructive">
          {t("ui.watchlist.rail.order_failed", { reason: orderError })}
        </p>
      )}
      <div ref={list} className="min-h-0 flex-1 overflow-y-auto px-1.5 py-1" data-watchlist-rows {...prefetch}>
        {board.error && !board.data ? (
          <p role="alert" className="flex flex-wrap items-center gap-2 px-2 py-3 text-caption text-destructive">
            {t("ui.watchlist.rail.error")}
            <RetryButton retry={() => void board.refetch()} retrying={board.isFetching} />
          </p>
        ) : !board.data ? (
          <div className="space-y-2 px-2 py-2" aria-busy>
            {Array.from({ length: 6 }, (_, index) => <Skeleton key={index} className="h-9 w-full" />)}
          </div>
        ) : !items.length ? <EmptyRail />
          : DragRows ? (
            <DragRows items={items} label={t("ui.watchlist.rail.label")} row={row} move={move} />
          ) : <PlainRows items={items} row={row} />}
      </div>
      {board.data && listed.length > 0 ? <RailFooter board={board.data} />
        : waiting && <div className="border-t px-4 py-1.5 text-caption"><Skeleton className="h-[1lh]" /></div>}
    </div>
  );
}

/**
 * The watched stocks of every page (``RailPanel``): beside it in a wide window, until put away; in
 * a compact one a drawer over it, which closes when a stock is opened. Put away in a wide window,
 * neither the board nor the features' marks are read here; for the drawer the board is, once. On
 * the home page every watched company's overview is read ahead, in the rows' order, once something
 * has read the board.
 */
export function WatchlistRail() {
  const { t } = useTranslation();
  const { pathname } = useLocation();
  const { compact, open } = useRail();
  const [sort, choose] = useRailSort();
  useToggleKey(open);
  // Whatever leads to another page, also the browser's back, closes the drawer.
  useEffect(() => { if (compact) setRailOpen(false); }, [pathname, compact]);
  const ready = useFirstScreenReady();
  // The drawer opens with its stocks: they are read once, after the page's first screen.
  useBoardAhead(compact && ready);
  const { board } = useWatchMarks(false);
  const period = board.data?.period ?? "closed";
  const listed = board.data?.items ?? [];
  useIdlePrefetch((sort === "change" ? byChange(listed, period) : listed)
    .flatMap((item) => item.issuer_id ? [item.issuer_id] : []), ready && pathname === "/");
  const label = t("ui.watchlist.rail.label");
  if (compact) {
    return (
      <Sheet open={open} onOpenChange={setRailOpen}>
        <SheetContent side="left" width="var(--rail-drawer-w)" belowBar showCloseButton={false} aria-describedby={undefined}
          id="watchlist-rail" data-watchlist-rail="drawer" aria-label={label} tabIndex={-1}
          // The panel itself takes the focus, so no button's hint opens with it.
          onOpenAutoFocus={(event) => { event.preventDefault(); (event.currentTarget as HTMLElement).focus(); }}
          // It has no trigger of its own to give the focus back to.
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            document.querySelector<HTMLElement>('[data-rail-toggle="bar"]')?.focus();
          }}
          className="gap-0 rounded-r-block border-r-0 bg-rail outline-none">
          <RailPanel sort={sort} choose={choose} title={SheetTitle} opened={() => setRailOpen(false)} />
        </SheetContent>
      </Sheet>
    );
  }
  if (!open) return null;
  return (
    <aside aria-label={label} data-watchlist-rail="beside" id="watchlist-rail"
      className="sticky top-topbar flex h-[calc(100vh-var(--topbar-h))] w-rail shrink-0 flex-col bg-rail">
      <RailPanel sort={sort} choose={choose} title={Heading} opened={() => undefined} />
    </aside>
  );
}

const Heading = (props: ComponentProps<"h2">) => <h2 {...props} />;
