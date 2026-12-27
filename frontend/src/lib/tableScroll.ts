import { useEffect, type RefObject } from "react";

/** The nearest scrolling ancestor owns page movement; the window is the fallback. */
function scrollPort(box: HTMLElement) {
  for (let parent = box.parentElement; parent; parent = parent.parentElement) {
    if (parent === document.scrollingElement) break;
    if (/(auto|scroll|overlay)/.test(getComputedStyle(parent).overflowY)
      && parent.scrollHeight > parent.clientHeight) return parent;
  }
  return null;
}

function viewport(port: HTMLElement | null) {
  const header = document.querySelector<HTMLElement>("[data-scroll-header]");
  const top = Math.max(0, header?.getBoundingClientRect().bottom ?? 0);
  if (!port) return { top, bottom: window.innerHeight };
  const rect = port.getBoundingClientRect();
  return {
    top: Math.max(top, rect.top + port.clientTop),
    bottom: Math.min(window.innerHeight, rect.top + port.clientTop + port.clientHeight),
  };
}

function scrollBy(port: HTMLElement | null, delta: number) {
  const before = port ? port.scrollTop : window.scrollY;
  (port ?? window).scrollBy({ top: delta, behavior: "instant" });
  return (port ? port.scrollTop : window.scrollY) - before;
}

/**
 * Reveal a covered header in either direction, then move the page before the rows.
 * Use actual movement at scroll limits, and leave an immovable page to native chaining.
 * Downward input at the last row keeps native chaining past the table.
 * Page keys reveal at most one scrollport page before advancing any rows.
 * A box taller than its scrollport aligns at the top before scrolling its rows.
 */
export function scrollTablePageFirst(
  box: HTMLElement, delta: number, pageKey = false,
): boolean {
  if (box.scrollHeight <= box.clientHeight) return false;
  if (delta > 0 && box.scrollTop + box.clientHeight >= box.scrollHeight - 1) return false;
  const port = scrollPort(box);
  const view = viewport(port);
  if (view.bottom <= view.top) return false;
  let rect = box.getBoundingClientRect();
  const repair = rect.top < view.top ? scrollBy(port, rect.top - view.top) : 0;
  rect = box.getBoundingClientRect();
  const below = Math.max(0, Math.min(rect.bottom - view.bottom, rect.top - view.top));
  const step = pageKey ? Math.floor((port?.clientHeight ?? window.innerHeight) * 0.875) : delta;
  const moved = delta > 0 && below > 0 ? scrollBy(port, Math.min(step, below)) : 0;
  if (!repair && !moved) return false;
  // A page key reveals the page in one step without advancing unread rows as well.
  if (!pageKey || !moved) box.scrollTop += delta - moved;
  return true;
}

/** Page keys advance by the visible part of the box, preserving some reading overlap. */
export function pageKeyDelta(box: HTMLElement, key: string, shift: boolean): number | null {
  if (!["PageDown", "PageUp", " "].includes(key)) return null;
  const view = viewport(scrollPort(box));
  const rect = box.getBoundingClientRect();
  const visible = Math.max(1, Math.min(rect.bottom, view.bottom) - Math.max(rect.top, view.top));
  const direction = key === "PageUp" || (key === " " && shift) ? -1 : 1;
  return direction * Math.max(1, Math.floor(visible * 0.875));
}

/** Wheel and page keys share the same visible viewport and scroll distance rules. */
export function useWheelPageFirst(box: RefObject<HTMLDivElement | null>, ready: boolean) {
  useEffect(() => {
    const element = box.current;
    if (!element) return;
    const onWheel = (event: WheelEvent) => {
      // Zoom and sideways scrolling keep their own behavior.
      if (!event.cancelable || !event.deltaY || event.ctrlKey || event.shiftKey) return;
      if (Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? element.clientHeight : 1;
      if (scrollTablePageFirst(element, event.deltaY * unit)) event.preventDefault();
    };
    element.addEventListener("wheel", onWheel, { passive: false });
    return () => element.removeEventListener("wheel", onWheel);
  }, [box, ready]);
}
