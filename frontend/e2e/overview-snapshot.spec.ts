import type { Page } from "@playwright/test";
import { test, expect } from "./fixtures";

const DEMO = "/companies/0000000123";
const BLOCKS = ["chart", "insider-summary", "insider", "month", "heat"];
// The reads a watched company's page can get from its blocks read ahead.
const HISTORY = /^\/api\/v1\/companies\/0000000123$/;
const SUMMARY = /^\/api\/v1\/companies\/0000000123\/insider-summary$/;
const SEASON = /^\/api\/v1\/securities\/DEMO\/seasonality$/;
const WINDOWS = /^\/api\/v1\/insider\/windows$/;

/** The server's answers to these reads, named as blocks read ahead in ``state``. */
async function readAhead(page: Page, state: "stale" | "current", reads: RegExp[]) {
  await page.route((url) => reads.some((read) => read.test(url.pathname)), async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response,
      headers: { ...response.headers(), "x-overview-snapshot": state } });
  });
}

// The chart says it in the line under it, the other blocks beside their titles.
const updating = (id: string) => id === "chart" ? "[data-chart-foot] [data-block-updating]"
  : `#${id} [data-card-updating]`;
const marked = async (page: Page) => {
  const found = await Promise.all(BLOCKS.map((id) => page.locator(updating(id)).count()));
  return BLOCKS.filter((_, index) => found[index]);
};

const loaded = (page: Page) => Promise.all([SEASON, WINDOWS].map((read) =>
  page.waitForResponse((response) => read.test(new URL(response.url()).pathname))));

test("stale blocks read ahead are marked updating, current ones are not", async ({ page }) => {
  await readAhead(page, "stale", [HISTORY, SUMMARY, SEASON, WINDOWS]);
  await page.goto(DEMO);
  for (const id of BLOCKS) await expect(page.locator(updating(id))).toBeVisible();
  await page.unrouteAll({ behavior: "ignoreErrors" });
  await readAhead(page, "current", [HISTORY, SUMMARY, SEASON, WINDOWS]);
  const read = loaded(page);
  await page.goto("/");
  await page.goto(DEMO);
  await read;
  await expect(page.locator("#month [data-month-line]")).toBeVisible();
  await expect.poll(() => marked(page)).toEqual([]);
});

test("stale windows mark only the trades they price", async ({ page }) => {
  await readAhead(page, "stale", [WINDOWS]);
  const read = loaded(page);
  await page.goto(DEMO);
  await read;
  await expect.poll(() => marked(page)).toEqual(["insider"]);
});

test("stale bars read ahead mark only the chart", async ({ page }) => {
  const BARS = /^\/api\/v1\/insider\/bars$/;
  await readAhead(page, "stale", [BARS]);
  const read = page.waitForResponse((response) => BARS.test(new URL(response.url()).pathname));
  await page.goto(DEMO);
  await read;
  await expect.poll(() => marked(page)).toEqual(["chart"]);
});

test("the sector comes without moving the price or the chart", async ({ page }) => {
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route(/\/api\/v1\/securities\/DEMO\/classification$/, async (route) => {
    await held;
    await route.continue();
  });
  await page.goto(DEMO);
  await expect(page.locator("[data-stock-price]")).toHaveAttribute("data-stock-price", /intraday|close/);
  await expect(page.locator("#chart canvas").first()).toBeVisible();
  const place = () => page.evaluate(() => ["[data-price-line]", "#chart"].map((selector) =>
    Math.round(document.querySelector(selector)!.getBoundingClientRect().top)));
  const before = await place();
  await expect(page.locator("[data-stock-sector]")).toHaveCount(0);
  release();
  await expect(page.locator("[data-stock-sector]")).toBeVisible();
  await expect(page.locator("#facts")).toContainText("XLK");
  expect(await place()).toEqual(before);
});
