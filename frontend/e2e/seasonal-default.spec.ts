import { test, expect, sample, translated, editConditions } from "./fixtures";
import type { Page, Request } from "@playwright/test";

type Kind = "monthly" | "interval";
const DEFAULT = "/api/v1/analyses/default";

/**
 * Serve the seeded DEMO research as the page's default research (the synthetic stack has no
 * worker to make one), as SPY against the S&P 500 when `market`. Counts how often it is asked.
 */
async function serveDefault(page: Page, kind: Kind, { market = false, superseded = false } = {}) {
  const view = await (await page.request.get(`/api/v1/analyses/${sample[kind]}`)).json();
  if (superseded) {
    // The next session's bars are saved; the scheduler has not made the next round yet.
    view.freshness = { ...view.freshness, superseded: true };
    await page.route(`**/api/v1/analyses/${view.id}`, route => route.request().method() === "GET"
      ? route.fulfill({ json: view }) : route.continue());
  }
  if (market) {
    view.params = { ...view.params, tickers: ["SPY"], benchmark: "^GSPC" };
    view.results = view.results.map((item: Record<string, unknown>) => (
      { ...item, symbol: "SPY", tracks_benchmark: true }));
    await page.route(`**/api/v1/analyses/${view.id}`, route => route.request().method() === "GET"
      ? route.fulfill({ json: view }) : route.continue());
  }
  const asked = { default: 0 };
  await page.route(url => url.pathname === DEFAULT, route => {
    asked.default++;
    return route.fulfill({ json: { analysis: view } });
  });
  return asked;
}

/** Requests to the API by method and path, as the page makes them. */
function requests(page: Page) {
  const made: Request[] = [];
  page.on("request", request => { if (new URL(request.url()).pathname.startsWith("/api/")) made.push(request); });
  return (method: string, path: string) => made.filter(request => request.method() === method
    && new URL(request.url()).pathname === path).length;
}

const saveLast = (page: Page, kind: Kind, values: Record<string, unknown>) =>
  page.addInitScript(([key, value]) => localStorage.setItem(key, value),
    [`iirp.analysis.conditions.${kind}`, JSON.stringify({ benchmark: null, sector_benchmark: null,
      start: "09-20", end: "10-15", ...values })]);

for (const kind of ["monthly", "interval"] as const) {
  test(`the ${kind} page opens on its default research without starting one`, async ({ page }) => {
    const asked = await serveDefault(page, kind);
    const count = requests(page);
    await page.goto(`/analysis/${kind}`);
    await expect(page.locator("[data-summary-item=tickers]")).toHaveValue("DEMO");
    await expect(page.locator("main canvas:visible, main svg:visible").first()).toBeVisible();
    expect(new URL(page.url()).search).toBe("");
    expect(asked.default).toBe(1);
    // Read once with the default: neither a run nor a second read of the same research.
    expect(count("POST", "/api/v1/analyses")).toBe(0);
    expect(count("GET", `/api/v1/analyses/${sample[kind]}`)).toBe(0);
    // Nothing has run here before: no conditions to restore.
    await expect(page.locator("[data-restore-conditions]")).toHaveCount(0);
  });
}

test("a superseded default research is not fetched again from the page", async ({ page }) => {
  await serveDefault(page, "monthly", { superseded: true });
  const count = requests(page);
  await page.goto("/analysis/monthly");
  await expect(page.locator("[data-summary-item=tickers]")).toHaveValue("DEMO");
  await page.waitForTimeout(2000);
  // The scheduler makes the next one; the page neither refetches nor leaves the default.
  expect(count("POST", `/api/v1/analyses/${sample.monthly}/refresh`)).toBe(0);
  expect(new URL(page.url()).search).toBe("");
});

test("a link naming tickers opens them, not the default research", async ({ page, text }) => {
  const asked = await serveDefault(page, "monthly");
  await page.goto("/analysis/monthly?tickers=SAMP");
  await expect(page.getByRole("textbox", { name: text("ui.analysis.form.tickers"), exact: true }))
    .toHaveValue("SAMP");
  await expect(page.locator("[data-condition-summary]")).toHaveCount(0);
  expect(asked.default).toBe(0);
});

test("restore last conditions runs the conditions last used here", async ({ page }) => {
  await saveLast(page, "monthly", { tickers: ["READY2"], years: 20 });
  await serveDefault(page, "monthly");
  await page.goto("/analysis/monthly");
  await expect(page.locator("[data-summary-item=tickers]")).toHaveValue("DEMO");
  const run = page.waitForRequest(request => request.method() === "POST"
    && new URL(request.url()).pathname === "/api/v1/analyses");
  await page.locator("[data-restore-conditions]").click();
  const body = (await run).postDataJSON();
  expect(body).toMatchObject({ kind: "monthly", tickers: ["READY2"], historical_years: 20,
    benchmark: null });
  await expect.poll(() => new URL(page.url()).searchParams.get("id")).not.toBeNull();
  await expect(page.locator("[data-summary-item=tickers]")).toHaveValue("READY2");
  // A research of the reader's own has nothing to restore.
  await expect(page.locator("[data-restore-conditions]")).toHaveCount(0);
});

test("the past years offer 20 and 30", async ({ page }) => {
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const drawer = await editConditions(page);
  const years = drawer.locator("[data-condition-field=years]");
  await expect(years.getByRole("radio", { name: "20", exact: true })).toBeVisible();
  await years.getByRole("radio", { name: "30", exact: true }).click();
  await expect(years.getByRole("radio", { name: "30", exact: true }))
    .toHaveAttribute("aria-checked", "true");
  const current = new Date(sample.clock).getFullYear();
  await expect(years).toContainText(String(current - 30));
});

test("SPY against the S&P 500 is the market itself, beside restore last", async ({ page, text }) => {
  await saveLast(page, "monthly", { tickers: ["AAPL", "MSFT"], years: 10 });
  await serveDefault(page, "monthly", { market: true });
  await page.goto("/analysis/monthly");
  const tile = page.locator("[data-stat-tile=beat]");
  await expect(tile).toContainText(text("ui.analysis.tile.own_market"));
  await expect(tile).toContainText(text("ui.analysis.tile.own_market_detail"));
  // One tile in place of "beat the S&P 500 in x / n years": no count of years.
  await expect(page.locator("[data-stat-tile=beat]")).toHaveCount(1);
  await expect(tile).not.toContainText("/");
  const restore = page.locator("[data-restore-conditions]");
  await expect(restore).toHaveText(text("ui.analysis.restore_last"));
  await expect(restore).toHaveAttribute("title", /AAPL, MSFT/);
  // The labels keep within their boxes.
  for (const box of [restore, tile]) {
    expect(await box.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  }
  await translated(page);
});

test("an index fund's default research names no sector instead of none twice", async ({ page, text }) => {
  const view = await (await page.request.get(`/api/v1/analyses/${sample.interval}`)).json();
  view.params = { ...view.params, sector_benchmark: "auto" };
  for (const item of view.results) {
    item.data.metadata.sector = { symbol: null, status: "sector_unavailable", source: "none", mode: "auto",
      sector_id: null, industry_group_id: null, fallback: false, reason: null };
    item.data.metadata.sector_comparison_included = true;
  }
  await page.route(url => url.pathname === DEFAULT, route => route.fulfill({ json: { analysis: view } }));
  await page.goto("/analysis/interval");
  await expect(page.locator("[data-sector-note]")).toContainText(text("ui.analysis.sector.not_applicable"));
  await expect(page.locator("[data-sector-badge]")).toHaveCount(0);
});
