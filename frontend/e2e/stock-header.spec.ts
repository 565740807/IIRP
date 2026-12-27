import { pageTitle, test, expect, sample, translated } from "./fixtures";
import { problemsByWindow } from "./layout";
import { chartKind } from "./stock-page";

const DEMO = "/companies/0000000123";
// The regular session in October: 9:30–16:00 US Eastern is 13:30–20:00 UTC on weekdays.
const clock = new Date(sample.clock);
const minutes = clock.getUTCHours() * 60 + clock.getUTCMinutes();
const inSession = clock.getUTCDay() % 6 !== 0 && minutes >= 13 * 60 + 30 && minutes < 20 * 60;

test("the stock header shows the price, today's change and whether it is intraday or the close", async ({ page, text }) => {
  await page.goto(DEMO);
  const price = page.locator("[data-stock-price]");
  await expect(price).toHaveAttribute("data-stock-price", inSession ? "intraday" : "close");
  await expect(price).toContainText(/\$\d+\.\d{2}/);
  await expect(price).toContainText(/[+−]?\d+\.\d{2}%/);
  const mark = text(inSession ? "ui.entity.stock.intraday" : "ui.entity.stock.close").replace(/\s*\{\{\w+\}\}\s*/g, "");
  const time = page.locator("[data-price-time]");
  await expect(time).toContainText(mark);
  // The page's own title, and the way back, here to the insiders as the page was opened directly.
  await expect(pageTitle(page)).toHaveCount(1);
  await expect(page.locator("[data-stock-code]")).toHaveText("DEMO");
  await expect(page.locator("[data-page-back]")).toHaveAttribute("href", "/insiders");
  await translated(page);
});

test("a quote from before the close is labelled with its time, not as the close", async ({ page, text }) => {
  await page.route("**/api/v1/insider/quotes/DEMO", route => route.fulfill({ json: {
    symbol: "DEMO", price: "46.67", currency: "USD", quote_status: "CLOSED",
    quoted_at: "2026-10-09T15:30:00-04:00",
    today: { mode: "close", status: "missing", value: null, delayed: false,
      start_date: "2026-10-08", end_date: "2026-10-09" } } }));
  await page.goto(DEMO);
  const price = page.locator("[data-stock-price]");
  await expect(price).toHaveAttribute("data-stock-price", "quoted");
  const time = page.locator("[data-price-time]");
  await expect(time).toContainText(text("ui.entity.stock.quoted").replace(/\s*\{\{\w+\}\}\s*/g, ""));
  await expect(time).not.toContainText(text("ui.entity.stock.close").replace(/\s*\{\{\w+\}\}\s*/g, ""));
});

test("a stock with neither a quote nor saved closes says so in place of the price", async ({ page }) => {
  // TEST has saved closes in the samples, so the read is answered as for a new listing.
  await page.route("**/api/v1/insider/quotes/TEST", route => route.fulfill({ json: {
    symbol: "TEST", price: null, quote_status: "NOT_FETCHED", reason: null,
    today: { mode: "close", status: "missing", value: null, delayed: false } } }));
  await page.goto("/companies/0000000125");
  await expect(page.locator("[data-stock-price]")).toHaveAttribute("data-stock-price", "missing");
  await expect(page.locator("[data-stock-price]")).toContainText("—");
});

test.describe("a price that fails to load", () => {
  test.use({ expectedApiFailures: [{ path: "/api/v1/insider/quotes/DEMO", status: 500 }] });
  test("shows the error with a retry that brings the price back", async ({ page }) => {
    await page.route("**/api/v1/insider/quotes/DEMO", route => route.fulfill({
      status: 500, json: { detail: { code: "internal" } } }));
    // A new quote and today's candle have the price read again: held, so it comes back by the button.
    let release = () => {};
    const held = new Promise<void>((resolve) => { release = resolve; });
    for (const path of ["insider/quotes", "prices/today"])
      await page.route(`**/api/v1/${path}`, async (route) => { await held; await route.continue(); });
    await page.goto(DEMO);
    const price = page.locator("[data-stock-price]");
    await expect(price).toHaveAttribute("data-stock-price", "error", { timeout: 15_000 });
    await page.unroute("**/api/v1/insider/quotes/DEMO");
    await price.getByRole("button").click();
    await expect(price).toHaveAttribute("data-stock-price", inSession ? "intraday" : "close");
    release();
  });
});

