import { useSyncExternalStore } from "react";

/**
 * The typeface: the reader's own device's (Inter with its Chinese font), or one of three sets that
 * are downloaded when chosen. The saved choice comes from the server's display settings and is
 * cached in this browser: the script in index.html (public/assets/start-2.js) puts it on the root
 * element as ``data-font`` before the first paint, and index.css has the families and weights of
 * each. Text shows in the device's font until the chosen one is there.
 */
export type Font = "device" | "plex" | "hanken" | "serif";
export const FONTS: readonly Font[] = ["device", "plex", "hanken", "serif"];
export const FONT_STORAGE = "iirp.font";

const FACES: Record<Exclude<Font, "device">, () => Promise<unknown>> = {
  plex: () => import("../fonts/plex"),
  hanken: () => import("../fonts/hanken"),
  serif: () => import("../fonts/serif"),
};

let choice: Font = "device";
/** How often faces have come since the page opened. */
let loads = 0;
const listeners = new Set<() => void>();
const chosen = new Set<() => void>();

/**
 * Tells what is drawn on a canvas that faces of the chosen set have come: the browser draws text
 * again by itself, a canvas keeps the font it had. The browser asks for a set in slices, as
 * characters need them, so this happens more than once.
 */
function listen() {
  document.fonts.addEventListener("loadingdone", (event) => {
    if (choice === "device" || !(event as FontFaceSetLoadEvent).fontfaces.length) return;
    loads += 1;
    listeners.forEach((listener) => listener());
  });
}
let listening = false;

function apply() {
  const root = document.documentElement;
  if (choice === "device") return void delete root.dataset.font;
  root.dataset.font = choice;
  if (!listening) listen();
  listening = true;
  // Without the files the page stays readable in the device's font; the next visit asks again.
  FACES[choice]().catch(() => undefined);
}

/** Uses a choice now and remembers it in this browser. */
export function setFont(next: Font) {
  try {
    localStorage.setItem(FONT_STORAGE, next);
  } catch {
    /* Not cached; the server's value still applies on the next load. */
  }
  if (next === choice) return;
  choice = next;
  apply();
  chosen.forEach((listener) => listener());
}

/** Called once before the first render: the cached choice. */
export function initFont() {
  try {
    const saved = localStorage.getItem(FONT_STORAGE) as Font | null;
    if (saved && FONTS.includes(saved)) choice = saved;
  } catch {
    /* Storage can be blocked; the device's font applies. */
  }
  apply();
}

/** Runs each time faces of the chosen set have come. */
export function onFont(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

/**
 * The page's families for a canvas. Charts keep the widths they measured by the name of the font:
 * once faces have come the name is another one (its last family does not exist), and they measure
 * again.
 */
export const canvasFamily = (family: string) =>
  choice === "device" || !loads ? family : `${family}, "loaded-${loads}"`;

function subscribe(listener: () => void) {
  chosen.add(listener);
  return () => { chosen.delete(listener); };
}

export function useFont() {
  return useSyncExternalStore(subscribe, () => choice, () => choice);
}
