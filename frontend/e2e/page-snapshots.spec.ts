import { test, expect, sample, pauseClock } from "./fixtures";

const cases = [
  { name: "home board", page: "/", path: "/api/v1/watchlist/board",
    scope: "[data-watchlist-rail]", rows: "[data-watch-row]" },
  { name: "Insider overview", page: "/insiders?tab=large_buys", path: "/api/v1/insider/overview",
    scope: "main", rows: "[data-row-id]" },
];

for (const item of cases) {
  test(`${item.name}: stale snapshot stays visible during background refresh`, async ({ page }) => {
    await page.clock.install({ time: new Date(sample.clock) });
    let current = false;
    let reads = 0;
    await page.route((url) => url.pathname === item.path, async (route) => {
      const response = await route.fetch();
      reads += 1;
      const headers = response.headers();
      delete headers["content-length"];
      const json = await response.json();
      if (item.path.endsWith("/overview")) json.quotes_pending = current ? 0 : 1;
      await route.fulfill({ response, json, headers: { ...headers,
        "x-overview-snapshot": current ? "current" : "stale" } });
    });
    await page.goto(item.page);
    const scope = page.locator(item.scope);
    const rows = scope.locator(item.rows);
    await expect(rows.first()).toBeVisible();
    await expect(scope.locator("[data-page-updating]")).toBeVisible();
    const before = await rows.count();
    await pauseClock(page);
    if (item.path.endsWith("/overview")) {
      await page.clock.fastForward(40_100);
      // An old snapshot's pending count must not produce a false stalled-price warning.
      await expect(scope.locator("[data-wait-note]")).toHaveCount(0);
      await expect(scope.locator("[data-page-updating]")).toBeVisible();
    }
    const start = reads;
    current = true;
    const updated = page.waitForResponse((response) =>
      new URL(response.url()).pathname === item.path
      && response.headers()["x-overview-snapshot"] === "current");
    await page.clock.fastForward(20_100);
    await updated;
    await expect.poll(() => reads).toBeGreaterThan(start);
    // The paused clock also holds TanStack Query's batched render notification.
    await expect.poll(async () => {
      await page.clock.runFor(50);
      return scope.locator("[data-page-updating]").count();
    }).toBe(0);
    await expect(rows).toHaveCount(before);
    await expect(scope.locator("[role=alert]")).toHaveCount(0);
  });

  test(`${item.name}: stale snapshot notice fits in the translated page`,
    async ({ page, text }) => {
    await page.setViewportSize({ width: 1366, height: 900 });
    await page.route((url) => url.pathname === item.path, async (route) => {
      const response = await route.fetch();
      await route.fulfill({ response, headers: { ...response.headers(),
        "x-overview-snapshot": "stale" } });
    });
    await page.goto(item.page);
    const notice = page.locator(`${item.scope} [data-page-updating]`);
    await expect(notice).toHaveText(text("ui.wait.updating"));
    await expect(notice).toBeVisible();
    expect(await notice.evaluate((element) => element.scrollWidth <= element.clientWidth + 1))
      .toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
      .toBe(true);
    await page.screenshot({ path: test.info().outputPath("stale-snapshot.png") });
  });
}