test("the monthly tab starts the analysis of this stock and opens its result", async ({ page }) => {
  // The started analysis is answered with the sample result, so no task is left queued.
  let body: { kind?: string; tickers?: string[] } = {};
  await page.route("**/api/v1/analyses", async route => {
    if (route.request().method() !== "POST") return route.continue();
    body = route.request().postDataJSON();
    await route.fulfill({ response: await page.request.get(`/api/v1/analyses/${sample.monthly}`) });
  });
  await page.goto(DEMO);
  await page.locator("[data-stock-tab=monthly]").click();
  await expect(page).toHaveURL(new RegExp(`/analysis/monthly\\?id=${sample.monthly}`));
  expect(body).toMatchObject({ kind: "monthly", tickers: ["DEMO"] });
  await expect(page.locator("#a-heat tbody tr").first()).toBeVisible();
});

test("a double click on the monthly tab starts one analysis", async ({ page }) => {
  // The answer comes late, so the second click lands while the first start is pending.
  let posts = 0;
  await page.route("**/api/v1/analyses", async route => {
    if (route.request().method() !== "POST") return route.continue();
    posts += 1;
    const response = await page.request.get(`/api/v1/analyses/${sample.monthly}`);
    await new Promise(resolve => setTimeout(resolve, 300));
    await route.fulfill({ response });
  });
  await page.goto(DEMO);
  await page.locator("[data-stock-tab=monthly]").dblclick();
  await expect(page).toHaveURL(new RegExp(`/analysis/monthly\\?id=${sample.monthly}`));
  expect(posts).toBe(1);
});

test.describe("a start that fails", () => {
  test.use({ expectedApiFailures: [{ path: "/api/v1/analyses", status: 500 }] });
  test("opens the page with the code filled in and the error", async ({ page }) => {
    await page.route("**/api/v1/analyses", route => route.request().method() === "POST"
      ? route.fulfill({ status: 500, json: { detail: { code: "internal" } } })
      : route.continue());
    await page.goto(DEMO);
    await page.locator("[data-stock-tab=interval]").click();
    await expect(page).toHaveURL(/\/analysis\/interval\?tickers=DEMO/);
    await expect(page.locator("main [role=alert]")).toHaveCount(1);
  });
});

test("the earnings tab opens the earnings page with the code filled in", async ({ page, text }) => {
  await page.goto(DEMO);
  await page.locator("[data-stock-tab=earnings]").click();
  await expect(page).toHaveURL(/\/analysis\/earnings\?tickers=DEMO/);
  await expect(page.getByRole("textbox", { name: text("ui.events.dates.symbol") })).toHaveValue("DEMO");
});

test("the price view opens from the keyboard and leads back", async ({ page }) => {
  await page.goto(DEMO);
  const market = page.locator("[data-stock-tab=market]");
  await market.focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\?tab=market/);
  await expect(page.locator("[data-section-tab=market]")).toHaveAttribute("aria-current", "page");
  await expect(page.locator("[data-testid=stock-market] canvas").first()).toBeVisible();
  // The title names the first saved day, not a fixed span.
  await expect(page.locator("[data-market-since]")).toHaveCount(1);
  await expect(page.locator("[data-testid=entity-chart], [data-layout=entity]")).toHaveCount(0);
  await page.goBack();
  await expect(page.locator("[data-layout=entity]")).toBeVisible();
  await market.click();
  await page.locator("main [data-page-back]").click();
  await expect(page.locator("[data-layout=entity]")).toBeVisible();
});

test("the chart is a line until candles are chosen, which is remembered", async ({ page }) => {
  await page.goto(DEMO);
  const canvas = page.locator("#chart canvas").first();
  await expect(canvas).toBeVisible();
  await expect(chartKind(page, "line")).toHaveAttribute("data-state", "on");
  await canvas.evaluate((node) => { node.setAttribute("data-same", ""); });
  await chartKind(page, "candles").click();
  await expect(chartKind(page, "candles")).toHaveAttribute("data-state", "on");
  // Drawn again in the same place, not made anew.
  await expect(page.locator("#chart canvas[data-same]")).toHaveCount(1);
  await page.reload();
  await expect(chartKind(page, "candles")).toHaveAttribute("data-state", "on");
});

