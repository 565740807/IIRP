import { test, expect, sample } from "./fixtures";
import { chartSpan } from "./stock-page";
import type { Locator, Page, Request } from "@playwright/test";

const DEMO = "/companies/0000000123";
const HISTORY = /\/api\/v1\/companies\/0000000123\?/;
const SELLER = "SYNTHETIC DAILY SELLER";

/** DEMO as a company whose insider sells on every weekday of the last six months. */
async function dailySeller(page: Page) {
  await page.route(HISTORY, async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    const clock = Date.parse(sample.clock);
    const items = [];
    for (let back = 182; back >= 1; back -= 1) {
      const day = new Date(clock - back * 86_400_000);
      if (day.getUTCDay() % 6 === 0) continue;
      const date = day.toISOString().slice(0, 10);
      items.push({ ...json.data.items[0], id: `daily-${date}`, accession: `daily-${date}`,
        table: "I", code: "S", direction: "D", transaction_date: date, date_anomaly: false,
        shares: "1000", price: "25.00", amount: "25000.00", currency: "USD", ticker: "DEMO",
        owners: [{ ...json.data.items[0].owners[0], name: SELLER }] });
    }
    await route.fulfill({ response, json: { ...json, data: { ...json.data, items: items.reverse(),
      next_cursor: null } } });
  });
}

const chartOf = (page: Page, id: string) => page.getByTestId(id).locator("[role=img]");

/**
 * DEMO's overview chart once drawn in full. The session's provisional candle is read only after
 * the chart is on screen, and drawing it closes any hover text, so a hover waits for it.
 */
async function overviewChart(page: Page) {
  const read = page.waitForResponse((response) => response.url().endsWith("/api/v1/prices/today")
    && response.request().postDataJSON().symbol === "DEMO");
  await page.goto(DEMO);
  const overview = chartOf(page, "overview-chart");
  await expect(overview.locator("canvas").first()).toBeVisible();
  // A candle comes back only when it is newer than the saved bars, so the chart shows it.
  const { today } = await (await read).json();
  if (today) await expect(overview).toHaveAttribute("data-today-candle", today.state);
  await page.waitForLoadState("networkidle");
  await drawnInFull(overview);
  return overview;
}

/** Waits for the chart's last redraw: the page's other reads (levels, events, notes) draw it again
 * as they come, after the candles are on screen. */
async function drawnInFull(chart: Locator) {
  let last: string | null = null;
  await expect.poll(async () => {
    const before = last;
    last = await chart.getAttribute("data-draws");
    return last !== null && last === before;
  }, { intervals: [1_000] }).toBe(true);
}

async function counts(chart: Locator) {
  await expect(chart).toHaveAttribute("data-mark-mode", /.+/);
  return chart.evaluate((node) => ({ mode: node.getAttribute("data-mark-mode"),
    marks: Number(node.getAttribute("data-marks")),
    bars: Number(node.getAttribute("data-bars")) }));
}

/**
 * Moves along the sales row of the band under the candles until a merged mark's hover text
 * shows; ``bottom`` is the band's distance from the chart's bottom edge.
 */
async function hoverSales(page: Page, chart: Locator, bottom: number) {
  const box = (await chart.boundingBox())!;
  // The sales row is 30% up the 30-pixel band.
  const y = box.y + box.height - bottom - 9;
  const tip = chart.locator("> div").filter({ hasText: SELLER });
  for (let x = box.x + box.width - 60; x > box.x + 8; x -= 3) {
    await page.mouse.move(x, y);
    if (await tip.isVisible()) return tip;
  }
  throw new Error("no merged mark under the candles");
}

