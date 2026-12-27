import type { Page } from "@playwright/test";

/** A text below WCAG AA (4.5, or 3 for large type) on its page: its ratio, words and size. */
export type LowContrast = { ratio: number; text: string; size: number; color: string };

/** Answers the page's display settings with one of the up/down color presets, and a theme. */
export async function usePreset(page: Page, preset: "us" | "colorblind" | "asia", theme: "light" | "dark" = "light") {
  await page.route("**/api/v1/display", async route => {
    if (route.request().method() !== "GET") return route.continue();
    const response = await route.fetch();
    const json = await response.json();
    await route.fulfill({ response, json: { ...json, theme, colors: { preset, up: null, down: null } } });
  });
}

/**
 * Every text drawn on the page (or in the open dialog) whose contrast with the ground behind it is
 * too low, lowest first, one entry for each pair of colors. A canvas turns the computed colors
 * into sRGB, so oklch() and color-mix() are measured like any other; translucent colors and
 * opacity are laid over what is behind them, with entrances ended first. Not measured: icons,
 * disabled controls, text hidden from sight, text over an image or gradient, and a dash alone (it
 * stands for no value).
 */
export async function lowContrast(page: Page): Promise<LowContrast[]> {
  return page.evaluate(() => {
    type Color = { r: number; g: number; b: number; a: number };
    for (const animation of document.getAnimations()) {
      const end = animation.effect?.getComputedTiming().endTime;
      if (typeof end === "number" && Number.isFinite(end)) animation.finish();
    }
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 1;
    const pen = canvas.getContext("2d", { willReadFrequently: true })!;
    const known = new Map<string, Color>();
    const parse = (value: string) => {
      let color = known.get(value);
      if (!color) {
        pen.clearRect(0, 0, 1, 1);
        pen.fillStyle = "#000";
        pen.fillStyle = value;
        pen.fillRect(0, 0, 1, 1);
        const [r, g, b, a] = pen.getImageData(0, 0, 1, 1).data;
        known.set(value, color = { r, g, b, a: a / 255 });
      }
      return color;
    };
    const over = (top: Color, under: Color): Color => {
      const mix = (a: number, b: number) => a * top.a + b * (1 - top.a);
      return { r: mix(top.r, under.r), g: mix(top.g, under.g), b: mix(top.b, under.b), a: 1 };
    };
    const linear = (value: number) => {
      const c = value / 255;
      return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    };
    const luminance = (c: Color) => 0.2126 * linear(c.r) + 0.7152 * linear(c.g) + 0.0722 * linear(c.b);
    const found = new Map<string, { ratio: number; text: string; size: number; color: string }>();
    const dialog = document.querySelector("[role=dialog]");
    const walker = document.createTreeWalker(dialog ?? document.body, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const text = walker.currentNode.textContent!.trim();
      const element = walker.currentNode.parentElement;
      if (!text || !element || /^[—–-]$/.test(text)) continue;
      const box = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      if (!box.width || !box.height || style.visibility === "hidden"
        || element.closest("[aria-hidden=true], .sr-only, svg, :disabled, [aria-disabled=true]")) continue;
      const grounds: Color[] = [];
      let opacity = 1, solid = false, image = false;
      for (let node: Element | null = element; node; node = node.parentElement) {
        const own = getComputedStyle(node);
        opacity *= Number(own.opacity);
        // Behind a solid ground nothing shows, but the opacity of what holds it still counts.
        if (solid) continue;
        if (own.backgroundImage !== "none") image = true;
        const ground = parse(own.backgroundColor);
        if (ground.a > 0) grounds.push(ground);
        solid = ground.a > 0.99;
      }
      if (opacity < 0.05 || image) continue;
      const ground = grounds.reduceRight((under, color) => over(color, under), { r: 255, g: 255, b: 255, a: 1 });
      const ink = parse(style.color);
      const [low, high] = [luminance(over({ ...ink, a: ink.a * opacity }, ground)), luminance(ground)]
        .sort((a, b) => a - b);
      const ratio = (high + 0.05) / (low + 0.05);
      const size = parseFloat(style.fontSize);
      const large = size >= 24 || size >= 18.66 && Number(style.fontWeight) >= 700;
      if (ratio >= (large ? 3 : 4.5)) continue;
      const key = [style.color, ground.r, ground.g, ground.b].map(String).join("|");
      if (!found.has(key)) found.set(key, { ratio: Math.round(ratio * 100) / 100, text: text.slice(0, 40), size,
        color: style.color });
    }
    return [...found.values()].sort((a, b) => a.ratio - b.ratio);
  });
}
