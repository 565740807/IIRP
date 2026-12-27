import type { Page } from "@playwright/test";
import { test, expect, sample, twoTickerInterval } from "./fixtures";
import { layoutProblems } from "./layout";

const top = async (page: Page, selector: string) =>
  Math.round((await page.locator(selector).first().boundingBox())!.y);
const bottom = async (page: Page, selector: string) => {
  const box = (await page.locator(selector).first().boundingBox())!;
  return Math.round(box.y + box.height);
};

for (const [width, height] of [[1440, 900], [1366, 768]]) {
  test(`monthly leads with the conclusion and the months at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.goto(`/analysis/monthly?id=${sample.monthly}`);
    await expect(page.locator("#a-heat tbody tr").first()).toBeVisible();
    // The sentence and its figures come first; the months and the ranking beside them follow in
    // the first screen, then the table of every year.
    expect(await bottom(page, "[data-stat-tiles]")).toBeLessThan(await top(page, "#a-months"));
    expect(await top(page, "#a-months [data-column-bars]")).toBeLessThan(height);
    expect(await top(page, "#a-ranking")).toBe(await top(page, "#a-months"));
    expect(await top(page, "#a-heat")).toBeGreaterThan(await bottom(page, "#a-months") - 1);
    // Annual highs and lows sit beside the years' chart on a wide window, not above it.
    await expect(page.locator("#a-extrema")).toBeVisible();
    expect(await top(page, "#a-extrema")).toBeGreaterThan(await top(page, "#a-candles"));
    // The month in progress is marked in the header; median and up rows are its footer.
    await expect(page.locator("#a-heat thead [aria-current=date]")).toHaveCount(1);
    await expect(page.locator("#a-heat tfoot tr")).toHaveCount(2);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
      .toBe(true);
  });
}

test("a month chosen in the chart, the table or the ranking changes the whole page", async ({ page }) => {
  await page.goto(`/analysis/monthly?id=${sample.monthly}&m=3`);
  const sentence = page.locator("[data-result-headline]");
  const details = page.locator("#a-details h2");
  const [first, title] = [await sentence.innerText(), await details.innerText()];
  await page.locator("#a-months [data-column='5'] button").click();
  await expect(page).toHaveURL(/[?&]m=5(&|$)/);
  await expect(sentence).not.toHaveText(first);
  await expect(details).not.toHaveText(title);
  await expect(page.locator("#a-months [data-column='5'] button")).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("#a-ranking [data-row-id='5']")).toHaveAttribute("aria-selected", "true");
  await page.locator("#a-ranking [data-row-id='3']").click();
  await expect(page).toHaveURL(/[?&]m=3(&|$)/);
  await expect(sentence).toHaveText(first);
  await expect(details).toHaveText(title);
});

// Pinned at the bottom of a tall window; a short one would hide the header and every year under it.
for (const [height, pinned] of [[480, false], [600, true], [900, true]] as const) {
  test(`monthly heat table footer at 1440×${height}`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height });
    await page.goto(`/analysis/monthly?id=${sample.monthly}`);
    const foot = page.locator("#a-heat tfoot");
    await expect(page.locator("#a-heat tbody tr").first()).toBeVisible();
    await page.locator("#a-heat").evaluate((card) => card.scrollIntoView());
    await expect(foot).toHaveCSS("position", pinned ? "sticky" : "static");
    expect(await top(page, "#a-heat tfoot")).toBeGreaterThanOrEqual(
      await bottom(page, "#a-heat tbody tr"));
  });
}

test("the conclusion stays in the first screen with a full summary and source line", async ({
  page,
}) => {
  // As a real result reads: a benchmark, the sector it compares with and local long-term prices
  // make the summary and the source line longer than the synthetic result's.
  const view = await (await page.request.get(`/api/v1/analyses/${sample.monthly}`)).json();
  view.params = {
    ...view.params, benchmark: "^GSPC", sector_benchmark: "auto", historical_years: 10 };
  for (const result of view.results)
    result.data.metadata = { ...result.data.metadata, sector_comparison_included: true,
      sector: { symbol: "XLK", status: "available", source: "sp500_gics", mode: "auto",
        sector_id: "information_technology", industry_group_id: null, fallback: false,
        reason: null } };
  view.freshness = { ...view.freshness, research_cutoff: "2026-10-09", note: null, sources: [
    { symbol: "DEMO", fetched_at: sample.clock, expires_at: sample.clock, local: true }] };
  await page.route(`**/api/v1/analyses/${sample.monthly}`, route => route.fulfill({ json: view }));
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  await expect(page.locator("[data-summary-item=sector]")).toBeVisible();
  await expect(page.locator("[data-source-line]")).toBeVisible();
  await expect(page.locator("#a-heat tbody tr").first()).toBeVisible();
  expect(await bottom(page, "#a-summary")).toBeLessThanOrEqual(420);
  expect(await layoutProblems(page, "[data-condition-summary]")).toEqual([]);
});

test("the years legend swatch matches the benchmark tick", async ({ page, text }) => {
  const view = await (await page.request.get(`/api/v1/analyses/${sample.monthly}`)).json();
  view.params = { ...view.params, benchmark: "^GSPC" };
  for (const result of view.results)
    for (const period of result.data.periods)
      for (const candle of period.years) candle.benchmark_change = "0.01";
  await page.route(`**/api/v1/analyses/${sample.monthly}`, route => route.fulfill({ json: view }));
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const years = page.locator("#a-candles");
  const tick = years.locator("[data-tick]").first();
  await expect(tick).toBeVisible();
  const name = text("ui.analysis.benchmark.GSPC");
  const swatch = years.locator("[data-column-key=tick]", { hasText: name })
    .locator("span[aria-hidden]").first();
  const color = (node: Element) => getComputedStyle(node).backgroundColor;
  expect(await swatch.evaluate(color)).toBe(await tick.evaluate(color));
});

test("monthly years switch between bars and candles; every year is in the details", async ({ page }) => {
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const years = page.locator("#a-candles");
  await expect(years.locator("[data-column-bars] li").first()).toBeVisible();
  await expect(years.locator("canvas")).toHaveCount(0);
  await years.getByRole("radio").nth(1).click();
  await expect(years.locator("canvas").first()).toBeVisible();
  await expect(years.locator("[data-column-bars]")).toHaveCount(0);
  await expect(page.locator("#a-details [data-row-id]").first()).toBeVisible();
});

test("the large view of the ranking has every column", async ({ page }) => {
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  await page.locator("[data-rank-all]").click();
  const view = page.getByRole("dialog");
  await expect(view.locator("[data-row-id]")).toHaveCount(12);
  await view.locator("[data-column-settings]").click();
  const settings = page.locator("[data-column-menu]");
  await expect(settings.getByRole("checkbox", { checked: false }).first()).toBeVisible();
});

test("monthly ranking rows stay one line high", async ({ page }) => {
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const rows = page.locator("#a-ranking [data-row-id]");
  await expect(rows.first()).toBeVisible();
  expect((await rows.first().boundingBox())!.height).toBeLessThanOrEqual(40);
});

test("an interval of one ticker shows each year, and spreads only against something", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/analysis/interval?id=${sample.interval}`);
  const bars = page.locator("#a-candles [data-column-bars] li");
  await expect(bars.first()).toBeVisible();
  // Its own box alone says no more than the figures.
  await expect(page.locator("#a-box")).toHaveCount(0);
  await expect(page.locator('[data-contents-id="a-box"]')).toHaveCount(0);
  expect(await top(page, "[data-result-headline]")).toBeLessThan(await top(page, "#a-candles"));
  expect(await top(page, "#a-candles [data-column-bars]")).toBeLessThanOrEqual(560);
  // With a benchmark its excess is a second box.
  const view = await (await page.request.get(`/api/v1/analyses/${sample.interval}`)).json();
  view.params = { ...view.params, benchmark: "^GSPC" };
  await page.route(`**/api/v1/analyses/${sample.interval}`, route => route.fulfill({ json: view }));
  await page.reload();
  await expect(page.locator("#a-box [data-box-chart='2']")).toBeVisible();
});

