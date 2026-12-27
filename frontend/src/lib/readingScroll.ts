import { useLayoutEffect, useRef } from "react";
import { useLocation, useNavigationType } from "react-router-dom";

export function useReadingScroll() {
  const location = useLocation();
  const navigationType = useNavigationType();
  const previousPath = useRef(location.pathname);
  useLayoutEffect(() => {
    // History changes before React tears down the old page's listeners. A scroll
    // clamped by the destination belongs to that destination, never to this entry.
    const current = () => window.location.pathname === location.pathname
      && window.location.search === location.search
      && (window.history.state?.key ?? "default") === location.key;
    const key = `iirp.scroll.${location.pathname}${location.search}`;
    let saved: number | null = null;
    try {
      const value = sessionStorage.getItem(key);
      if (value != null && Number.isFinite(Number(value)))
        saved = Number(value);
    } catch {
      /* Scrolling remains usable when browser storage is restricted. */
    }
    const restore =
      saved != null &&
      (navigationType === "POP" || location.pathname !== previousPath.current);
    let restoring = restore;
    let observer: ResizeObserver | undefined;
    let mutations: MutationObserver | undefined;
    let frame: number | undefined;
    let lastPosition = window.scrollY;
    const root = document.documentElement;
    const priorAnchor = root.style.overflowAnchor;
    const priorAnchorPriority = root.style.getPropertyPriority("overflow-anchor");
    const persist = () => {
      try {
        // A temporarily short loading layout cannot replace the reading intent.
        sessionStorage.setItem(key, String(restoring ? saved : lastPosition));
      } catch {
        /* Optional UI state. */
      }
    };
    // Where the restore itself last left the page: at the target, or at the end of a
    // document still too short for it. With scroll anchoring off, content loading above
    // the target moves nothing, so any other position is the reader's (scrollbar, find
    // in page) or the page's own scroll, and ends the restore.
    let expected = window.scrollY;
    const ours = () => {
      const position = window.scrollY;
      if (saved == null || Math.abs(position - saved) <= 1) return true;
      if (Math.abs(position - expected) <= 1) return true;
      const end = root.scrollHeight - root.clientHeight;
      return end < saved - 1 && position >= end - 1;
    };
    const apply = () => {
      frame = undefined;
      if (!current() || !restoring || saved == null) return;
      if (!ours()) {
        finish();
        save();
        return;
      }
      if (Math.abs(window.scrollY - saved) > 1)
        window.scrollTo({ top: saved, behavior: "instant" });
      expected = window.scrollY;
    };
    const schedule = () => {
      if (!restoring) return;
      // A shrinking document clamps the position to its end before the next frame; record
      // that here, so content that grows back first cannot make the clamp look like a scroll.
      const position = window.scrollY;
      if (position < expected - 1 && position >= root.scrollHeight - root.clientHeight - 1)
        expected = position;
      if (frame == null) frame = window.requestAnimationFrame(apply);
    };
    const save = () => {
      if (!current()) return;
      if (restoring) {
        if (ours()) {
          expected = window.scrollY;
          schedule();
          return;
        }
        finish();
      }
      lastPosition = window.scrollY;
      persist();
    };
    const finish = () => {
      restoring = false;
      observer?.disconnect();
      mutations?.disconnect();
      if (frame != null) window.cancelAnimationFrame(frame);
      root.style.setProperty("overflow-anchor", priorAnchor, priorAnchorPriority);
    };
    const interrupt = (event: Event) => {
      if (!restoring) return;
      if (event instanceof KeyboardEvent) {
        if (![
          "ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " ", "Tab",
        ].includes(event.key)) return;
        const target = event.target as HTMLElement | null;
        if (target?.isContentEditable || target?.closest("input, textarea, select")) return;
      }
      finish();
      save();
    };
    // Capture before a router link changes history, including keyboard activation.
    // The entry guard then ignores destination scrolls until the old listener is removed.
    const beforeLink = (event: MouseEvent) => {
      if ((event.target as Element | null)?.closest?.("a[href]")) save();
    };
    document.addEventListener("click", beforeLink, true);
    const priorRestoration = window.history.scrollRestoration;
    window.history.scrollRestoration = "manual";
    if (restore) {
      // Reaching the target once is not completion: independent queries may
      // still shrink the document, then expand it again. Keep the intent until
      // the reader interacts, the page is scrolled to a position the restore did
      // not set, or the reader leaves, without a guessed network/layout timer.
      root.style.overflowAnchor = "none";
      observer = new ResizeObserver(schedule);
      observer.observe(document.body);
      // Class, style and hidden changes can shorten the document without a node change.
      mutations = new MutationObserver(schedule);
      mutations.observe(document.body, {
        childList: true, subtree: true, characterData: true,
        attributes: true, attributeFilter: ["class", "style", "hidden"],
      });
      schedule();
    } else if (previousPath.current !== location.pathname)
      window.scrollTo({ top: 0, behavior: "instant" });
    previousPath.current = location.pathname;
    window.addEventListener("scroll", save, { passive: true });
    window.addEventListener("pagehide", save);
    for (const event of ["wheel", "touchstart", "pointerdown", "keydown"])
      window.addEventListener(event, interrupt, { passive: true });
    return () => {
      // Route teardown can already have shortened the document; keep the last observed position.
      persist();
      finish();
      window.history.scrollRestoration = priorRestoration;
      document.removeEventListener("click", beforeLink, true);
      window.removeEventListener("scroll", save);
      window.removeEventListener("pagehide", save);
      for (const event of ["wheel", "touchstart", "pointerdown", "keydown"])
        window.removeEventListener(event, interrupt);
    };
  }, [location.key, location.pathname, location.search, navigationType]);
}
