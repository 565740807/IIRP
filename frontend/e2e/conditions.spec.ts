import { test, expect, sample, translated, editConditions } from "./fixtures";

test("without a result the conditions stand open in the page", async ({ page, text }) => {
  for (const kind of ["monthly", "earnings"]) {
    await page.goto(`/analysis/${kind}`);
    await expect(page.locator("main [data-slot=start]")).toBeVisible();
    await expect(page.locator("[data-condition-summary]")).toHaveCount(0);
    await expect(page.locator("[data-edit-conditions]")).toHaveCount(0);
  }
  await expect(page.locator("main [data-slot=start]").getByLabel(text("ui.events.dates.symbol"), { exact: true }))
    .toBeVisible();
});

test("a result folds its conditions into a summary that opens a drawer", async ({ page, text }) => {
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const summary = page.locator("[data-condition-summary]");
  await expect(summary).toBeVisible();
  await expect(summary.locator("[data-summary-item=tickers]")).toHaveValue("DEMO");
  await expect(summary.locator("[data-summary-item=years]")).toContainText("2");
  await expect(page.locator("main [data-slot=start]")).toHaveCount(0);
  await translated(page);
  // Keyboard: the button opens the drawer, focus moves in, Escape returns it to the button.
  const edit = page.locator("[data-edit-conditions]");
  await edit.focus();
  await page.keyboard.press("Enter");
  const drawer = page.locator("[data-conditions-drawer]");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByRole("heading", { name: text("ui.analysis.conditions") })).toBeVisible();
  await expect.poll(() => drawer.evaluate(node => node.contains(document.activeElement))).toBe(true);
  const tickers = drawer.getByRole("textbox", { name: text("ui.analysis.form.tickers"), exact: true });
  await expect(tickers).toHaveValue("DEMO");
  // An edit that is not run leaves the summary and, on reopening, the form on the result.
  await tickers.fill("SAMP");
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);
  await expect(edit).toBeFocused();
  await expect(summary.locator("[data-summary-item=tickers]")).toHaveValue("DEMO");
  await editConditions(page);
  await expect(tickers).toHaveValue("DEMO");
  // Running from the drawer closes it, and the summary follows the new result.
  await tickers.fill("READY1");
  const created = page.waitForResponse(r => new URL(r.url()).pathname === "/api/v1/analyses"
    && r.request().method() === "POST");
  await drawer.getByRole("button", { name: text("ui.analysis.form.run"), exact: true }).click();
  expect((await created).status()).toBe(202);
  await expect(drawer).toHaveCount(0);
  await expect(page).not.toHaveURL(new RegExp(`id=${sample.monthly}`));
  await expect(summary.locator("[data-summary-item=tickers]")).toHaveValue("READY1");
});

test("interval and event summaries show the result's own conditions", async ({ page, text }) => {
  await page.goto(`/analysis/interval?id=${sample.interval}`);
  await expect(page.locator("[data-summary-item=interval]")).toContainText("→");
  // A ticker typed for an earlier date fetch does not replace the result's ticker.
  await page.evaluate(() => localStorage.setItem("earnings-dates-symbol", "AAPL"));
  await page.goto(`/analysis/earnings?a=${sample.earnings}`);
  const summary = page.locator("[data-condition-summary]");
  await expect(summary.locator("[data-summary-item=tickers]")).toHaveValue("DEMO");
  await expect(summary.locator("[data-summary-item=n]")).toHaveText(/\d/);
  const drawer = await editConditions(page);
  await expect(drawer.getByLabel(text("ui.events.dates.symbol"), { exact: true })).toHaveValue("DEMO");
  await drawer.getByText(text("ui.events.dates.ai_optional"), { exact: true }).click();
  await expect(drawer.getByRole("textbox", { name: text("ui.analysis.form.tickers"), exact: true }))
    .toHaveValue("DEMO");
  await translated(page);
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);
  await expect(page.locator("[data-edit-conditions]")).toBeFocused();
});

test("a first run hands focus to the summary, and history keeps the drawer shut", async ({
  page, text,
}) => {
  await page.goto("/analysis/monthly");
  const start = page.locator("main [data-slot=start]");
  await start.getByRole("textbox", { name: text("ui.analysis.form.tickers"), exact: true })
    .fill("READY2");
  await start.getByRole("button", { name: text("ui.analysis.form.run"), exact: true }).click();
  await expect(page.locator("[data-summary-item=tickers]")).toHaveValue("READY2");
  // The panel took the focus with it; the button that reopens the conditions has it now.
  await expect(page.locator("[data-edit-conditions]")).toBeFocused();
  const drawer = await editConditions(page);
  // Back to the page without a result, then forward: the drawer stays closed.
  await page.evaluate(() => history.back());
  await expect(start).toBeVisible();
  await page.evaluate(() => history.forward());
  await expect(page.locator("[data-summary-item=tickers]")).toHaveValue("READY2");
  await expect(drawer).toHaveCount(0);
});

