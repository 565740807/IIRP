import type { Page } from "@playwright/test";
import { test, expect, sample, editConditions } from "./fixtures";

const search = (page: Page, text: (key: string) => string) =>
  page.getByRole("combobox", { name: text("ui.search.placeholder") });

test("Enter in the header search opens what is typed, also before its results are in",
  async ({ page, text }) => {
  await page.goto("/");
  const field = search(page, text);
  await field.fill("DEMO");
  await expect(page.locator("#search-option-0")).toBeVisible();
  // Typed over and entered at once: the results on screen are still the last term's.
  await field.fill("TEST");
  await field.press("Enter");
  await expect(page).toHaveURL(/\/companies\/0000000125/);
  await expect(field).toHaveValue("");
});

test("an Enter waiting for results is dropped when the reader goes on typing or leaves",
  async ({ page, text }) => {
  let release = () => {};
  const released = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/api/v1/search?*", async (route) => {
    await released;
    await route.continue().catch(() => undefined);
  });
  await page.goto("/");
  const field = search(page, text);
  await field.fill("DEMO");
  await field.press("Enter");
  await field.press("Escape");
  release();
  await page.waitForTimeout(500);
  expect(new URL(page.url()).pathname).toBe("/");
});

test("a date typed digit by digit keeps the custom range", async ({ page, text }) => {
  await page.goto("/companies/0000000123?tab=insider&range=2025-01-02..2026-01-02");
  const end = page.getByLabel(text("ui.range.end"));
  await expect(end).toHaveValue("2026-01-02");
  const asked: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname === "/api/v1/companies/0000000123") asked.push(url.searchParams.get("end_date")!);
  });
  // The month, the day, then the year, whose first digits make the years 2, 20 and 202.
  await end.click({ position: { x: 12, y: 10 } });
  await page.keyboard.type("03152026", { delay: 30 });
  await expect(end).toHaveValue("2026-03-15");
  await expect(page).toHaveURL(/2025-01-02\.\.2026-03-15/);
  for (const day of asked) expect(day >= "2025-01-02").toBe(true);
  // An end before the start applies nothing, and the box goes back when it is left.
  await end.fill("2024-06-01");
  await end.blur();
  await expect(end).toHaveValue("2026-03-15");
});

test("the number of years can be cleared and typed", async ({ page, text }) => {
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const drawer = await editConditions(page);
  const years = drawer.getByLabel(text("ui.analysis.form.years_custom"));
  await years.fill("");
  await expect(years).toHaveValue("");
  await years.pressSequentially("8");
  await expect(years).toHaveValue("8");
  await years.fill("");
  await years.blur();
  await expect(years).toHaveValue("8");
});

test("an event analysis opens with a filter the server would refuse, and its years can be typed",
  async ({ page, text }) => {
  await page.goto(`/analysis/earnings?a=${sample.earnings}&years=50&q=9&session=noon&direction=x`);
  const years = page.getByLabel(text("ui.events.filter.years"));
  await expect(years).toHaveValue("");
  await years.pressSequentially("3");
  await expect(page).toHaveURL(/years=3/);
  await years.pressSequentially("1");
  await expect(years).toHaveValue("31");
  await years.blur();
  await expect(years).toHaveValue("3");
  await years.fill("");
  await expect(page).not.toHaveURL(/years=/);
});

test("the price filter takes a price below one dollar", async ({ page, text }) => {
  await page.goto("/insiders");
  await page.locator("[data-more-filters]").first().click();
  const price = page.locator("[data-size-filter=price]");
  await price.getByRole("switch").click();
  const box = price.getByRole("textbox", { name: text("ui.size.price") });
  await box.fill("");
  await expect(box).toHaveValue("");
  await box.pressSequentially("0.5");
  await expect(box).toHaveValue("0.5");
  await expect(page).toHaveURL(/price=0\.5/);
});

test("a month in the link that is no whole number opens that month", async ({ page }) => {
  await page.goto(`/analysis/monthly?id=${sample.monthly}&m=1.5`);
  await expect(page.locator("[data-summary-item=tickers]")).not.toHaveValue("");
  await expect(page.locator("main h2").first()).toBeVisible();
});
