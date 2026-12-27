import { useSyncExternalStore } from "react";
import { isDark, onTheme } from "./theme";

/**
 * Up/down colors. The saved choice (a preset, or two custom colors) comes from
 * the server's display settings; every text color, background, flash and chart
 * reads the palette derived here, so a change applies everywhere at once. The
 * CSS tokens (--up, --up-soft, --up-flash and the same for down) are set on the
 * root element; charts read the same values, and the neutral ones beside them,
 * through usePalette(). The dark theme (lib/theme.ts) has its own pair for each
 * choice. The last choice is cached in this browser so the first paint already
 * uses it.
 */
export type Preset = "us" | "colorblind" | "asia" | "custom";
export type ColorChoice = { preset: Preset; up?: string | null; down?: string | null };
type Pair = { up: string; down: string };
type Tones = Pair & { upSoft: string; upFlash: string; downSoft: string; downFlash: string };
export type Palette = Tones & ChartInks;

type Named = Exclude<Preset, "custom">;
export const PRESETS: Record<Named, Pair> = {
  us: { up: "#137333", down: "#c5221f" },
  colorblind: { up: "#005ccc", down: "#b24500" },
  asia: { up: "#c5221f", down: "#137333" },
};
/** The same on the dark theme's grounds. */
export const DARK_PRESETS: Record<Named, Pair> = {
  us: { up: "#50c878", down: "#ff8078" },
  colorblind: { up: "#6aaeff", down: "#ff9c57" },
  asia: { up: "#ff8078", down: "#50c878" },
};
export const PRESET_ORDER: Preset[] = ["us", "colorblind", "asia", "custom"];
export const DEFAULT_CHOICE: ColorChoice = { preset: "us", up: null, down: null };

/** Grounds the colored text sits on: a card, the page (and what floats over it), the watched
 * stocks' rail, and a control, a hovered or a chosen row. As in index.css. */
export const SURFACES = { card: "#f7f7f8", page: "#ffffff", rail: "#f6f6f7", fill: "#ececef" } as const;
/** The dark theme's; what floats over the page has a ground of its own there. */
export const DARK_SURFACES = { card: "#1a1b1f", page: "#0f1012", rail: "#16171a", fill: "#26282d",
  popover: "#2a2c31", raisedFill: "#383a41" } as const;
/** WCAG AA for normal text. */
export const MIN_CONTRAST = 4.5;
/** What the soft and flash tints are mixed with, and how much of the color: white in the light theme
 * whatever the ground, or the text on a flash would fall under the contrast it needs. */
const TINTS = {
  light: { ground: "#ffffff", soft: 0.08, flash: 0.14 },
  dark: { ground: DARK_SURFACES.card, soft: 0.14, flash: 0.26 },
} as const;

/** Axis, label and legend text of every chart, in pixels (the smallest size used in the interface). */
export const CHART_FONT = 12;

/** The neutral colors of the charts that draw with usePalette(). */
export type ChartInks = {
  ink: string; muted: string; grid: string; axis: string;
  /** A pattern without a result yet, and the time it took. */
  band: string;
  box: string; tile: string; surface: string;
  /** The ground of the hover text. */
  raised: string;
  /** The line around a chosen mark. */
  outline: string;
  /** Text over a filled tile; labelOn picks. */
  darkLabel: string; lightLabel: string;
  /** Marks that are neither up nor down: the --ok, --warn and --neutral-mark tokens. */
  ok: string; warn: string; neutral: string;
  /** Shaded stretches of sessions. */
  before: string; after: string; published: string; focus: string;
};
const INKS: Record<"light" | "dark", ChartInks> = {
  light: {
    ink: "#3a3d42", muted: "#666a71", grid: "#e7e7ea", axis: "#cdced3", band: "#9b9ea6",
    box: "#dfe0e4", tile: "#ececef", surface: SURFACES.card, raised: "#ffffff", outline: "#17181a",
    darkLabel: "#17181a", lightLabel: "#ffffff", ok: "#007078", warn: "#58437a", neutral: "#9a9fa5",
    before: "rgba(148, 163, 184, 0.18)", after: "rgba(59, 130, 246, 0.12)",
    published: "rgba(245, 158, 11, 0.16)", focus: "#666a7124",
  },
  dark: {
    ink: "#d3d5da", muted: "#a0a4ac", grid: "#2a2c31", axis: "#484b53", band: "#7d818a",
    box: "#3a3d44", tile: "#2e3036", surface: DARK_SURFACES.card, raised: DARK_SURFACES.popover,
    outline: "#f3f4f5", darkLabel: "#000000", lightLabel: "#ffffff", ok: "#5ccfd8", warn: "#c5b0ee",
    neutral: "#7d8188", before: "rgba(148, 163, 184, 0.2)", after: "rgba(96, 165, 250, 0.22)",
    published: "rgba(250, 204, 21, 0.18)", focus: "#a0a4ac2e",
  },
};

/** Colors for telling a few things apart by which they are: each keeps its own on
 * every chart and in the list beside it. Values are in index.css, for both themes. Every pair, the
 * text's ink included, stays apart for eyes that miss red or green, and all of them from the blue
 * and orange of up and down; a name always stands beside the color. */
export const SERIES = { series1: "--series-1", series2: "--series-2", series3: "--series-3",
  series4: "--series-4", series5: "--series-5" } as const;
export type SeriesTone = keyof typeof SERIES;

const HEX = /^#[0-9a-f]{6}$/i;
export const isHex = (value: unknown): value is string => typeof value === "string" && HEX.test(value);

