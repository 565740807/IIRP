import { test, expect, sample, translated, modal } from "./fixtures";
import { layoutProblems } from "./layout";
import type { Page } from "@playwright/test";

const created = (page: Page) => page.waitForRequest(r =>
  new URL(r.url()).pathname === "/api/v1/analyses" && r.method() === "POST");
const summaryField = (page: Page, text: (key: string) => string) =>
  page.locator("[data-condition-summary]")
    .getByRole("textbox", { name: text("ui.analysis.form.tickers"), exact: true });

test("monthly: the summary's ticker field runs the result's other conditions", async ({
  page, text,
}) => {
  const shown = await (await page.request.get(`/api/v1/analyses/${sample.monthly}`)).json();
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const field = summaryField(page, text);
  await expect(field).toHaveValue("DEMO");
  await expect(field).toBeEditable();
  await expect(field).toHaveAttribute("placeholder", /\w/);
  const years = page.locator("[data-summary-item=years]");
  const before = await years.innerText();
  await field.fill("ready1");
  // What will run is named under the field before it runs, and describes the field.
  const review = page.locator("[data-summary-review]");
  await expect(review).toContainText("READY1");
  await expect(field).toHaveAttribute("aria-describedby", (await review.getAttribute("id"))!);
  await expect(field).not.toHaveAttribute("aria-expanded");
  const request = created(page);
  await field.press("Enter");
  const body = (await request).postDataJSON();
  expect(body.tickers).toEqual(["READY1"]);
  expect(body.historical_years).toBe(shown.params.historical_years);
  expect(body.benchmark ?? null).toBe(shown.params.benchmark ?? null);
  expect(body.kind).toBe("monthly");
  await expect(page).not.toHaveURL(new RegExp(`id=${sample.monthly}`));
  await expect(field).toHaveValue("READY1");
  await expect(years).toHaveText(before);
  await expect(page.locator("[data-conditions-drawer]")).toHaveCount(0);
  await translated(page);
});

test("monthly: the result's own tickers do not run again", async ({ page, text }) => {
  const commands: { tickers: string[] }[] = [];
  page.on("request", r => {
    if (new URL(r.url()).pathname === "/api/v1/analyses" && r.method() === "POST")
      commands.push(r.postDataJSON());
  });
  // A link that named the first conditions: the result replaces it once it reruns.
  await page.goto(`/analysis/monthly?tickers=DEMO&years=5&id=${sample.monthly}`);
  const field = summaryField(page, text);
  await expect(field).toHaveValue("DEMO");
  const button = page.locator("[data-condition-summary]")
    .getByRole("button", { name: text("ui.analysis.summary.run"), exact: true });
  await expect(button).toBeDisabled();
  await field.press("Enter");
  await field.fill("demo");
  await expect(button).toBeDisabled();
  await field.press("Enter");
  await expect(page.locator("[data-conditions-drawer]")).toHaveCount(0);
  // Only the changed tickers that follow run.
  await field.fill("READY1");
  await expect(button).toBeEnabled();
  const request = created(page);
  await field.press("Enter");
  await request;
  expect(commands.map((body) => body.tickers)).toEqual([["READY1"]]);
  await expect(page).not.toHaveURL(new RegExp(`id=${sample.monthly}`));
  await expect(field).toHaveValue("READY1");
  const url = new URL(page.url());
  for (const name of ["tickers", "years", "start", "end"])
    expect(url.searchParams.has(name)).toBe(false);
});

test("monthly: codes that cannot run are explained under the field", async ({ page, text }) => {
  const commands: unknown[] = [];
  page.on("request", r => {
    if (new URL(r.url()).pathname === "/api/v1/analyses" && r.method() === "POST")
      commands.push(r.postDataJSON());
  });
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const field = summaryField(page, text);
  const review = page.locator("[data-summary-review]");
  for (const [symbol, status] of [["BAD/FORMAT", "invalid"], ["NODATA", "no_data"]]) {
    await field.fill(symbol);
    await field.press("Enter");
    await expect(review.locator(`[data-ticker-status=${status}]`)).toBeVisible();
    // The reason stays in view after leaving the field.
    await field.blur();
    await expect(review.locator(`[data-ticker-status=${status}]`)).toBeVisible();
  }
  expect(commands).toEqual([]);
  await field.fill(Array.from({ length: 21 }, (_, i) => `T${i}`).join(" "));
  await expect(review).toContainText("21 / 20");
  await expect(page.locator("[data-condition-summary]")
    .getByRole("button", { name: text("ui.analysis.summary.run"), exact: true })).toBeDisabled();
  // Escape returns to the result's tickers and closes the explanation.
  await field.press("Escape");
  await expect(field).toHaveValue("DEMO");
  await expect(review).toHaveCount(0);
  expect(commands).toEqual([]);
});

