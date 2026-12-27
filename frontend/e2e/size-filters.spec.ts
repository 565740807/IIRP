import type { Page } from "@playwright/test";
import { test, expect, translated } from "./fixtures";

// Every company of the seed in the last 90 days: DEMO large, SAMP mid, SMLC small and MICR
// micro (both at their trade price, without saved bars), TEST without a share count.
const COMPANIES = "/insiders?tab=companies&days=90";
const ALL = ["DEMO", "MICR", "SAMP", "SMLC", "TEST"];

async function shown(page: Page) {
  const rows = page.locator("main [data-row-id]");
  await expect(rows.first()).toBeVisible();
  return (await rows.locator("[data-column=company] [data-code]").allInnerTexts())
    .map((ticker) => ticker.trim()).sort();
}

// The switches follow the link, which the router writes after the click: click, then expect.
async function sizePanel(page: Page) {
  await page.locator("[data-more-filters]").click();
  return page.locator("[data-size-filters]");
}

test("size filters are off by default and every company shows with its market cap", async ({ page }) => {
  // Beside the preview a narrower list leaves the column to the settings.
  await page.setViewportSize({ width: 2000, height: 1100 });
  await page.goto(COMPANIES);
  await expect.poll(() => shown(page)).toEqual(ALL);
  await expect(page.locator("[data-size-hidden]")).toHaveCount(0);
  await expect(page).not.toHaveURL(/min_/);
  const cap = (ticker: string) => page.locator("main [data-row-id]", { hasText: ticker }).locator("[data-column=market_cap]");
  await expect(cap("DEMO")).toContainText("B");
  await expect(cap("MICR")).toContainText("≈");
  await expect(cap("TEST")).toHaveText("—");
});

test("switching market cap on starts from the configured value and hides smaller companies", async ({ page, text }) => {
  await page.goto(COMPANIES);
  await expect.poll(() => shown(page)).toEqual(ALL);
  const panel = await sizePanel(page);
  const read = page.waitForResponse((response) => response.url().includes("min_market_cap=10000000000"));
  await panel.getByRole("switch", { name: text("ui.size.market_cap") }).click();
  const data = await (await read).json();
  await expect(page).toHaveURL(/min_market_cap=10000000000/);
  await expect(panel.getByRole("combobox", { name: text("ui.size.market_cap") })).toHaveValue("10000000000");
  await page.keyboard.press("Escape");
  await expect.poll(() => shown(page)).toEqual(["DEMO"]);
  // TEST has no count: hidden, and counted apart.
  expect(data.size_missing).toBeGreaterThan(0);
  const note = page.locator("[data-size-hidden]");
  await expect(note).toContainText(String(data.size_hidden));
  await expect(page.locator("[data-filter-chip=size_market_cap]")).toBeVisible();
  // A lower step keeps the mid and small companies.
  await (await sizePanel(page)).getByRole("combobox", { name: text("ui.size.market_cap") })
    .selectOption("300000000");
  await page.keyboard.press("Escape");
  await expect.poll(() => shown(page)).toEqual(["DEMO", "SAMP", "SMLC"]);
  // One click clears every size filter.
  await note.getByRole("button").click();
  await expect(page).not.toHaveURL(/min_/);
  await expect.poll(() => shown(page)).toEqual(ALL);
  await expect(note).toHaveCount(0);
});

test("dollar volume needs saved bars; price falls back to the trade price", async ({ page, text }) => {
  await page.goto(COMPANIES);
  await expect.poll(() => shown(page)).toEqual(ALL);
  const panel = await sizePanel(page);
  await panel.getByRole("switch", { name: text("ui.size.price") }).click();
  await expect(page).toHaveURL(/min_price=5(&|$)/);
  await expect(panel.getByRole("textbox", { name: text("ui.size.price") })).toHaveValue("5");
  await expect.poll(() => shown(page)).toEqual(ALL);
  const read = page.waitForResponse((response) => response.url().includes("min_dollar_volume=20000000"));
  await panel.getByRole("switch", { name: text("ui.size.dollar_volume") }).click();
  const data = await (await read).json();
  await expect(panel.getByRole("combobox", { name: text("ui.size.dollar_volume") }))
    .toHaveValue("20000000");
  // Every saved series trades about $2.5 million a day; SMLC and MICR have no bars.
  expect(data.companies.total).toBe(0);
  expect(data.size_missing).toBeGreaterThan(0);
  expect(data.size_missing).toBeLessThan(data.size_hidden);
  await page.keyboard.press("Escape");
  await expect(page.locator("[data-size-hidden]")).toContainText(String(data.size_missing));
  await expect(page.locator("[data-filter-chip=size_dollar_volume]")).toBeVisible();
  // The lower step remains a choice after the prefill changes.
  const choices = await sizePanel(page);
  await choices.getByRole("combobox", { name: text("ui.size.dollar_volume") })
    .selectOption("5000000");
  await expect(page).toHaveURL(/min_dollar_volume=5000000/);
});

test("size filter wording and the hidden-rows line fit", async ({ page }) => {
  for (const width of [1366, 1920]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`${COMPANIES}&min_market_cap=10000000000&min_dollar_volume=20000000`);
    const note = page.locator("[data-size-hidden]");
    await expect(note).toBeVisible();
    const panel = await sizePanel(page);
    await expect(panel).toBeVisible();
    for (const box of [note, panel]) {
      expect(await box.evaluate((node) => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
    }
    await translated(page);
  }
});