test("an interval of several tickers keeps the box plot after the years", async ({ page }) => {
  await twoTickerInterval(page);
  await page.goto(`/analysis/interval?id=${sample.interval}`);
  await expect(page.locator("#a-candles [data-column-bars]")).toBeVisible();
  await expect(page.locator("#a-box")).toBeVisible();
  expect(await top(page, "#a-candles")).toBeLessThan(await top(page, "#a-box"));
});

for (const kind of ["monthly", "interval"]) {
  test(`${kind} names local long-term daily prices in the source line`, async ({ page, text }) => {
    const identifier = sample[kind];
    const view = await (await page.request.get(`/api/v1/analyses/${identifier}`)).json();
    view.freshness = { ...view.freshness, research_cutoff: "2026-10-09", note: null, sources: [
      { symbol: "DEMO", fetched_at: sample.clock, expires_at: sample.clock, local: true }] };
    await page.route(`**/api/v1/analyses/${identifier}`, route => route.fulfill({ json: view }));
    await page.goto(`/analysis/${kind}?id=${identifier}`);
    const line = page.locator("[data-source-line]");
    for (const part of text("ui.analysis.source.local").split("{{day}}"))
      await expect(line).toContainText(part.trim());
    await expect(line).not.toContainText(text("ui.analysis.source.cache").split(" · ")[0]);
  });
}

test("the earnings summary names where the dates come from", async ({ page, text }) => {
  await page.goto(`/analysis/earnings?a=${sample.earnings}`);
  const item = page.locator("[data-summary-item=date_source]");
  await expect(item).toHaveText(text("ui.events.summary.date_source")
    .replace("{{sources}}", text("ui.events.dates.provider.ai")));
  // Between the event count and n, as the result was run.
  const keys = await page.locator("[data-summary-item]").evaluateAll(nodes =>
    nodes.map(node => node.getAttribute("data-summary-item")));
  expect(keys.slice(0, 4)).toEqual(["tickers", "events", "date_source", "n"]);
});
