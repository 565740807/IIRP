import {
  useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject,
} from "react";
import { useLocation, useNavigationType } from "react-router-dom";
import {
  elementScroll, observeWindowOffset, observeWindowRect, useVirtualizer, windowScroll, type VirtualizerOptions,
} from "@tanstack/react-virtual";

/** Lists up to this long are drawn whole; longer ones the rows in view and a few on either side. */
const DRAW_ALL = 60;
const SETTLED_IN_MS = 1500;
const READER = ["wheel", "touchstart", "pointerdown", "keydown"] as const;
const OVERSCAN = 8;

export type Place = { id: string; start: number; end: number };

/**
 * The row whose place on screen stays when the rows change: the kept one if it is in view, else
 * the first in view that is still there. Null when none is.
 */
export function anchorOf(before: readonly Place[], after: ReadonlySet<string>, keep: string | null,
  top: number, bottom: number): Place | null {
  const seen = before.filter(({ start, end, id }) => end > top && start < bottom && after.has(id));
  return seen.find(({ id }) => id === keep) ?? seen[0] ?? null;
}

type Saved = { id: string; above: number };

function readSaved(key: string): Saved | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(key) ?? "null");
    return typeof value?.id === "string" && Number.isFinite(value.above) ? value : null;
  } catch {
    return null;
  }
}

/**
 * Of a long list only the rows in view, for rows of any height that scroll in a box or with the
 * page. Rows added, dropped or reordered above leave what is being read where it is (`keep`, the
 * chosen row, first of all); a list at its top stays there, so new rows show, and rows of which
 * none in view is left (another filter) are read from the top. `remember` names the
 * list in this page: going back to the page returns to the same row.
 *
 * Draw `items` in a wrapper moved down by `offset` in an element of the height `total` (`list`),
 * each with `ref={measure}`, `data-index={index}` and `key={key}`.
 */
