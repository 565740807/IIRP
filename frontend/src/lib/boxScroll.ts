import { useEffect, type RefObject } from "react";
import { useLocation, useNavigationType } from "react-router-dom";

const SAVE_MS = 150;
/** What a reader does to scroll or to use the box; it ends the way back to the kept place. */
const TAKES_OVER = ["wheel", "touchstart", "pointerdown", "keydown"] as const;

/**
 * Where a box that scrolls inside the page was, for the way back to the page; the page's own
 * place is kept by lib/readingScroll. `name` tells the boxes of a page apart; without one nothing
 * is kept. Content that comes later is waited for, until the reader scrolls.
 */
export function useBoxScroll(ref: RefObject<HTMLElement | null>, name: string | undefined) {
  const { pathname, search } = useLocation();
  const returning = useNavigationType() === "POP";
  const key = name && `iirp.box.${pathname}${search}.${name}`;
  useEffect(() => {
    const box = ref.current;
    if (!box || !key) return;
    let wanted = 0;
    let timer: number | undefined;
    try {
      if (returning) wanted = Number(sessionStorage.getItem(key)) || 0;
    } catch {
      // Without storage the box opens at its top.
    }
    const go = () => {
      if (!wanted) return;
      box.scrollTop = wanted;
      if (box.scrollHeight - box.clientHeight >= wanted) stay();
    };
    const content = new MutationObserver(go);
    const stay = () => { wanted = 0; content.disconnect(); };
    const save = () => {
      window.clearTimeout(timer);
      timer = undefined;
      try {
        if (!wanted) sessionStorage.setItem(key, String(Math.round(place)));
      } catch {
        // Optional.
      }
    };
    // Read as it scrolls: a box that is being taken away has no place any more.
    let place = box.scrollTop;
    const moved = () => {
      place = box.scrollTop;
      timer ??= window.setTimeout(save, SAVE_MS);
    };
    if (wanted) content.observe(box, { childList: true, subtree: true });
    go();
    box.addEventListener("scroll", moved, { passive: true });
    TAKES_OVER.forEach((type) => box.addEventListener(type, stay, { passive: true }));
    return () => {
      if (timer !== undefined) save();
      content.disconnect();
      box.removeEventListener("scroll", moved);
      TAKES_OVER.forEach((type) => box.removeEventListener(type, stay));
    };
    // How the page was reached counts once, when the box opens.
  }, [ref, key]);
}
