import {
  memo, useCallback, useEffect, useId, useImperativeHandle, useLayoutEffect, useMemo, useRef,
  useState, type KeyboardEvent, type MouseEvent, type ReactNode, type Ref, type RefObject,
} from "react";
import { Link, useNavigate, type To } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowDown, ArrowUp } from "lucide-react";
import {
  fitColumns, listLines, nextSort, rowTarget, sortRows, type ListSort, type SortValue,
} from "@/lib/listRows";
import { useRowSlide } from "@/lib/rowSlide";
import { useWheelPageFirst } from "@/lib/tableScroll";
import { revealTruncated } from "@/lib/truncated";
import { cn } from "@/lib/utils";
import { useListDensity } from "@/lib/viewPrefs";
import { useVirtualRows } from "@/lib/virtualRows";
import { InfoTip } from "@/components/ui/info";

export type { ListSort } from "@/lib/listRows";

export type ListColumn<T> = {
  id: string;
  head: ReactNode;
  /** The name in the column settings, for a head that is not plain text. */
  label?: ReactNode;
  /** What the figures are, behind an ⓘ beside the head; it does not sort. */
  info?: ReactNode;
  /** A link or button in it keeps its own click; the rest of the row is one target. */
  cell: (row: T) => ReactNode;
  /** The least width in pixels at the mouse's 13px text; larger text widens it alike. */
  min: number;
  /** Its share of the width left over (1); 0 keeps it at `min`. */
  grow?: number;
  /** 0 always shows; a narrow list drops the highest first (1). The first column always shows. */
  priority?: number;
  /** Stays at the left edge with the first one while a list wider than its place scrolls. */
  stay?: boolean;
  /** Holds the link to the row's page (`href`) instead of the first column. */
  link?: boolean;
  /** Right-aligned figures of equal width. */
  numeric?: boolean;
  /** Wraps, for names; other cells keep to one line and show the rest on hover or a tap. */
  wrap?: boolean;
  /** What the list sorts by; without a value a row stays last. */
  sort?: (row: T) => SortValue;
  /** The first click sorts upwards (names, dates); otherwise the largest come first. */
  asc?: boolean;
  /** Starts in the column settings (useListColumns). */
  hidden?: boolean;
};

const GAP = 14;
const EDGE = 10;
/** The text size the columns' `min` is given at. */
const BASE_TEXT = 13;
/** Rows left below the last one drawn when the next page is asked for. */
const NEAR_END = 5;

const GROUND = "bg-(--list-ground,var(--background))";
const HOVER = "hover:bg-[color-mix(in_oklab,var(--accent)_55%,"
  + "var(--list-ground,var(--background)))]";
const LINE = "grid min-w-full items-center px-2.5";
// On the row's own ground, over the gaps beside it, so that nothing shows through while it stays.
const STAY = "sticky z-[1] self-stretch content-center bg-inherit before:absolute before:-inset-x-2.5 "
  + "before:-inset-y-1 before:-z-1 before:bg-inherit";

type Shown<T> = {
  columns: ListColumn<T>[];
  template: string;
  /** All of them at their least widths, when those are wider than the box. */
  wide: number | null;
  /** How far from the left edge each column that stays does so. */
  left: (number | undefined)[];
};