export function useVirtualRows({ ids, list, box, head, estimate, gap = 0, keep = null, remember }: {
  /** The rows' ids in order; the same array until they change. */
  ids: readonly string[];
  /** The element that holds the rows. */
  list: RefObject<HTMLElement | null>;
  /** The element that scrolls; without one the page does. */
  box?: RefObject<HTMLElement | null>;
  /** What stays in view over the rows. */
  head?: RefObject<HTMLElement | null>;
  /** A row's height before it is drawn. */
  estimate: () => number;
  gap?: number;
  keep?: string | null;
  remember?: string;
}) {
  // Where the rows begin in what scrolls, and how much of its top is covered.
  const [frame, setFrame] = useState({ margin: 0, covered: 0, known: false });
  const position = useCallback(() => box ? box.current?.scrollTop ?? 0 : window.scrollY, [box]);
  const place = useCallback(() => {
    if (!list.current) return;
    const from = box ? box.current?.getBoundingClientRect().top ?? 0 : 0;
    // With the page: the bars over it, which the rows' own head stops under.
    const bar = box ? 0 : head?.current ? parseFloat(getComputedStyle(head.current).top) || 0
      : document.querySelector("[data-scroll-header]")?.getBoundingClientRect().height ?? 0;
    const margin = Math.round(list.current.getBoundingClientRect().top - from + position());
    const covered = Math.round((head?.current?.offsetHeight ?? 0) + bar);
    setFrame((now) => now.known && now.margin === margin && now.covered === covered ? now
      : { margin, covered, known: true });
  }, [box, head, list, position]);
  useLayoutEffect(place);
  useEffect(() => {
    const observer = new ResizeObserver(place);
    observer.observe(box?.current ?? document.body);
    return () => observer.disconnect();
  }, [box, place]);

  // The virtualizer makes up for a row that measures other than estimated by scrolling as much, and
  // does so again later when the list was too short for it. What it worked out before the list was
  // moved from here is over: done again, it would bring a list that became shorter to its end.
  const movedSince = useRef(false);
  const scrollToFn: VirtualizerOptions<HTMLElement, HTMLElement>["scrollToFn"] = (offset, how, instance) => {
    if (how.adjustments !== undefined) movedSince.current = false;
    else if (how.behavior === undefined && movedSince.current) return;
    if (box) elementScroll(offset, how, instance);
    else windowScroll(offset, how, instance as never);
  };
  const scroller = box ? { getScrollElement: () => box.current } : {
    getScrollElement: () => window, observeElementRect: observeWindowRect,
    observeElementOffset: observeWindowOffset, initialOffset: () => window.scrollY,
  };
  const virtual = useVirtualizer<HTMLElement, HTMLElement>({
    count: ids.length,
    estimateSize: estimate,
    getItemKey: (index) => ids[index],
    overscan: ids.length <= DRAW_ALL ? DRAW_ALL : OVERSCAN,
    scrollMargin: frame.margin,
    scrollPaddingStart: frame.covered,
    gap,
    scrollToFn,
    ...(scroller as { getScrollElement: () => HTMLElement | null }),
  });
  const items = virtual.getVirtualItems();
  const isTop = () => position() + frame.covered <= frame.margin + 1;
  const height = () => box ? box.current?.clientHeight ?? 0 : window.innerHeight;
  const moveTo = (top: number) => {
    movedSince.current = true;
    if (box) box.current?.scrollTo({ top, behavior: "instant" });
    else window.scrollTo({ top, behavior: "instant" });
  };
  const toTop = () => { if (!isTop()) moveTo(Math.max(0, frame.margin - frame.covered)); };

  // Where the drawn rows were, as they were: the virtualizer reuses its own list.
  const before = useRef<{ ids: readonly string[]; places: Place[] }>({ ids, places: [] });
  const still = useRef(true);
  useLayoutEffect(() => {
    const { ids: old, places } = before.current;
    before.current = { ids,
      places: items.map(({ key, start, end }) => ({ id: String(key), start, end })) };
    const settled = still.current;
    still.current = true;
    if (old === ids || !settled || isTop()) return;
    const top = position();
    const anchor = anchorOf(places, new Set(ids), keep, top + frame.covered, top + height());
    // None of the rows in view is left: another choice of rows, which is read from its top.
    if (!anchor) return places.length ? toTop() : undefined;
    const moved = virtual.measurementsCache[ids.indexOf(anchor.id)].start - anchor.start;
    if (moved) moveTo(top + moved);
  });

  // Rows are only estimated until they are drawn, and grow again when the page's font comes: taller
  // ones above push a row out, and a list still too short cannot scroll as far. So a place is gone
  // to again until the rows have settled, or the reader does anything.
  const letBe = useRef(() => {});
  useEffect(() => () => letBe.current(), []);
  const untilSettled = (go: () => void) => {
    letBe.current();
    const end = performance.now() + SETTLED_IN_MS;
    let frame = 0;
    const stop = () => {
      cancelAnimationFrame(frame);
      READER.forEach((name) => window.removeEventListener(name, stop, true));
    };
    letBe.current = stop;
    READER.forEach((name) => window.addEventListener(name, stop, { capture: true, passive: true }));
    const again = () => {
      go();
      if (performance.now() < end) frame = requestAnimationFrame(again); else stop();
    };
    again();
  };

  const { pathname, search } = useLocation();
  const saved = `iirp.list.${pathname}${search}.${remember}`;
  const returning = useNavigationType() === "POP";
  // The place to return to, until the rows that hold it have come.
  const wanted = useRef<Saved | null>(null);
  const [first] = useState(() => remember && returning ? readSaved(saved) : null);
  useLayoutEffect(() => { wanted.current = first; }, [first]);
  useLayoutEffect(() => {
    const target = wanted.current;
    const index = target ? ids.indexOf(target.id) : -1;
    if (!target || index < 0 || !frame.known || !height()) return;
    wanted.current = null;
    untilSettled(() => {
      // The rows were just drawn: their places by their own heights, not the estimated ones.
      virtual.getTotalSize();
      const row = virtual.measurementsCache[index];
      if (row?.key === target.id) moveTo(row.start - target.above);
    });
  });
  const save = useRef(() => {});
  save.current = () => {
    if (!remember || wanted.current) return;
    const top = position();
    const row = virtual.measurementsCache.find(({ end }) => end > top + frame.covered);
    try {
      if (row && !isTop()) sessionStorage.setItem(saved,
        JSON.stringify({ id: String(row.key), above: Math.round(row.start - top) }));
      else sessionStorage.removeItem(saved);
    } catch {
      // Without storage the list opens at its top.
    }
  };
  useEffect(() => {
    // Until the place to return to is found only the reader scrolls, and is not taken from there.
    if (virtual.isScrolling) wanted.current = null;
    else save.current();
  }, [virtual.isScrolling]);

  const rows = useRef(ids);
  rows.current = ids;
  const reveal = (index: number) => {
    const id = ids[index];
    untilSettled(() => {
      const now = rows.current.indexOf(id);
      if (now >= 0) virtual.scrollToIndex(now, { align: "auto" });
    });
  };

  const { range } = virtual;
  return {
    items,
    total: virtual.getTotalSize(),
    /** How far down the drawn rows begin. */
    offset: (items[0]?.start ?? frame.margin) - frame.margin,
    measure: virtual.measureElement,
    /** Every row is measured again, after the height of all of them changed. */
    remeasure: useCallback(() => {
      virtual.measure();
      // Drawn rows that kept their height tell nobody of it, and would count as estimated: they are
      // compared with the new estimates, which the total brings about.
      virtual.getTotalSize();
      virtual.elementsCache.forEach((row) => row.isConnected && virtual.measureElement(row));
    }, [virtual]),
    atTop: isTop(),
    /** The list opened on the way back, at the row it was left at. */
    returned: first !== null,
    /** The rows on screen, first and last, without those drawn ahead. */
    range,
    /** Brings a row into view, moving no more than it takes. */
    reveal,
    /** The next change of the rows is the reader's own (a sort): nothing is held in place. */
    letGo: () => { still.current = false; },
    toTop,
  };
}
