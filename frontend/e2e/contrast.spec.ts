import { test, expect, homeRows, sample } from "./fixtures";
import type { Page } from "@playwright/test";
import { paletteOf } from "../src/lib/colors";
import { lowContrast, usePreset } from "./contrast";
import { address, pages } from "./pages";

// Every page is measured before the test fails.
const softly = expect.configure({ soft: true, timeout: 4000 });

// Each page, and what shows that its data is drawn.
const PAGES: [string, string, (page: Page) => Promise<unknown>][] = [
  ["home", "/", homeRows],
  ["stock", "/companies/0000000123", page => expect(page.locator("[data-layout=entity] canvas").first()).toBeVisible()],
  ["stock's trades", "/companies/0000000123?tab=insider&rows=focus&range=10t",
    page => expect(page.locator("main [role=radio][aria-checked=true]").first()).toBeVisible()],
  ["sectors", "/sectors", page => expect(page.locator("main [data-list] [data-row-id]").first()).toBeVisible()],
  ["rotation", "/sectors?tab=rotation&month=3", page => expect(page.locator("#r-heat tbody tr").first()).toBeVisible()],
  ["sector calendar", "/sectors?tab=calendar", page => expect(page.locator("#sector-events tbody a").first()).toBeVisible()],
  ["calendar events", "/analysis/calendar", page => expect(page.locator("[data-calendar-event]").first()).toBeVisible()],
  ["monthly", `/analysis/monthly?id=${sample.monthly}`, page => expect(page.locator("main canvas").first()).toBeVisible()],
];

for (const preset of ["us", "colorblind"] as const) {
  test(`the text of the main pages stands out from its ground (${preset} colors)`, async ({ page }) => {
    test.slow();
    await page.setViewportSize({ width: 2000, height: 1100 });
    await usePreset(page, preset);
    for (const [name, href, drawn] of PAGES) {
      await page.goto(href);
      await drawn(page);
      await page.waitForLoadState("networkidle");
      await softly.poll(() => lowContrast(page), { message: name }).toEqual([]);
    }
  });
}

test.describe("in the dark theme", () => {
  test.describe.configure({ mode: "parallel" });
  // The up and down colors are variables of the root element: each preset's in turn, on one page.
  const PRESETS = (["us", "colorblind", "asia"] as const).map((preset) => {
    const { up, upSoft, upFlash, down, downSoft, downFlash } = paletteOf({ preset }, true);
    return [preset, { "--up": up, "--up-soft": upSoft, "--up-flash": upFlash,
      "--down": down, "--down-soft": downSoft, "--down-flash": downFlash }] as const;
  });

  for (const link of pages) test(`the text of ${link} stands out from its ground`, async ({ page }) => {
    await page.setViewportSize({ width: 2000, height: 1100 });
    await usePreset(page, "us", "dark");
    await page.goto(address(link));
    await page.waitForLoadState("networkidle");
    await expect(page.locator("html")).toHaveClass(/\bdark\b/);
    for (const [preset, variables] of PRESETS) {
      await page.evaluate((values) => {
        for (const [name, value] of Object.entries(values)) document.documentElement.style.setProperty(name, value);
      }, variables);
      await softly.poll(() => lowContrast(page), { message: preset }).toEqual([]);
    }
  });
});
