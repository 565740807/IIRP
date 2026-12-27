import { useSyncExternalStore } from "react";
import { SERIES, type SeriesTone } from "./colors";
import { canvasFamily, onFont } from "./font";
import { onTheme } from "./theme";

/**
 * The colors and text of the charts in components/ui, read from the CSS variables of the page, so
 * another up/down palette, another surface or the larger touch text redraws them. The canvas takes
 * plain hex colors, which every variable is turned into here.
 */
export type ChartTheme = {
  ink: string; muted: string; grid: string; axis: string; box: string; surface: string;
  raised: string; accent: string; up: string; down: string;
  ok: string; warn: string; neutral: string;
} & Record<SeriesTone, string> & {
  /** Axis, label and tooltip text, in pixels, and its typeface. */
  font: number; family: string;
};
/** What a line or mark stands for; pages name this, never a color. */
export type ChartTone = "up" | "down" | "ink" | "muted" | "accent";

const VARIABLES = {
  ink: "--foreground", muted: "--muted-foreground", grid: "--border", axis: "--border",
  box: "--muted", surface: "--card", raised: "--popover", accent: "--chart-accent",
  up: "--up", down: "--down", ok: "--ok", warn: "--warn", neutral: "--neutral-mark", ...SERIES,
} as const;
type ColorKey = keyof typeof VARIABLES;
const COARSE = "(pointer: coarse)";

/** Used without a page to read (a server or a test): the default palette's light values. */
export const PLAIN_THEME: ChartTheme = {
  ink: "#17181a", muted: "#666a71", grid: "#e7e7ea", axis: "#e7e7ea", box: "#ececef",
  surface: "#ffffff", raised: "#ffffff", accent: "#7c3aed", up: "#137333", down: "#c5221f",
  ok: "#007078", warn: "#58437a", neutral: "#9a9fa5",
  series1: "#b12b6e", series2: "#1c9da9", series3: "#aa5ef6", series4: "#5335ad", series5: "#7a6a00",
  font: 12, family: "sans-serif",
};

let pixel: CanvasRenderingContext2D | null = null;

/** Any CSS color as #rrggbb, or ``null`` when it is transparent or not a color. */
export function toHex(color: string): string | null {
  pixel ??= Object.assign(document.createElement("canvas"), { width: 1, height: 1 })
    .getContext("2d", { willReadFrequently: true });
  if (!pixel || !color.trim() || !CSS.supports("color", color.trim())) return null;
  pixel.clearRect(0, 0, 1, 1);
  pixel.fillStyle = color.trim();
  pixel.fillRect(0, 0, 1, 1);
  const [r, g, b, alpha] = pixel.getImageData(0, 0, 1, 1).data;
  return alpha === 0 ? null
    : `#${[r, g, b].map((part) => part.toString(16).padStart(2, "0")).join("")}`;
}

/** A hex color with an opacity from 0 to 1, for the canvas. */
export const fade = (hex: string, opacity: number) =>
  hex + Math.round(opacity * 255).toString(16).padStart(2, "0");

/** The color drawn under an element: its own background, or the nearest one behind it. */
export function surfaceOf(element: Element | null, fallback: string) {
  for (let at = element; at; at = at.parentElement) {
    const found = toHex(getComputedStyle(at).backgroundColor);
    if (found) return found;
  }
  return fallback;
}

/** The widest of some texts in the chart's typeface, in pixels. */
export function widest(texts: readonly string[], theme: ChartTheme, weight = 400) {
  const context = document.createElement("canvas").getContext("2d");
  if (!context) return 0;
  context.font = `${weight} ${theme.font}px ${theme.family}`;
  return Math.ceil(Math.max(0, ...texts.map((text) => context.measureText(text).width)));
}

function read(): ChartTheme {
  const style = getComputedStyle(document.documentElement);
  const colors = Object.fromEntries((Object.keys(VARIABLES) as ColorKey[]).map((key) =>
    [key, toHex(style.getPropertyValue(VARIABLES[key])) ?? PLAIN_THEME[key]]));
  return {
    ...PLAIN_THEME, ...colors,
    font: Number.parseFloat(style.getPropertyValue("--type-caption")) || PLAIN_THEME.font,
    family: canvasFamily(getComputedStyle(document.body).fontFamily || PLAIN_THEME.family),
  };
}

let current: ChartTheme | null = null;
const listeners = new Set<() => void>();
let stop: (() => void) | null = null;

/** Reads the variables again; the same values keep the same object, so nothing redraws. */
function refresh() {
  const next = read();
  const same = current && (Object.keys(next) as (keyof ChartTheme)[])
    .every((key) => next[key] === current![key]);
  if (!same) current = next;
  return !same;
}

function watch() {
  const changed = () => { if (refresh()) listeners.forEach((listener) => listener()); };
  // The palette is set in the root element's style, the input by an attribute; the text also
  // follows the pointer the browser reports. The theme says so itself, before the observer does.
  const theme = onTheme(changed);
  const font = onFont(changed);
  const root = new MutationObserver(changed);
  root.observe(document.documentElement, { attributes: true });
  const pointer = window.matchMedia(COARSE);
  pointer.addEventListener("change", changed);
  return () => { theme(); font(); root.disconnect(); pointer.removeEventListener("change", changed); };
}

function subscribe(listener: () => void) {
  if (!listeners.size) { stop = watch(); refresh(); }
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (!listeners.size) { stop?.(); stop = null; }
  };
}

function snapshot() {
  // Nobody watches the page before the first chart: what was read earlier may be out of date.
  if (!listeners.size) refresh();
  return current!;
}

/** The current theme; a chart that draws with it redraws when it changes. */
export function useChartTheme() {
  return useSyncExternalStore(subscribe, snapshot, () => PLAIN_THEME);
}
