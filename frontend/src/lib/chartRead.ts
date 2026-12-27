import type { ECharts } from "echarts/core";

/**
 * Reading a chart with a finger. A drag along the chart moves its pointer (ECharts follows the
 * finger); one up or down scrolls the page, as the element leaves vertical panning to the browser
 * (``TOUCH_READ``). Lifting the finger after a drag, or touching elsewhere after a tap, ends it.
 */
export const TOUCH_READ = { touchAction: "pan-y" } as const;

export function endRead(chart: ECharts) {
  chart.dispatchAction({ type: "hideTip" });
  chart.dispatchAction({ type: "updateAxisPointer", currTrigger: "leave" });
}

// A finger that moves further than this, in pixels, drags instead of taps.
const TAP = 8;

export function bindFinger(element: HTMLElement, chart: ECharts) {
  let from: { x: number; y: number } | null = null;
  let dragged = false;
  // The browser has taken the finger to scroll the page; its moves still arrive as touches.
  let scrolling = false;
  const down = (event: PointerEvent) => {
    if (event.pointerType === "mouse") return;
    if (!element.contains(event.target as Node)) { endRead(chart); return; }
    [from, dragged, scrolling] = [{ x: event.clientX, y: event.clientY }, false, false];
  };
  const move = (event: PointerEvent) => {
    if (from && Math.hypot(event.clientX - from.x, event.clientY - from.y) > TAP) dragged = true;
  };
  const cancel = (event: PointerEvent) => {
    if (event.pointerType === "mouse") return;
    scrolling = true;
    endRead(chart);
  };
  const hold = (event: TouchEvent) => { if (scrolling) event.stopPropagation(); };
  // Once the chart has handled the end of the touch itself. A tap leaves its reading in place.
  const lift = () => {
    if (dragged || scrolling) setTimeout(() => { if (!chart.isDisposed()) endRead(chart); });
    from = null;
  };
  const inside = [["pointermove", move], ["pointercancel", cancel], ["touchend", lift],
    ["touchcancel", lift]] as [string, EventListener][];
  document.addEventListener("pointerdown", down);
  element.addEventListener("touchmove", hold, { capture: true, passive: true });
  for (const [name, listener] of inside) element.addEventListener(name, listener);
  return () => {
    document.removeEventListener("pointerdown", down);
    element.removeEventListener("touchmove", hold, { capture: true });
    for (const [name, listener] of inside) element.removeEventListener(name, listener);
  };
}

/** The mark nearest to a tap, within a fingertip of it; positions are in the chart's pixels. */
export function nearestMark<T extends { x: number; y: number }>(marks: readonly T[], x: number,
  y: number, reach = 22): T | null {
  let best: { mark: T; distance: number } | null = null;
  for (const mark of marks) {
    const distance = Math.hypot(mark.x - x, mark.y - y);
    if (distance <= reach && (!best || distance < best.distance)) best = { mark, distance };
  }
  return best?.mark ?? null;
}