test("a ticker searched from a result fills the conditions panel", async ({ page, text }) => {
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  await expect(page.locator("[data-summary-item=tickers]")).toHaveValue("DEMO");
  const search = page.getByRole("combobox", { name: text("ui.search.placeholder") });
  const start = page.locator("main [data-slot=start]");
  const tickers = start.getByRole("textbox", { name: text("ui.analysis.form.tickers"), exact: true });
  // The same page stays mounted: the link's ticker still replaces the draft, then again.
  // Search offers the analysis only for securities stored locally.
  for (const ticker of ["SAMP", "TEST"]) {
    await search.fill(ticker.toLowerCase());
    await page.getByRole("option", { name: text("ui.search.analysis").replace("{{ticker}}", ticker) })
      .click();
    await expect.poll(() => new URL(page.url()).search).toBe(`?tickers=${ticker}`);
    await expect(page.locator("[data-condition-summary]")).toHaveCount(0);
    await expect(tickers).toHaveValue(ticker);
  }
});

test("the conditions open only once the result has loaded", async ({ page, text }) => {
  // A different local draft must not appear in the drawer while the result loads.
  await page.addInitScript(() => localStorage.setItem("iirp.analysis.conditions.monthly",
    JSON.stringify({ tickers: ["AAPL"], years: 10, benchmark: null, sector_benchmark: null,
      start: "01-01", end: "02-01" })));
  let release!: () => void;
  const held = new Promise<void>(done => { release = done; });
  await page.route(`**/api/v1/analyses/${sample.monthly}`, async route => {
    if (route.request().method() === "GET") await held;
    await route.continue();
  });
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const edit = page.locator("[data-edit-conditions]");
  await expect(edit).toBeDisabled();
  await edit.focus();
  await page.keyboard.press("Enter");
  await expect(page.locator("[data-conditions-drawer]")).toHaveCount(0);
  release();
  await expect(edit).toBeEnabled();
  const drawer = await editConditions(page);
  await expect(drawer.getByRole("textbox", { name: text("ui.analysis.form.tickers"), exact: true }))
    .toHaveValue("DEMO");
});

test.describe("a result that fails to load", () => {
  test.use({ expectedApiFailures: [{ path: `/api/v1/analyses/${sample.monthly}`, status: 500 }] });
  test("keeps its conditions closed", async ({ page }) => {
    await page.route(`**/api/v1/analyses/${sample.monthly}`, route => route.fulfill({
      status: 500, json: { detail: { code: "internal" } } }));
    await page.goto(`/analysis/monthly?id=${sample.monthly}`);
    await expect(page.locator("main [role=alert]").first()).toBeVisible({ timeout: 15_000 });
    const edit = page.locator("[data-edit-conditions]");
    await expect(edit).toBeDisabled();
    await edit.focus();
    await page.keyboard.press("Enter");
    await expect(page.locator("[data-conditions-drawer]")).toHaveCount(0);
  });
});

test.describe("a benchmark changed in the drawer", () => {
  const variant = `/api/v1/events/analyses/${sample.earnings}/variant`;
  // Two failures: an array of two objects would read as a [value, options] fixture pair.
  test.use({ expectedApiFailures: [[
    { path: "/api/v1/analyses", status: 500 }, { path: variant, status: 500 },
  ], { option: true }] });
  const failing = { status: 500, json: { detail: { code: "internal" } } };

  test("reruns a monthly study and closes, showing the result or its error", async ({ page }) => {
    await page.goto(`/analysis/monthly?id=${sample.monthly}`);
    const benchmark = page.locator("[data-summary-item=benchmark]");
    const before = await benchmark.innerText();
    let drawer = await editConditions(page);
    await drawer.locator("input[name=market-benchmark]:not(:checked)").first().check();
    await expect(drawer).toHaveCount(0);
    await expect(page).not.toHaveURL(new RegExp(`id=${sample.monthly}`));
    await expect(benchmark).not.toHaveText(before);
    await page.route("**/api/v1/analyses", route => route.request().method() === "POST"
      ? route.fulfill(failing) : route.continue());
    drawer = await editConditions(page);
    await drawer.locator("input[name=market-benchmark]:not(:checked)").first().check();
    await expect(drawer).toHaveCount(0);
    await expect(page.locator("main [role=alert]").first()).toBeVisible();
  });

  test("keeps an event analysis's drawer open and reports there", async ({ page, text }) => {
    let release!: () => void;
    const held = new Promise<void>(done => { release = done; });
    await page.route(`**${variant}`, async route => {
      await held;
      await route.fulfill(failing);
    });
    await page.goto(`/analysis/earnings?a=${sample.earnings}`);
    await expect(page.locator("[data-summary-item=tickers]")).toHaveValue("DEMO");
    const drawer = await editConditions(page);
    await drawer.locator("input[name=market-benchmark]:not(:checked)").first().check();
    const generating = drawer.getByRole("status").filter({ hasText: text("ui.events.generating") });
    await expect(generating).toBeVisible();
    release();
    await expect(drawer.getByRole("alert")).toBeVisible();
    await expect(generating).toHaveCount(0);
    await expect(drawer).toBeVisible();
    await translated(page);
  });
});
