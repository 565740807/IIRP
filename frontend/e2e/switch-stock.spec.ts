import type { Page, Route } from "@playwright/test";
import { test, expect } from "./fixtures";
import { chartSpan } from "./stock-page";

test.use({ expectedApiFailures: [{ path: "/api/v1/prices/refresh", status: 503 }] });

const DEMO = "/companies/0000000123";
const TEST = "/companies/0000000125";

/** Follows a link within the app: the page stays loaded, as from the side panel or a search. */
const open = (page: Page, path: string) => page.evaluate((to) => {
  history.pushState({}, "", to);
  dispatchEvent(new PopStateEvent("popstate", { state: {} }));
}, path);

/** Holds the requests that match until ``release``. */
async function hold(page: Page, matches: (url: URL, route: Route) => boolean) {
  let release = () => {};
  const released = new Promise<void>((resolve) => { release = resolve; });
  let held = 0;
  await page.route((url) => url.pathname.startsWith("/api/"), async (route) => {
    if (!matches(new URL(route.request().url()), route)) return route.fallback();
    held += 1;
    await released;
    await route.fallback().catch(() => undefined);
  });
  return { release, held: () => held };
}

test("a company opened from another shows none of its candles or months while its own load",
  async ({ page }) => {
  await page.goto(DEMO);
  const chart = page.getByTestId("overview-chart");
  await expect(chart.locator("canvas").first()).toBeVisible();
  await expect(page.locator("#heat [data-heat]")).toBeVisible();
  const reads = await hold(page, (url) =>
    (url.pathname === "/api/v1/insider/bars" && url.searchParams.get("ticker") === "TEST")
    || url.pathname === "/api/v1/securities/TEST/seasonality");
  await open(page, TEST);
  await expect(page.locator("[data-stock-code]")).toHaveText("TEST");
  await expect.poll(reads.held).toBeGreaterThanOrEqual(2);
  await expect(chart.locator("canvas")).toHaveCount(0);
  await expect(page.locator("#heat [data-heat]")).toHaveCount(0);
  await expect(page.locator("#heat [data-loading]")).toBeVisible();
  reads.release();
  await expect(chart.locator("canvas").first()).toBeVisible();
});

test("another span of the same company keeps the candles on screen while it loads",
  async ({ page }) => {
  await page.goto(DEMO);
  const chart = page.getByTestId("overview-chart");
  await expect(chart.locator("canvas").first()).toBeVisible();
  const reads = await hold(page, (url) => url.pathname === "/api/v1/insider/bars");
  await chartSpan(page, "1y").click();
  await expect.poll(reads.held).toBeGreaterThanOrEqual(1);
  await expect(chart.locator("canvas").first()).toBeVisible();
  reads.release();
});

test("a late answer about one instrument never shows on the next one's page", async ({ page }) => {
  const first = await (await page.request.get("/api/v1/market/QQQ")).json();
  let missing = true;
  await page.route("**/api/v1/market/QQQ", (route) => route.fulfill({ json: missing
    ? { ...first, bars: [], history: { ...first.history, status: "missing" } } : first }));
  let answered = false;
  await page.route("**/api/v1/market/QQQ/history*", async (route) => {
    await route.fulfill({ json: first });
    answered = true;
  });
  const reads = await hold(page, (url) => url.pathname === "/api/v1/market/QQQ/history");
  await page.goto("/market/QQQ");
  await expect(page.locator("[data-market-code]")).toHaveText("QQQ");
  await expect.poll(reads.held).toBe(1);
  missing = false;
  await open(page, "/market/%5EGSPC");
  await expect(page.locator("[data-market-code]")).toHaveText("^GSPC");
  const name = await page.locator("[data-entity-head] h1").innerText();
  const value = await page.locator("[data-market-value]").innerText();
  reads.release();
  await expect.poll(() => answered).toBe(true);
  await page.waitForTimeout(300);
  expect(await page.locator("[data-entity-head] h1").innerText()).toBe(name);
  expect(await page.locator("[data-market-value]").innerText()).toBe(value);
});

test("a price update asked for one symbol shows on its own page only", async ({ page }) => {
  await page.route("**/api/v1/prices/refresh", (route) => route.request().method() === "POST"
    ? route.fulfill({ status: 503, json: { detail: { code: "http.database_busy", params: {} } } })
    : route.fallback());
  const reads = await hold(page, (url, route) =>
    url.pathname === "/api/v1/prices/refresh" && route.request().method() === "POST");
  // Both pages were read before, so going from one to the other shows it at once.
  await page.goto("/market/%5EGSPC");
  await expect(page.locator("[data-refresh-now='^GSPC']")).toBeVisible();
  await open(page, "/market/QQQ");
  await page.locator("[data-refresh-now=QQQ] [data-refresh-button]").click();
  await expect(page.locator("[data-refresh-now=QQQ] [data-refresh-state=running]")).toBeVisible();
  await open(page, "/market/%5EGSPC");
  const other = page.locator("[data-refresh-now='^GSPC']");
  await expect(other.locator("[data-refresh-button]")).toBeEnabled();
  await expect(other.locator("[data-refresh-state=running]")).toHaveCount(0);
  reads.release();
});