test("daily sales merge into no more marks than candles, listed on hover", async ({ page }) => {
  await dailySeller(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  const overview = await overviewChart(page);
  const merged = await counts(overview);
  expect(merged.mode).not.toBe("trade");
  expect(merged.marks).toBeGreaterThan(0);
  expect(merged.marks).toBeLessThanOrEqual(merged.bars);
  const tip = await hoverSales(page, overview, 24);
  await expect(tip).toContainText(/\d+ sales · /);
  await expect(tip).toContainText("1,000 @");

  // Over the stretch of a range of trades the chart zooms; the marks merge by day and are counted again.
  await page.goto(`${DEMO}?tab=insider&range=10t`);
  await expect(page.locator("[data-trades-span]")).toHaveAttribute("aria-pressed", "true");
  const insider = chartOf(page, "overview-chart");
  await expect(insider.locator("canvas").first()).toBeVisible();
  const before = await counts(insider);
  expect(before.mode).toBe("week");
  expect(before.marks).toBeLessThanOrEqual(before.bars);
  await hoverSales(page, insider, 44);
  const box = (await insider.boundingBox())!;
  await page.mouse.move(box.x + box.width - 80, box.y + box.height / 3);
  await expect.poll(async () => {
    await page.mouse.wheel(0, -400);
    return (await counts(insider)).mode;
  }, { timeout: 15_000 }).toBe("day");
  const zoomed = await counts(insider);
  expect(zoomed.bars).toBeLessThan(before.bars);
  expect(zoomed.marks).toBeLessThanOrEqual(zoomed.bars);
});

test("a company with few trades keeps a triangle per trade", async ({ page }) => {
  await page.goto(DEMO);
  const overview = chartOf(page, "overview-chart");
  await expect(overview.locator("canvas").first()).toBeVisible();
  const sparse = await counts(overview);
  expect(sparse.mode).toBe("trade");
  await expect(page.getByTestId("overview-chart"))
    .toHaveAttribute("data-markers", String(sparse.marks));
});

test("a merged mark's hover text stays inside the chart at 1366", async ({ page, text }) => {
  await dailySeller(page);
  await page.setViewportSize({ width: 1366, height: 768 });
  const overview = await overviewChart(page);
  const tip = await hoverSales(page, overview, 24);
  const heading = text("ui.chart.marks.sell_other").replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
    .replace("\\{\\{count\\}\\}", "\\d+");
  await expect(tip).toContainText(new RegExp(heading));
  const [inner, outer] = [(await tip.boundingBox())!, (await overview.boundingBox())!];
  expect(inner.x).toBeGreaterThanOrEqual(outer.x - 1);
  expect(inner.x + inner.width).toBeLessThanOrEqual(outer.x + outer.width + 1);
  expect(inner.y).toBeGreaterThanOrEqual(outer.y - 1);
  expect(inner.y + inner.height).toBeLessThanOrEqual(outer.y + outer.height + 1);
  // No line runs past the box.
  expect(await tip.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);
});

/**
 * Holds the session's candle read (of ``symbol``, else of any stock) until ``release``, which
 * answers that there is none: the page renders again with the chart's data as it was.
 */
async function holdToday(page: Page, symbol?: string) {
  const open = new Set<Request>();
  const api = (request: Request) => request.url().includes("/api/v1/");
  let shell = false;
  page.on("request", (request) => {
    if (api(request)) open.add(request);
    if (request.url().endsWith("/api/v1/system/health")) shell = true;
  });
  page.on("requestfinished", (request) => open.delete(request));
  page.on("requestfailed", (request) => open.delete(request));
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  let asked = false;
  await page.route("**/api/v1/prices/today", async (route) => {
    if (symbol && route.request().postDataJSON()?.symbol !== symbol) return route.fallback();
    asked = true;
    const response = await route.fetch();
    const json = await response.json();
    await held;
    await route.fulfill({ response, json: { ...json, today: null } });
  });
  return {
    asked: () => asked,
    /** Waits until only the held read is left and the chart is drawn with the others, so a redraw
     * after it would be its own. The held read keeps the page's first reads going, so the shell's
     * (the health mark, the watchlist's signals) start only after their longest wait. */
    alone: async (chart: Locator) => {
      let quiet = 0;
      await expect.poll(() => {
        quiet = shell && open.size <= 1 ? quiet + 1 : 0;
        return quiet;
      }, { intervals: [100], timeout: 15_000 }).toBeGreaterThan(5);
      await drawnInFull(chart);
    },
    /** Answers the held read and waits until the page has rendered with it. */
    answer: async () => {
      const read = page.waitForResponse((response) =>
        response.url().endsWith("/api/v1/prices/today"));
      release();
      await read;
      await page.evaluate(() => new Promise((done) =>
        setTimeout(() => requestAnimationFrame(done), 100)));
    },
  };
}

// Full redraws of a chart, counted in the browser suite's build.
const draws = (chart: Locator) => chart.evaluate((node) => Number(node.getAttribute("data-draws")));

test("hover text stays while a later read leaves the chart as drawn", async ({ page }) => {
  await dailySeller(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  const today = await holdToday(page, "DEMO");
  await page.goto(DEMO);
  const overview = chartOf(page, "overview-chart");
  await expect(overview.locator("canvas").first()).toBeVisible();
  expect((await counts(overview)).mode).not.toBe("trade");
  await expect.poll(today.asked).toBe(true);
  await today.alone(overview);
  const tip = await hoverSales(page, overview, 24);
  const drawn = await draws(overview);
  expect(drawn).toBeGreaterThan(0);
  await today.answer();
  await expect(tip).toBeVisible();
  expect(await draws(overview)).toBe(drawn);

  // Other candles are drawn afresh.
  await chartSpan(page, "1y").click();
  await expect.poll(() => draws(overview)).toBeGreaterThan(drawn);
});

test("the chart beside the insiders keeps its hover text through a rerender", async ({ page }) => {
  await dailySeller(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  const today = await holdToday(page, "DEMO");
  await page.goto(`${DEMO}?tab=insider`);
  const insider = chartOf(page, "overview-chart");
  await expect(insider.locator("canvas").first()).toBeVisible();
  expect((await counts(insider)).mode).toBe("week");
  await expect.poll(today.asked).toBe(true);
  await today.alone(insider);
  const tip = await hoverSales(page, insider, 24);
  const drawn = await draws(insider);
  await today.answer();
  await expect(tip).toBeVisible();
  expect(await draws(insider)).toBe(drawn);
});

test("a mark's hover text stays when the chart is redrawn under a still pointer", async ({ page }) => {
  await dailySeller(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(DEMO);
  const overview = chartOf(page, "overview-chart");
  await expect(overview.locator("canvas").first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  await drawnInFull(overview);
  const tip = await hoverSales(page, overview, 24);
  const drawn = await draws(overview);
  // What an optional module draws over the prices comes after them and draws the chart again,
  // with the trade marks where they were (e2e/features/chartpoints).
  await page.evaluate(() => window.dispatchEvent(new CustomEvent("iirp.e2e.level", { detail: 25 })));
  await expect.poll(() => draws(overview)).toBeGreaterThan(drawn);
  // Longer than a text takes to close.
  await page.waitForTimeout(500);
  await expect(tip).toBeVisible();
});

test("a trade's chart with day lines and windows is not redrawn by a rerender", async ({ page }) => {
  const today = await holdToday(page);
  await page.goto(`/transactions/${sample.transaction}`);
  const chart = page.locator("main [role=img]").filter({ has: page.locator("canvas") });
  await expect(chart.locator("canvas").first()).toBeVisible();
  await expect.poll(today.asked).toBe(true);
  await expect.poll(() => draws(chart)).toBeGreaterThan(0);
  const drawn = await draws(chart);
  await today.answer();
  expect(await draws(chart)).toBe(drawn);
});

// A trade under a 10b5-1 plan says so after its action in the insiders' list, as the
// overview's recent trades do; a trade not under a plan has no mark.
test("the insiders' list marks a 10b5-1 sale after its action", async ({ page }) => {
  await page.route(HISTORY, async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    const base = json.data.items[0];
    const sale = (id: string, flag: string) => ({ ...base, id, accession: id, table: "I", code: "S",
      direction: "D", shares: "1000", price: "25.00", amount: "25000.00", raw_10b5_1_flag: flag });
    await route.fulfill({ response, json: { ...json, data: { ...json.data,
      items: [sale("planned-sale", "1"), sale("plain-sale", "0")], next_cursor: null } } });
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`${DEMO}?tab=insider`);
  const planned = page.locator("#insider [data-row-id=planned-sale]");
  await expect(planned.locator("[data-plan-mark]")).toBeVisible();
  await expect(page.locator("#insider [data-row-id=plain-sale]").locator("[data-plan-mark]"))
    .toHaveCount(0);
});
