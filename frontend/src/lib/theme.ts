import { useSyncExternalStore } from "react";
import { flushSync } from "react-dom";

/**
 * Light, dark, or as the system says. The saved choice comes from the server's display settings and
 * is cached in this browser, so the first paint is already right: the script in index.html
 * (public/assets/start-2.js) puts ``dark`` on the root element before anything is drawn, and this
 * module keeps it there. index.css has both sets of variables; lib/colors.ts and lib/chartTheme.ts
 * follow ``onTheme``, so what draws with their colors is drawn again and nothing is read again.
 */
export type Theme = "light" | "dark" | "system";
export const THEMES: readonly Theme[] = ["light", "dark", "system"];
export const THEME_STORAGE = "iirp.theme";

/** What a tablet's browser draws around the page: the light one as in index.html. */
// ui-ok: the browser reads them from a meta element, which knows no variables
export const THEME_COLOR = { light: "#F9FAFB", dark: "#0f1012" } as const;

let choice: Theme = "light";
let dark = false;
/** While a picture is taken: pictures leave the page and stay light. */
let light = false;
const listeners = new Set<() => void>();

const system = () => window.matchMedia("(prefers-color-scheme: dark)");

export const isDark = () => dark;

/** Every color at once: one that faded over would still read as the old one to the charts, which
 * take the ground they are drawn on from the page. */
function recolor(next: boolean) {
  const root = document.documentElement;
  if (root.classList.contains("dark") === next) return;
  root.classList.add("theme-changing");
  root.classList.toggle("dark", next);
  void document.body?.offsetHeight;
  root.classList.remove("theme-changing");
}

function update() {
  const next = !light && (choice === "dark" || (choice === "system" && system().matches));
  recolor(next);
  document.querySelector("meta[name=theme-color]")?.setAttribute("content", THEME_COLOR[next ? "dark" : "light"]);
  if (next === dark) return;
  dark = next;
  listeners.forEach((listener) => listener());
}

/** Uses a choice now and remembers it in this browser. */
export function setTheme(next: Theme) {
  try {
    localStorage.setItem(THEME_STORAGE, next);
  } catch {
    /* Not cached; the server's value still applies on the next load. */
  }
  if (next === choice) return;
  choice = next;
  update();
  chosen.forEach((listener) => listener());
}

/** Called once before the first render: the cached choice, then the system's changes. */
export function initTheme() {
  try {
    const saved = localStorage.getItem(THEME_STORAGE) as Theme | null;
    if (saved && THEMES.includes(saved)) choice = saved;
  } catch {
    /* Storage can be blocked; light applies. */
  }
  update();
  system().addEventListener("change", update);
}

/** Runs after every change between light and dark, once the root element has its class. */
export function onTheme(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

const chosen = new Set<() => void>();
function subscribe(listener: () => void) {
  chosen.add(listener);
  return () => { chosen.delete(listener); };
}

/** The choice itself, which may be to follow the system. */
export function useTheme() {
  return useSyncExternalStore(subscribe, () => choice, () => choice);
}

/**
 * Draws something as in the light theme, for a picture that is saved or sent: the page changes and
 * changes back within the same task, so the reader sees nothing of it. ``settle`` runs after each
 * change, for what would otherwise still be moving to its new colors.
 */
export function inLight<T>(draw: () => T, settle: () => void): T {
  if (!dark) return draw();
  const change = (to: boolean) => {
    light = to;
    flushSync(update);
    settle();
  };
  change(true);
  try {
    return draw();
  } finally {
    change(false);
  }
}