function channels(hex: string) {
  return [1, 3, 5].map((index) => parseInt(hex.slice(index, index + 2), 16));
}
const toLinear = (value: number) => {
  const c = value / 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
};
const toByte = (value: number) => {
  const c = value <= 0.0031308 ? 12.92 * value : 1.055 * value ** (1 / 2.4) - 0.055;
  return Math.max(0, Math.min(255, Math.round(c * 255)));
};

/** WCAG relative luminance and contrast ratio. */
export function luminance(hex: string) {
  const [r, g, b] = channels(hex).map(toLinear);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
export function contrast(a: string, b: string) {
  const [high, low] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (high + 0.05) / (low + 0.05);
}

function toOklab(hex: string) {
  const [r, g, b] = channels(hex).map(toLinear);
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
  ];
}
function fromOklab([L, a, b]: number[]) {
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
  const rgb = [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ];
  return `#${rgb.map((value) => toByte(value).toString(16).padStart(2, "0")).join("")}`;
}

/** `share` of `color` over `base`, mixed in OKLab like CSS color-mix(in oklab). */
export function mix(base: string, color: string, share: number) {
  const from = toOklab(base);
  const to = toOklab(color);
  return fromOklab(from.map((value, index) => value + (to[index] - value) * share));
}

/** The two colors a choice stands for in the light theme; a custom choice without both colors falls
 * back to the default. */
export function resolve(choice: ColorChoice): Pair {
  if (choice.preset === "custom") {
    return isHex(choice.up) && isHex(choice.down) ? { up: choice.up.toLowerCase(), down: choice.down.toLowerCase() } : PRESETS.us;
  }
  return PRESETS[choice.preset] ?? PRESETS.us;
}

const tint = (color: string, theme: "light" | "dark", share: "soft" | "flash") =>
  mix(TINTS[theme].ground, color, TINTS[theme][share]);

/** The lowest contrast of a text color on the grounds it is drawn on: the theme's surfaces and its
 * own soft tint, in the dark theme also its flash. */
export function weakestContrast(color: string, dark = false) {
  const grounds = dark
    ? [...Object.values(DARK_SURFACES), tint(color, "dark", "soft"), tint(color, "dark", "flash")]
    : [...Object.values(SURFACES), tint(color, "light", "soft")];
  return Math.min(...grounds.map((ground) => contrast(color, ground)));
}

/** A picked color for the dark theme: itself when it can be read there, else as much lighter as it
 * takes, in the same hue. */
export function brightened(color: string) {
  const steps = 40;
  for (let step = 0; step <= steps; step += 1) {
    const lighter = mix(color, "#ffffff", step / steps);
    if (weakestContrast(lighter, true) >= MIN_CONTRAST) return lighter;
  }
  return "#ffffff";
}

function darkPair(choice: ColorChoice): Pair {
  if (choice.preset !== "custom") return DARK_PRESETS[choice.preset] ?? DARK_PRESETS.us;
  if (!isHex(choice.up) || !isHex(choice.down)) return DARK_PRESETS.us;
  const { up, down } = resolve(choice);
  return { up: brightened(up), down: brightened(down) };
}

export function paletteOf(choice: ColorChoice, dark = false): Palette {
  const theme = dark ? "dark" : "light";
  const { up, down } = dark ? darkPair(choice) : resolve(choice);
  return {
    up, upSoft: tint(up, theme, "soft"), upFlash: tint(up, theme, "flash"),
    down, downSoft: tint(down, theme, "soft"), downFlash: tint(down, theme, "flash"),
    ...INKS[theme],
  };
}

/** Label color (white or near-black) that reads best on a filled tile. */
export function labelOn(fill: string, { darkLabel, lightLabel }: Pick<ChartInks, "darkLabel" | "lightLabel"> = INKS.light) {
  return contrast(lightLabel, fill) >= contrast(darkLabel, fill) ? lightLabel : darkLabel;
}

// ---- Current choice: cached in this browser, confirmed by the server. ----

const STORAGE_KEY = "iirp.colors";

function cachedChoice(): ColorChoice {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "null") as ColorChoice | null;
    if (saved && PRESET_ORDER.includes(saved.preset)) return saved;
  } catch {
    /* Storage can be blocked or hold an old value; the default applies. */
  }
  return DEFAULT_CHOICE;
}

let current: ColorChoice = DEFAULT_CHOICE;
let palette: Palette = paletteOf(DEFAULT_CHOICE);
const listeners = new Set<() => void>();

const VARIABLES: [keyof Tones, string][] = [
  ["up", "--up"], ["upSoft", "--up-soft"], ["upFlash", "--up-flash"],
  ["down", "--down"], ["downSoft", "--down-soft"], ["downFlash", "--down-flash"],
];

function apply() {
  if (typeof document === "undefined") return;
  const style = document.documentElement.style;
  for (const [key, name] of VARIABLES) style.setProperty(name, palette[key]);
}

/** Use a choice now (tokens and charts), and remember it in this browser. */
export function setColorChoice(choice: ColorChoice) {
  const same = choice.preset === current.preset && choice.up === current.up && choice.down === current.down;
  current = { preset: choice.preset, up: choice.up ?? null, down: choice.down ?? null };
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(current));
  } catch {
    /* Not cached; the server's value still applies on the next load. */
  }
  if (!same) redraw();
}

function redraw() {
  palette = paletteOf(current, isDark());
  apply();
  listeners.forEach((listener) => listener());
}

/** Called once before the first render, after the theme's (initTheme), so the cached colors paint first. */
export function initColors() {
  current = cachedChoice();
  redraw();
  onTheme(redraw);
}

export const colorChoice = () => current;

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The current palette; components that draw with it re-render when it changes. */
export function usePalette() {
  return useSyncExternalStore(subscribe, () => palette, () => palette);
}
