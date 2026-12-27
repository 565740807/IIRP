import { test, expect, sample, translated } from "./fixtures";
import type { Locator, Page } from "@playwright/test";

// SPLT split 8-for-1 and RVRS 1-for-10 after a purchase each (scripts/e2e_data.py): the server
// puts each row in today's shares (100,000 at $25.25, beside the flat synthetic bars) and keeps
// the filed values; the page marks the row and words them on hover.
const SPLT = "/companies/0000000191";
const RVRS = "/companies/0000000192";
const WIDTHS = [[1366, 768], [2000, 1100]] as const;

/** The split mark of the insiders' list, in the large view, which has room for every figure. */
async function tradeSplitMark(page: Page) {
  await expect(page.locator("#insider [data-split]").first()).toBeVisible();
  await page.locator("#insider > header").getByRole("button").last().click();
  const mark = page.getByRole("dialog").locator("[data-split]").first();
  // The price moves when the before/after windows replace dashes with returns.
  for (const column of ["before", "after_n"]) await expect(rowOf(mark).locator(`[data-column=${column}]`)).toHaveText(/\d%$/);
  return mark;
}
const rowOf = (mark: Locator) => mark.locator("xpath=ancestor::*[@role='row'][1]");

async function hoverText(page: Page, mark: Locator) {
  await mark.hover();
  const tip = page.getByRole("tooltip");
  await expect(tip).toBeVisible();
  return tip;
}

test("a purchase before a split shows in today's shares with the filed values on hover", async ({ page }) => {
  await page.goto(`${SPLT}?tab=insider&range=10t`);
  const mark = await tradeSplitMark(page);
  await expect(mark).toHaveText("8:1");
  const row = rowOf(mark);
  await expect(row).toContainText("$25.25");
  await expect(row).toContainText("100,000");
  const tip = await hoverText(page, mark);
  await expect(tip).toContainText("12,500 shares at $202.00");
  await expect(tip).toContainText("the 8:1 split on");
});

test("a purchase before a reverse split shows in today's shares", async ({ page }) => {
  await page.goto(`${RVRS}?tab=insider&range=10t`);
  const mark = await tradeSplitMark(page);
  await expect(mark).toHaveText("1:10");
  const row = rowOf(mark);
  await expect(row).toContainText("$25.25");
  await expect(row).toContainText("100,000");
  const tip = await hoverText(page, mark);
  await expect(tip).toContainText("1,000,000 shares at $2.5");
  await expect(tip).toContainText("the 1:10 reverse split on");
});

test("the overview's chart, its recent trades and the trade's page are in today's shares", async ({ page }) => {
  await page.goto(SPLT);
  await expect(page.getByTestId("overview-chart")).not.toHaveAttribute("data-markers", "0");
  await expect(page.locator("#insider [data-split]").first()).toHaveText("8:1");
  await page.goto(`/transactions/${sample.split_splt}`);
  const mark = page.locator("main [data-split]").first();
  await expect(mark).toHaveText("8:1");
  await expect(mark.locator("xpath=..")).toContainText("$25.25");
});

test("the split mark and its note fit beside the date at each width", async ({ page, text }) => {
  for (const [width, height] of WIDTHS) {
    await page.setViewportSize({ width, height });
    await page.goto(`${SPLT}?tab=insider&range=10t`);
    const mark = await tradeSplitMark(page);
    await expect(mark).toBeVisible();
    const cell = mark.locator("xpath=ancestor::*[@role='gridcell'][1]");
    const [box, area] = await Promise.all([mark.boundingBox(), cell.boundingBox()]);
    expect(box!.x + box!.width).toBeLessThanOrEqual(area!.x + area!.width + 0.5);
    expect(box!.height).toBeLessThan(20);
    const tip = await hoverText(page, mark);
    const filed = text("ui.trades.split_tip").split("{{")[0].trim();
    await expect(tip).toContainText(filed);
    const lines = await tip.evaluate((node) => node.scrollWidth <= node.clientWidth);
    expect(lines).toBe(true);
    await page.mouse.move(0, 0);
    await page.goto(SPLT);
    await expect(page.locator("#insider [data-split]").first()).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await translated(page);
  }
});
