import type { Page, Route } from "@playwright/test";
import { test, expect, sample } from "./fixtures";

const failing = { status: 500, json: { detail: { code: "internal" } } };
const retry = (page: Page, text: (key: string) => string) =>
  page.locator("main").getByRole("button", { name: text("ui.view.retry") }).first();

/** Fails ``pattern`` until the returned function is called. */
async function failUntil(page: Page, pattern: string, method = "GET") {
  let fails = true;
  await page.route(pattern, (route) => fails && route.request().method() === method
    ? route.fulfill(failing) : route.fallback());
  return () => { fails = false; };
}

test.describe("a list that cannot be read", () => {
  test.use({ expectedApiFailures: [[
    { path: "/api/v1/feed", status: 500 }, { path: "/api/v1/sectors/candles", status: 500 },
    { path: "/api/v1/analyses/default", status: 500 },
  ], { option: true }] });

  test("the home trades say so and are read again on request", async ({ page, text }) => {
    const recover = await failUntil(page, "**/api/v1/feed?*");
    await page.goto("/");
    await expect(page.locator("main [role=alert]").first()).toBeVisible();
    await expect(page.getByText(text("ui.feed.empty"))).toHaveCount(0);
    recover();
    await retry(page, text).click();
    await expect(page.getByTestId("feed-list")).toBeVisible();
  });

  test("the sectors' charts say so instead of having no data", async ({ page, text }) => {
    const recover = await failUntil(page, "**/api/v1/sectors/candles?*");
    await page.goto("/sectors?view=kline");
    await expect(page.locator("main [role=alert]").first()).toBeVisible();
    await expect(page.getByText(text("ui.sectors.no_chart"))).toHaveCount(0);
    recover();
    await retry(page, text).click();
    await expect(page.locator("main canvas").first()).toBeVisible();
  });

  test("the default study says so instead of only how to start one", async ({ page, text }) => {
    const recover = await failUntil(page, "**/api/v1/analyses/default?*");
    await page.goto("/analysis/monthly");
    await expect(page.locator("main [role=alert]").first()).toBeVisible();
    recover();
    await retry(page, text).click();
    await expect(page.locator("main [role=alert]")).toHaveCount(0);
  });
});

test.describe("prices that cannot be asked for", () => {
  // A final price read can finish after Playwright has already handled the route.
  test.use({ routeTeardown: "ignoreErrors" });
  test.use({ expectedApiFailures: [[
    { path: "/api/v1/insider/prices", status: 500 },
    { path: `/api/v1/transactions/${sample.transaction}`, status: 500 },
  ], { option: true }] });
  const PRICES = "**/api/v1/insider/prices";

  test("a company's chart stops spinning and offers a retry", async ({ page, text }) => {
    await page.route("**/api/v1/insider/windows?*", async (route) => {
      const body = await (await route.fetch()).json();
      if (page.isClosed()) return;
      for (const state of Object.values<any>(body.tickers))
        Object.assign(state, { status: "not_fetched", fetched_at: null });
      await route.fulfill({ json: body });
    });
    await page.route("**/api/v1/insider/bars?*", async (route) => {
      const body = await (await route.fetch()).json();
      if (page.isClosed()) return;
      await route.fulfill({ json: { ...body, bars: [] } });
    });
    await failUntil(page, PRICES, "POST");
    await page.goto("/companies/0000000123");
    const chart = page.getByTestId("overview-chart");
    await expect(chart.locator("[data-wait-note]")).toBeVisible();
    const again = page.waitForRequest((request) => request.url().includes("/insider/prices"));
    await chart.getByRole("button", { name: text("ui.view.retry") }).click();
    await again;
  });

  /** The sample trade with its prices in ``status`` and no candles; ``broken()``: the read fails. */
  const trade = (page: Page, status: string, broken = () => false) =>
    page.route(`**/api/v1/transactions/${sample.transaction}?*`, async (route) => {
      if (broken()) return route.fulfill(failing);
      const body = await (await route.fetch()).json();
      if (page.isClosed()) return;
      Object.assign(body.data.price_context, { status, bars: [] });
      await route.fulfill({ json: body });
    });

  test("a trade's chart does too", async ({ page, text }) => {
    await trade(page, "NOT_FETCHED");
    await failUntil(page, PRICES, "POST");
    await page.goto(`/transactions/${sample.transaction}`);
    await expect(page.locator("[data-wait-note]")).toBeVisible();
    const again = page.waitForRequest((request) => request.url().includes("/insider/prices"));
    await page.locator("[data-wait-note]").getByRole("button", { name: text("ui.view.retry") }).click();
    await again;
  });

  test("a trade stays on screen when reading it again fails", async ({ page, text }) => {
    let broken = false;
    await trade(page, "FETCHING", () => broken);
    await page.goto(`/transactions/${sample.transaction}`);
    const fact = page.getByText(text("ui.detail.security"), { exact: true });
    await expect(fact).toBeVisible();
    let failures = 0;
    page.on("response", (response) => {
      if (response.status() === 500 && response.url().includes(sample.transaction)) failures += 1;
    });
    broken = true;
    // The page reads the trade every three seconds while its prices are fetched; a failed read is
    // asked once more before it counts as one.
    await expect.poll(() => failures).toBeGreaterThanOrEqual(2);
    await page.waitForTimeout(300);
    await expect(fact).toBeVisible();
  });
});

test("sector rotation names the basis its table was ranked by", async ({ page }) => {
  await page.goto("/sectors?tab=rotation");
  const title = page.locator("#r-heat h2");
  await expect(title).toBeVisible();
  const before = await title.innerText();
  const held: Route[] = [];
  await page.route("**/api/v1/sectors/rotation?*", (route) => { held.push(route); });
  await page.evaluate(() => {
    history.pushState({}, "", "/sectors?tab=rotation&rank=relative");
    dispatchEvent(new PopStateEvent("popstate", { state: {} }));
  });
  await expect.poll(() => held.length).toBe(1);
  await expect(title).toHaveText(before);
  await held[0].continue();
  await expect(title).not.toHaveText(before);
});

test("a company without trades in the range says so in place of its trades", async ({ page, text }) => {
  await page.goto("/companies/0000000123?tab=insider&range=2020-01-01..2020-02-01");
  await expect(page.locator("#insider")).toContainText(text("ui.entity.empty"));
  await expect(page.locator("#insider").locator(".animate-spin, [data-slot=skeleton]")).toHaveCount(0);
});
