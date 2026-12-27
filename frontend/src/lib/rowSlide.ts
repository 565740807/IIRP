import { useLayoutEffect, useRef, type RefObject } from "react";
import { MOTION_MS, SETTLE } from "@/lib/motion";

const still = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/**
 * The rows of a list slide to their new places when their order changes; with reduced motion they
 * are there at once. ``order`` names the rows as they stand; null: the list does not slide.
 */
export function useRowSlide(list: RefObject<HTMLElement | null>, order: string | null) {
  const last = useRef<{ order: string | null; tops: Map<string, number> }>({ order: null, tops: new Map() });
  // After every render: heights change without the order, and the next slide starts from there.
  useLayoutEffect(() => {
    if (order === null || !list.current) return;
    const rows = [...list.current.querySelectorAll<HTMLElement>("[data-row-id]")];
    const tops = new Map(rows.map((row) => [row.dataset.rowId!, row.offsetTop]));
    const before = last.current;
    last.current = { order, tops };
    if (before.order === order || !before.tops.size || still()) return;
    for (const row of rows) {
      const from = before.tops.get(row.dataset.rowId!);
      const moved = from === undefined ? 0 : from - row.offsetTop;
      if (moved) row.animate([{ transform: `translateY(${moved}px)` }, { transform: "none" }],
        { duration: MOTION_MS.panel, easing: `cubic-bezier(${SETTLE.join(",")})` });
    }
  });
}