test("monthly: a summary value opens the drawer at its field", async ({ page, text }) => {
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const years = page.locator("[data-summary-item=years]");
  await expect(years).toHaveAttribute("title", new RegExp(await years.innerText()));
  await expect(years).toHaveAttribute("aria-haspopup", "dialog");
  await years.click();
  const drawer = page.locator("[data-conditions-drawer]");
  await expect(drawer).toBeVisible();
  const inYears = () => page.evaluate(() =>
    !!document.activeElement?.closest('[data-condition-field="years"]'));
  await expect.poll(inYears).toBe(true);
  await expect(drawer.getByRole("heading", { name: text("ui.analysis.conditions") })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);
  await expect(years).toBeFocused();
  // The benchmark opens at its current choice; the button still opens the drawer itself.
  await page.locator("[data-summary-item=benchmark]").click();
  await expect.poll(() => page.evaluate(() => {
    const active = document.activeElement as HTMLInputElement | null;
    return !!active?.closest('[data-condition-field="benchmark"]') && active.checked;
  })).toBe(true);
  await page.keyboard.press("Escape");
  await page.locator("[data-edit-conditions]").click();
  await expect.poll(() => drawer.evaluate(node => node === document.activeElement))
    .toBe(true);
  await page.keyboard.press("Escape");
  await expect(page.locator("[data-edit-conditions]")).toBeFocused();
});

test("interval: several tickers run from the summary keep the interval", async ({
  page, text,
}) => {
  const shown = await (await page.request.get(`/api/v1/analyses/${sample.interval}`)).json();
  await page.goto(`/analysis/interval?id=${sample.interval}`);
  const field = summaryField(page, text);
  await expect(field).toHaveValue("DEMO");
  await field.fill("READY1 READY2");
  const request = created(page);
  await page.locator("[data-condition-summary]")
    .getByRole("button", { name: text("ui.analysis.summary.run"), exact: true }).click();
  const body = (await request).postDataJSON();
  expect(body.tickers).toEqual(["READY1", "READY2"]);
  expect([body.start_mmdd, body.end_mmdd])
    .toEqual([shown.params.start_mmdd, shown.params.end_mmdd]);
  await expect(field).toHaveValue("READY1, READY2");
  // The interval value opens the drawer at the interval.
  await page.locator("[data-summary-item=interval]").click();
  await expect.poll(() => page.evaluate(() =>
    !!document.activeElement?.closest('[data-condition-field="interval"]'))).toBe(true);
});

test("earnings: one ticker fetches its dates, then runs with the result's n", async ({
  page, text,
}) => {
  const result = await (await page.request.get(`/api/v1/events/analyses/${sample.earnings}`))
    .json();
  const events = result.tickers[0].result.rows.map((row: any, i: number) => ({
    ...row, ticker: "READY1", accession: `synthetic-${i}`, date_source: "sec_yahoo",
    source_url: "https://www.sec.gov/Archives/" }));
  const fetches: unknown[] = [];
  await page.route("**/api/v1/events/earnings-dates", route => {
    fetches.push(route.request().postDataJSON());
    return route.fulfill({ status: 202, json: { batch_id: "summary-dates" } });
  });
  await page.route("**/api/v1/events/earnings-dates/summary-dates", route => route.fulfill({
    json: { batch_id: "summary-dates", status: "SUCCEEDED", events, errors: [],
      progress: { checked: 3, total: 3, failed: 0, remaining_seconds: 0, discovering: false },
      fetched_at: sample.clock } }));
  let saved: any = null;
  await page.route("**/api/v1/events/sets", async route => {
    if (route.request().method() !== "POST") return route.continue();
    saved = route.request().postDataJSON();
    await route.fulfill({ status: 201, json: {
      set: { id: "summary", kind: "earnings", title: "READY1", events },
      analysis: { analysis_id: sample.earnings, batch_id: result.batch_id, reused: true } } });
  });
  await page.goto(`/analysis/earnings?a=${sample.earnings}`);
  const field = summaryField(page, text);
  await expect(field).toHaveValue("DEMO");
  // Earnings dates are fetched one ticker at a time.
  await field.fill("DEMO READY1");
  await field.press("Enter");
  await expect(page.locator("[data-summary-review]"))
    .toContainText(text("ui.analysis.tickers.single"));
  expect(fetches).toEqual([]);
  await field.fill("READY1");
  await field.press("Enter");
  await expect(page.locator("[data-conditions-drawer]")).toBeVisible();
  const dialog = modal(page);
  await expect(dialog.getByTestId("earnings-date-list")).toBeVisible();
  await expect(dialog.getByRole("heading")).toContainText("READY1");
  expect(fetches).toEqual([expect.objectContaining({ symbol: "READY1" })]);
  await translated(page);
  await dialog.getByRole("button", { name: text("ui.analysis.form.run"), exact: true }).click();
  await expect(page.locator("[data-conditions-drawer]")).toHaveCount(0);
  expect(saved.n).toBe(result.n);
  expect(JSON.parse(saved.text).events.every((event: any) => event.ticker === "READY1")).toBe(true);
});