test("pointing at the chart reads that session in the price's place", async ({ page }) => {
  await page.goto(DEMO);
  const chart = page.locator("#chart");
  await expect(chart.locator("canvas").first()).toBeVisible();
  const price = page.locator("[data-stock-price]");
  await expect(price).toHaveAttribute("data-stock-price", /intraday|close/);
  const top = () => chart.evaluate((node) => node.getBoundingClientRect().top);
  const before = await top();
  const box = (await chart.boundingBox())!;
  await page.mouse.move(box.x + box.width / 3, box.y + box.height / 2);
  await expect(page.locator("[data-read-price]")).toHaveText(/^\$\d/);
  await expect(price).toHaveCount(0);
  expect(await top()).toBe(before);
  await page.mouse.move(box.x + 10, box.y - 60);
  await expect(price).toHaveCount(1);
  await expect(page.locator("[data-read-price]")).toHaveCount(0);
});

test("a watched stock's marks stand in the head and stay once the page is seen", async ({ page }) => {
  const board = await (await page.request.get("/api/v1/watchlist/board")).json();
  let seen = 0;
  let readAfter = 0;
  await page.route("**/api/v1/watchlist/board", async (route) => {
    if (seen) readAfter += 1;
    const items = board.items.map((item: { ticker: string }) => item.ticker !== "DEMO" ? item : { ...item,
      marks: seen ? [] : [{ kind: "insider", at: sample.clock, anchor: "insider", text: "Two insiders sold" }] });
    await route.fulfill({ json: { ...board, items } });
  });
  await page.route("**/api/v1/watchlist/DEMO/seen", async (route) => {
    seen += 1;
    await route.fulfill({ json: { items: [], limit: 500, acknowledged_at: null, move_threshold: 5 } });
  });
  await page.goto(DEMO);
  const news = page.locator("[data-stock-news] a", { hasText: "Two insiders sold" });
  await expect(news).toBeVisible();
  await expect.poll(() => seen).toBeGreaterThan(0);
  await expect.poll(() => readAfter).toBeGreaterThan(0);
  await expect(news).toBeVisible();
  await news.click();
  await expect(page.locator("#insider")).toHaveAttribute("data-highlight", "");
  // A stock that is not watched has no such line.
  await page.goto("/companies/0000000140");
  await expect(page.locator("#chart canvas").first()).toBeVisible();
  await expect(page.locator("[data-stock-news]")).toHaveCount(0);
});

test("the header fits 1366 pixels without overflowing", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto(DEMO);
  await expect(page.locator("[data-stock-price]")).toHaveAttribute("data-stock-price", /intraday|close/);
  const overflow = await page.evaluate(() => {
    const right = document.querySelector("main")!.getBoundingClientRect().right;
    return {
      page: document.documentElement.scrollWidth > innerWidth,
      header: [...document.querySelectorAll("main [data-stock-tab], main [data-price-line], main [data-chart-controls], main h1")]
        .filter(node => node.getBoundingClientRect().right > right + 1).length,
    };
  });
  expect(overflow).toEqual({ page: false, header: 0 });
});