/** The columns that fit the box, their widths, and whether even those are wider than it. */
function useFit<T>({ box, columns }: {
  box: RefObject<HTMLDivElement | null>; columns: readonly ListColumn<T>[];
}) {
  type Measured = { ids: string; scale: number; wide: boolean };
  const [measured, setMeasured] = useState<Measured | null>(null);
  useLayoutEffect(() => {
    const element = box.current;
    if (!element) return;
    const measure = () => {
      const scale = (parseFloat(getComputedStyle(element).fontSize) || BASE_TEXT) / BASE_TEXT;
      const room = element.clientWidth - 2 * EDGE;
      const fitted = fitColumns(columns.map(({ id, min, priority = 1 }, index) =>
        ({ id, min: min * scale, priority: index ? priority : 0 })), room, GAP);
      const wide = fitted.reduce((sum, { min }) => sum + min + GAP, -GAP) > room;
      const next = { ids: fitted.map(({ id }) => id).join("\n"), scale, wide };
      setMeasured((now) => now && now.ids === next.ids && now.scale === scale && now.wide === wide
        ? now : next);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [box, columns]);
  return useMemo((): Shown<T> | null => {
    if (!measured) return null;
    const ids = measured.ids.split("\n");
    const shown = columns.filter(({ id }) => ids.includes(id));
    const widths = shown.map(({ min }) => Math.round(min * measured.scale));
    let from = 0;
    let staying = measured.wide;
    return {
      columns: shown,
      template: shown.map(({ grow = 1 }, index) =>
        grow ? `minmax(${widths[index]}px, ${grow}fr)` : `${widths[index]}px`).join(" "),
      wide: measured.wide
        ? widths.reduce((sum, width) => sum + width + GAP, 2 * EDGE - GAP) : null,
      left: shown.map(({ stay }, index) => {
        staying &&= !index || !!stay;
        const left = from;
        from += widths[index] + GAP;
        return staying ? left : undefined;
      }),
    };
  }, [columns, measured]);
}

/** A click that opens a link in another tab or window. */
const elsewhere = (event: MouseEvent) =>
  event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button !== 0;
/** What in a row keeps its own click; the link to the row's page is the row's. */
const OWN = "a:not([data-row-link]), button, input, select, label, [role=button], [role=checkbox]";

type RowProps<T> = {
  row: T;
  id: string;
  elementId: string;
  index: number;
  position: number;
  shown: Shown<T>;
  selected: boolean;
  clickable: boolean;
  height: string;
  to?: To;
  linkState?: unknown;
  className?: string;
  measure: (element: HTMLElement | null) => void;
  press: (row: T, id: string, event: MouseEvent) => void;
};

function ListRow<T>({
  row, id, elementId, index, position, shown, selected, clickable, height, to, linkState, className,
  measure, press,
}: RowProps<T>) {
  const linked = to === undefined ? -1 : Math.max(0, shown.columns.findIndex(({ link }) => link));
  return (
    <div ref={measure} role="row" id={elementId} data-row-id={id} data-index={index}
      aria-rowindex={position + 2} aria-selected={clickable ? selected : undefined}
      onClick={(event) => press(row, id, event)}
      style={{ gridTemplateColumns: shown.template, columnGap: GAP }}
      className={cn(LINE, height, "border-b py-1 transition-colors duration-press",
        selected ? "bg-accent" : cn(GROUND, clickable && HOVER), clickable && "cursor-pointer",
        selected && "group-focus-visible/list:outline-2 group-focus-visible/list:-outline-offset-2 "
          + "group-focus-visible/list:outline-ring", className)}>
      {shown.columns.map(({ id: column, cell, numeric, wrap }, place) => {
        const left = shown.left[place];
        const text = wrap ? "min-w-0 break-words" : "min-w-0 truncate";
        const content = place === linked && to !== undefined
          // A real link, for a new tab and for its address; a plain click is the row's.
          ? <Link to={to} state={linkState} tabIndex={-1} draggable={false} data-row-link=""
            className={cn("block", text)}
            onClick={(event) => { if (!elsewhere(event)) event.preventDefault(); }}>
            {cell(row)}
          </Link>
          : cell(row);
        return (
          <div key={column} role="gridcell" data-column={column}
            style={left === undefined ? undefined : { left }}
            className={cn(left === undefined ? text : cn("min-w-0", STAY),
              numeric && "text-right tabular-nums")}>
            {left === undefined ? content : <div className={text}>{content}</div>}
          </div>
        );
      })}
    </div>
  );
}
const Row = memo(ListRow) as typeof ListRow;

function Head<T>({ shown, sort, onSort }: {
  shown: Shown<T>;
  sort: ListSort | null;
  onSort: (column: ListColumn<T>) => void;
}) {
  return (
    <div role="row" aria-rowindex={1}
      style={{ gridTemplateColumns: shown.template, columnGap: GAP }}
      className={cn(LINE, "min-h-control border-b text-caption text-muted-foreground", GROUND)}>
      {shown.columns.map((column, place) => {
        const sorted = sort?.id === column.id
          ? (sort.desc ? "descending" : "ascending") : undefined;
        const Arrow = sorted === "ascending" ? ArrowUp : ArrowDown;
        const left = shown.left[place];
        return (
          <div key={column.id} role="columnheader" aria-sort={sorted}
            style={left === undefined ? undefined : { left }}
            className={cn("min-w-0", column.numeric && "text-right",
              left !== undefined && cn(STAY, "before:inset-y-0"))}>
            <span className={cn("inline-flex max-w-full items-center gap-1",
              column.numeric && "justify-end")}>
              {column.sort ? (
                <button type="button" onClick={() => onSort(column)}
                  className={cn("inline-flex min-h-control min-w-control items-center gap-0.5",
                    "rounded-sm text-inherit transition-colors duration-press hover:text-foreground",
                    "focus-visible:outline-2 focus-visible:outline-ring",
                    column.numeric ? "justify-end text-right" : "text-left",
                    sorted && "text-foreground")}>
                  {column.head}
                  {sorted && <Arrow className="size-3 shrink-0" aria-hidden />}
                </button>
              ) : column.head}
              {column.info && <InfoTip side="bottom">{column.info}</InfoTip>}
            </span>
          </div>
        );
      })}
    </div>
  );
}

/** Rows that belong together under a head of the list's whole width. */
export type ListGroups<T> = {
  of: (row: T) => string;
  /** The head may hold links and buttons; a list that folds gets `toggle` for one of them. */
  head: (key: string,
    group: { rows: readonly T[]; open: boolean; toggle: () => void }) => ReactNode;
  foot?: (key: string, rows: readonly T[]) => ReactNode;
  /** The groups that start folded. The group of the chosen row opens by itself. */
  folded?: (key: string) => boolean;
};

export type DataListHandle = { scrollToTop: () => void };

/**
 * The list of a page: rows with one target each, of which one is chosen and shown in a preview
 * beside it (PreviewPane). Its head stays in view; columns that do not fit go, the least important
 * first; of thousands of rows only those in view are drawn. With the focus in it the arrow keys,
 * Page Up and Down, Home and End choose a row and Enter opens it.
 */
export function DataList<T>({
  label, rows, rowId, columns, selected, onSelect, onOpen, href, linkState, sort, onSort,
  defaultSort = null, serverSorted = false, dense = false, height = "fill", groups, empty, onEnd,
  footer, onVisible, onTop, entering, slide = false, remember, idPrefix, rowClass, className, ref,
}: {
  /** What the list holds, for a screen reader. */
  label: string;
  /** The same array until they change (useMemo). */
  rows: readonly T[];
  rowId: (row: T) => string;
  /** Kept between renders (useMemo, useListColumns): new columns draw every row again. */
  columns: readonly ListColumn<T>[];
  /** The chosen row, kept by the page. */
  selected?: string | null;
  onSelect?: (id: string, how: "click" | "key") => void;
  /** A row was clicked, or Enter pressed on the chosen one (usePreview's `show`). */
  onOpen?: (row: T, how: "click" | "enter") => void;
  /** The row's own page; without `onSelect` and `onOpen` a click goes there. */
  href?: (row: T) => To;
  linkState?: unknown;
  /** The order, kept by the page (null: as the rows come); without `onSort` the list keeps it. */
  sort?: ListSort | null;
  onSort?: (sort: ListSort | null) => void;
  defaultSort?: ListSort | null;
  /** The rows come in the order of `sort` already. */
  serverSorted?: boolean;
  /** Rows of a table's height rather than a list's, until the reader chooses. */
  dense?: boolean;
  /**
   * "fill" takes the height the layout gives and scrolls inside; "fit" is at most as high as the
   * window, the page scrolling first; "page" is as long as its rows and scrolls with the page.
   */
  height?: "fill" | "fit" | "page";
  /** Kept between renders (useMemo). The groups keep the order the rows come in; sorting works
   * within them. */
  groups?: ListGroups<T>;
  empty?: ReactNode;
  /** The last rows come into view: read the next page. */
  onEnd?: () => void;
  footer?: ReactNode;
  /** The rows on screen, each time they change: what only those need can be read for them. */
  onVisible?: (ids: string[]) => void;
  /** The list reached or left its top. */
  onTop?: (atTop: boolean) => void;
  /** A row that has just arrived drops in from above. */
  entering?: (row: T) => boolean;
  /** Rows slide to their new places when the order changes: for a short list that is a ranking. */
  slide?: boolean;
  /** Names the list in this page, to return to the same row on the way back. */
  remember?: string;
  idPrefix?: string;
  rowClass?: (row: T) => string | undefined;
  className?: string;
  ref?: Ref<DataListHandle>;
}) {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const own = useId();
  const box = useRef<HTMLDivElement>(null);
  const head = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const shown = useFit({ box, columns });
  const [density] = useListDensity();
  const compact = density ? density === "compact" : dense;

  const [ownSort, setOwnSort] = useState<ListSort | null>(defaultSort);
  const sorting = onSort ? sort ?? null : ownSort;
  const by = serverSorted ? undefined : columns.find(({ id }) => id === sorting?.id)?.sort;
  const ordered = useMemo(() => by ? sortRows(rows, by, !!sorting?.desc, i18n.language) : rows,
    [rows, by, sorting?.desc, i18n.language]);

  // Without a choice kept by the page the keys still need a row to start from.
  const [cursor, setCursor] = useState<string | null>(null);
  const chosen = onSelect ? selected ?? null : cursor;

  // Folded or opened by hand or by the choice; every other group is as it starts.
  const [opened, setOpened] = useState<Readonly<Record<string, boolean>>>({});
  const isOpen = (key: string) => opened[key] ?? !groups?.folded?.(key);
  const grouping = !!groups;
  const chosenGroup = useMemo(() => {
    const row = groups && chosen !== null ? rows.find((one) => rowId(one) === chosen) : undefined;
    return row && groups?.of(row);
  }, [rows, chosen, grouping]);
  useLayoutEffect(() => {
    if (chosenGroup !== undefined) setOpened((now) => ({ ...now, [chosenGroup]: true }));
  }, [chosen, chosenGroup]);
  const lines = useMemo(() => listLines(ordered, rowId, groups && {
    of: groups.of, order: rows, open: isOpen, foot: !!groups.foot,
  }), [ordered, rows, opened, groups]);
  const { ids, drawn } = lines;

  const least = rowHeight(box.current, compact);
  const virtual = useVirtualRows({
    ids: shown ? drawn : NONE, list, box: height === "page" ? undefined : box, head, remember,
    estimate: () => least, keep: chosen,
  });
  const { items, range, reveal, atTop, remeasure } = virtual;
  useEffect(remeasure, [remeasure, compact]);
  useWheelPageFirst(box, height === "fit");
  useRowSlide(list, slide && shown ? ids.join("\n") : null);
  useImperativeHandle(ref, () => ({ scrollToTop: virtual.toTop }));
  useEffect(() => onTop?.(atTop), [atTop]);

  // A row chosen elsewhere (the address, the preview) comes into view once, also when it loads
  // later. The first row leaves the list at its top, and a list returned to stays as it was left.
  const revealed = useRef<string | null>(virtual.returned ? chosen : null);
  useEffect(() => {
    if (!shown || chosen === null || revealed.current === chosen) return;
    const index = drawn.indexOf(chosen);
    if (index < 0) return;
    revealed.current = chosen;
    if (ids[0] !== chosen) reveal(index);
  });

  const onScreen = range
    ? drawn.slice(range.startIndex, range.endIndex + 1).filter((id) => lines.rows.has(id)) : NONE;
  const seen = onScreen.join("\n");
  useEffect(() => { onVisible?.(seen ? seen.split("\n") : []); }, [seen]);
  const last = items.at(-1)?.index ?? -1;
  useEffect(() => {
    if (last >= 0 && last >= drawn.length - 1 - NEAR_END) onEnd?.();
    // onEnd is new with every render of the page; only the rows and the place in them ask again.
  }, [last, drawn.length]);

  const choose = (id: string, how: "click" | "key") => {
    revealed.current = id;
    setCursor(id);
    onSelect?.(id, how);
  };
  // One press for every row, so a row is drawn again only when it changed itself.
  const pressed = useRef<RowProps<T>["press"]>(undefined);
  pressed.current = (row, id, event) => {
    if (elsewhere(event) || (event.target as Element).closest(OWN)) return;
    box.current?.focus({ preventScroll: true });
    choose(id, "click");
    if (onOpen) onOpen(row, "click");
    else if (!onSelect && href) navigate(href(row), { state: linkState });
  };
  const press = useCallback<RowProps<T>["press"]>((...args) => pressed.current?.(...args), []);

  const onKeyDown = (event: KeyboardEvent) => {
    // Only while the list itself has the focus: links and buttons in it keep their keys.
    if (event.target !== event.currentTarget) return;
    if (event.ctrlKey || event.altKey || event.metaKey) return;
    const at = chosen === null ? -1 : ids.indexOf(chosen);
    if (event.key === "Enter") {
      if (at < 0) return;
      event.preventDefault();
      const row = lines.rows.get(ids[at])!;
      if (onOpen) onOpen(row, "enter");
      else if (href) navigate(href(row), { state: linkState });
      return;
    }
    const page = range ? Math.max(1, range.endIndex - range.startIndex - 1) : 1;
    const next = rowTarget(event.key, at, ids.length, page);
    if (next === null) return;
    event.preventDefault();
    choose(ids[next], "key");
    if (height === "fit") box.current?.scrollIntoView({ block: "nearest" });
    // The first row comes with what is above it, such as the head of its group.
    if (next) reveal(drawn.indexOf(ids[next])); else virtual.toTop();
  };

  const onHead = (column: ListColumn<T>) => {
    const next = nextSort(sorting, column.id, column.asc ? "asc" : "desc", defaultSort);
    virtual.letGo();
    virtual.toTop();
    if (onSort) onSort(next); else setOwnSort(next);
  };

  const elementId = (id: string) => `${idPrefix ?? `${own}-`}${id}`;
  const active = chosen !== null && items.some(({ key }) => key === chosen);
  const clickable = !!(onSelect || onOpen || href);
  // A list that scrolls with the page lets its head stay under the page's own bar, unless it has
  // to scroll sideways itself.
  const paged = height === "page" && !shown?.wide;
  const line = (id: string, index: number) => {
    const row = lines.rows.get(id);
    if (row !== undefined) return (
      <Row key={id} row={row} id={id} elementId={elementId(id)} index={index}
        position={lines.places.get(id)!} shown={shown!} selected={chosen === id}
        clickable={clickable} height={compact ? "min-h-row" : "min-h-row-list"} press={press}
        to={href?.(row)} linkState={linkState} measure={virtual.measure}
        className={cn(entering?.(row) && ENTER, rowClass?.(row))} />
    );
    const group = lines.groups.get(id)!;
    const open = isOpen(group.key);
    return (
      <div key={id} ref={virtual.measure} role="row" data-index={index} data-group={group.key}
        className={cn("border-b px-2.5 py-1.5", GROUND)}>
        <div role="gridcell" aria-colspan={shown!.columns.length} className="min-w-0">
          {group.foot ? groups?.foot?.(group.key, group.rows) : groups?.head(group.key, {
            rows: group.rows, open,
            toggle: () => {
              virtual.letGo();
              setOpened((now) => ({ ...now, [group.key]: !open }));
            },
          })}
        </div>
      </div>
    );
  };
  return (
    <div ref={box} data-list role="grid" aria-label={label} tabIndex={0}
      aria-rowcount={ids.length + 1} aria-colcount={shown?.columns.length}
      aria-activedescendant={active ? elementId(chosen) : undefined}
      aria-describedby={onSelect ? `${own}-keys` : undefined}
      onKeyDown={onKeyDown} onMouseOver={revealTruncated}
      // Its place sets its width, never its columns, or it could not become narrow again.
      className={cn("group/list relative w-full min-w-0 text-table outline-none",
        "[contain:inline-size]",
        !paged && "overflow-auto [scrollbar-width:thin]",
        !active && "focus-visible:outline-2 focus-visible:-outline-offset-2 "
          + "focus-visible:outline-ring",
        HEIGHT[height], className)}>
      {shown && (
        <div style={shown.wide ? { width: shown.wide } : undefined}>
          <div ref={head} role="rowgroup"
            className={cn("sticky z-10", paged ? "top-(--bar-height,3.5rem)" : "top-0")}>
            <Head shown={shown} sort={sorting} onSort={onHead} />
          </div>
          <div ref={list} role="rowgroup" className="relative" style={{ height: virtual.total }}>
            <div className="absolute inset-x-0 top-0"
              style={{ transform: `translateY(${virtual.offset}px)` }}>
              {items.map(({ index }) => line(drawn[index], index))}
            </div>
          </div>
        </div>
      )}
      {!rows.length && <div data-list-empty className="empty:hidden">{empty}</div>}
      {footer}
      {onSelect && <span id={`${own}-keys`} className="sr-only">{t("ui.view.table_keys")}</span>}
    </div>
  );
}

const NONE: string[] = [];
const ENTER = "animate-in fade-in-0 slide-in-from-top-4 duration-arrive ease-settle";
const HEIGHT = {
  fill: "h-full min-h-0 flex-1 [scrollbar-gutter:stable]",
  fit: "max-h-[calc(100dvh-7rem)] [scrollbar-gutter:stable]",
  page: "",
};

/** The least height of a row, from the tokens of index.css for the mouse or fingers. */
function rowHeight(box: HTMLElement | null, compact: boolean) {
  const least = box && getComputedStyle(box).getPropertyValue(compact ? "--row-h" : "--row-list-h");
  return parseFloat(least || "") || 44;
}