test("earnings: the result's own ticker opens its dates without fetching them", async ({
  page, text,
}) => {
  const fetches: unknown[] = [];
  await page.route("**/api/v1/events/earnings-dates", route => {
    fetches.push(route.request().postDataJSON());
    return route.fulfill({ status: 202, json: { batch_id: "own-dates" } });
  });
  await page.route("**/api/v1/events/earnings-dates/own-dates", route => route.fulfill({
    json: { batch_id: "own-dates", status: "SUCCEEDED", events: [], errors: [],
      progress: { checked: 1, total: 1, failed: 0, remaining_seconds: 0, discovering: false },
      fetched_at: sample.clock } }));
  await page.goto(`/analysis/earnings?a=${sample.earnings}`);
  const field = summaryField(page, text);
  await expect(field).toHaveValue("DEMO");
  await field.press("Enter");
  const drawer = page.locator("[data-conditions-drawer]");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByRole("textbox", { name: text("ui.events.dates.symbol"), exact: true }))
    .toHaveValue("DEMO");
  // The dates are fetched only when asked: the one request is the button's.
  const fetch = drawer.getByRole("button", { name: text("ui.events.dates.fetch"), exact: true });
  await expect(fetch).toBeEnabled();
  await fetch.click();
  await expect.poll(() => fetches.length).toBe(1);
  expect(fetches).toEqual([expect.objectContaining({ symbol: "DEMO" })]);
});

test("events: tickers from the summary fill the prompt for their dates", async ({
  page, text,
}) => {
  await page.goto(`/analysis/events?a=${sample.event_dates}`);
  const field = summaryField(page, text);
  await expect(field).toHaveValue(/\w/);
  await field.fill("READY1, READY2");
  await field.press("Enter");
  const drawer = page.locator("[data-conditions-drawer]");
  await expect(drawer).toBeVisible();
  const prompt = drawer.locator('[data-condition-field="prompt"]');
  await expect(prompt).toHaveValue("READY1, READY2");
  await expect(prompt).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);
  await expect(field).toBeFocused();
  // n opens the drawer at its picker.
  await page.locator("[data-summary-item=n]").click();
  await expect(drawer.locator('[data-condition-field="n"] [data-n-picker]')).toBeFocused();
});

for (const [name, url] of [
  ["monthly", () => `/analysis/monthly?id=${sample.monthly}`],
  ["interval", () => `/analysis/interval?id=${sample.interval}`],
  ["earnings", () => `/analysis/earnings?a=${sample.earnings}`],
  ["events", () => `/analysis/events?a=${sample.event_dates}`],
] as const) {
  test(`${name}: the summary keeps its values whole at 1000 to 1440`, async ({ page, text }) => {
    for (const [width, height] of [[1000, 900], [1366, 768], [1440, 900]]) {
      await page.setViewportSize({ width, height });
      await page.goto(url());
      const summary = page.locator("[data-condition-summary]");
      await expect(page.locator("[data-edit-conditions]")).toBeEnabled();
      const box = (await summary.boundingBox())!;
      // A line that is full goes on in the next; nothing in it is cut, wrapped or overlapped.
      expect(await layoutProblems(page, "[data-condition-summary]")).toEqual([]);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
        .toBe(true);
      const field = (await summaryField(page, text).boundingBox())!;
      expect(field.width).toBeGreaterThanOrEqual(80);
      for (const item of await summary.locator("[data-summary-item] .truncate").all())
        expect(await item.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
      expect(field.x + field.width).toBeLessThanOrEqual(box.x + box.width);
      const edit = (await page.locator("[data-edit-conditions]").boundingBox())!;
      expect(edit.x + edit.width).toBeLessThanOrEqual(width);
    }
  });
}