test("a long name without a price stays on one line, whole on hover, at 1366 pixels", async ({ page, text }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  const name = "Cohen & Steers Tax-Advantaged Preferred Securities and Income Fund";
  await page.route(/\/api\/v1\/companies\/0000000123(\?|$)/, async route => {
    const json = await (await route.fetch()).json();
    await route.fulfill({ json: { ...json, data: { ...json.data, entity: { ...json.data.entity, name } } } });
  });
  await page.route("**/api/v1/insider/quotes/DEMO", route => route.fulfill({ json: {
    symbol: "DEMO", price: null, quote_status: "STALE", reason: "market.quote_kept",
    today: { mode: "close", status: "missing", value: null, delayed: false,
      start_date: "2026-10-08", end_date: "2026-10-09" } } }));
  await page.goto(DEMO);
  const price = page.locator("[data-stock-price]");
  await expect(price).toHaveAttribute("data-stock-price", "missing");
  await expect(price).toContainText(text("ui.entity.stock.no_quote"));
  await expect(pageTitle(page)).toContainText(/Cohen & Steers/i);
  await expect(pageTitle(page)).toHaveAttribute("title", /Cohen & Steers/i);
  expect((await pageTitle(page).boundingBox())!.height).toBeLessThan(24);
  await expect(page.locator("#chart canvas").first()).toBeVisible();
  const chart = (await page.locator("#chart").boundingBox())!;
  expect(chart.height).toBeGreaterThan(200);
  expect(chart.y + chart.height).toBeLessThan(768);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

for (const [width, height] of [[1366, 768], [2000, 1100]]) {
  test(`the chart and the topic stay put as the company comes at ${width}×${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    let release = () => {};
    const held = new Promise<void>((resolve) => { release = resolve; });
    await page.route(/\/api\/v1\/companies\/0000000123(\?|$)/, async (route) => {
      await held;
      await route.continue().catch(() => undefined);
    });
    await page.goto(DEMO);
    await expect(page.locator("[data-layout=entity]")).toBeVisible();
    await expect(page.locator("[data-stock-price=loading]")).toBeVisible();
    const place = () => page.evaluate(() => ["#chart", "#insider-summary"].map((selector) =>
      Math.round(document.querySelector(selector)!.getBoundingClientRect().top)));
    const before = await place();
    release();
    await expect(page.locator("[data-stock-price]")).toHaveAttribute("data-stock-price", /intraday|close/);
    await expect(page.locator("[data-stock-actions] button").first()).toBeVisible();
    await expect(page.locator("[data-stock-sector]")).toBeVisible();
    for (const [index, top] of (await place()).entries())
      expect(Math.abs(top - before[index])).toBeLessThanOrEqual(1);
    await translated(page);
  });
}

for (const touch of [false, true]) {
  test.describe(touch ? "for fingers" : "for a mouse", () => {
    test.use({ hasTouch: touch, isMobile: touch });
    test(`the page fits every window ${touch ? "for fingers" : "for a mouse"}`, async ({ page }) => {
      test.setTimeout(90_000);
      await page.goto(DEMO);
      await expect(page.locator("#chart canvas").first()).toBeVisible();
      await expect(page.locator("[data-heat]")).toBeVisible();
      await page.waitForLoadState("networkidle");
      expect(await problemsByWindow(page)).toEqual({});
    });
  });
}

for (const [width, height] of [[1366, 768], [2000, 1100]]) {
  test(`today's price and a session pointed at move neither the chart nor the buttons at ${width}×${height}`, async ({ page }) => {
    test.skip(!inSession, "Today's price has its button only in the session.");
    await page.setViewportSize({ width, height });
    let release = () => {};
    const held = new Promise<void>((resolve) => { release = resolve; });
    // The month's figures, read apart from the chart, say whether today's price is in them.
    await page.route(/\/api\/v1\/securities\/DEMO\/seasonality(\?|$)/, async (route) => {
      await held;
      await route.continue().catch(() => undefined);
    });
    await page.goto(DEMO);
    const chart = page.locator("#chart");
    await expect(chart.locator("canvas").first()).toBeVisible();
    await expect(page.locator("[data-stock-price]")).toHaveAttribute("data-stock-price", "intraday");
    const today = page.locator("[data-stock-actions] [data-today-switch]");
    const others = page.locator("[data-stock-actions] > :not([data-today-switch])");
    await expect(others.first()).toBeVisible();
    await expect(today).toHaveCount(0);
    const place = () => page.evaluate(() => ["#chart", "[data-stock-actions] > :not([data-today-switch])"]
      .flatMap((selector) => [...document.querySelectorAll(selector)].map((node) => {
        const { left, top } = node.getBoundingClientRect();
        return [Math.round(left), Math.round(top)];
      })));
    // How many buttons there are depends on the installed features: measured once they stay.
    let before = await place();
    await expect(async () => {
      const last = before;
      await page.waitForTimeout(300);
      before = await place();
      expect(before).toEqual(last);
    }).toPass();
    release();
    await expect(today).toBeVisible();
    await expect.poll(place).toEqual(before);
    // One row: every button as high as the first.
    expect(new Set(before.slice(1).map(([, top]) => top)).size).toBe(1);
    const box = (await chart.boundingBox())!;
    await page.mouse.move(box.x + box.width / 3, box.y + box.height / 2);
    await expect(page.locator("[data-read-price]")).toBeVisible();
    expect(await place()).toEqual(before);
  });
}
