import { useEffect } from "react";
import { useLocation } from "react-router-dom";

const LIT_MS = 2500;
// How long an #anchor waits for its block to come (a feature's card loads its code first).
const ANCHOR_WAIT_MS = 10_000;
const BLOCKS = "[data-card], [data-overview-anchor]";

/**
 * The block named by the link's #anchor comes into view with a ring for a moment, focused; a
 * feature's block that is no Card is named by ``data-overview-anchor``. The same link followed
 * again lights it again.
 */
export function useAnchor() {
  const { hash, key } = useLocation();
  useEffect(() => {
    const name = hash.length > 1 ? decodeURIComponent(hash.slice(1)) : "";
    const page = document.getElementById("main-content");
    if (!name || !page) return;
    let lit: HTMLElement | null = null;
    let timer: number | undefined;
    const light = () => {
      const target = document.getElementById(name);
      if (!target || !page.contains(target) || !target.matches(BLOCKS)) return false;
      target.scrollIntoView({ block: "nearest" });
      target.focus({ preventScroll: true });
      target.setAttribute("data-highlight", "");
      timer = window.setTimeout(() => target.removeAttribute("data-highlight"), LIT_MS);
      lit = target;
      return true;
    };
    const observer = new MutationObserver(() => { if (light()) stop(); });
    const stop = () => { observer.disconnect(); window.clearTimeout(waiting); };
    const waiting = window.setTimeout(stop, ANCHOR_WAIT_MS);
    if (light()) stop();
    else observer.observe(page, { childList: true, subtree: true });
    return () => {
      stop();
      window.clearTimeout(timer);
      lit?.removeAttribute("data-highlight");
    };
  }, [hash, key]);
}
