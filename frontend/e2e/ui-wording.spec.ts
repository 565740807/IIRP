import type { Page } from "@playwright/test";
import { test, expect } from "./fixtures";

const UNKNOWN = "/companies/0009999999";
async function localSearch(page: Page) {
  await page.route("**/api/v1/search?**", async route => {
    const term = new URL(route.request().url()).searchParams.get("q")?.toUpperCase();
    await route.fulfill({ json: { items: [{ id: "0000000123", kind: "company",
      name: "SYNTHETIC NVIDIA", ticker: term === "EMPTY" ? "EMPTY" : "NVDA",
      security_id: term === "EMPTY" ? null : "synthetic-security",
      issuer_id: "0000000123", href: "/companies/0000000123", alias: null, detail: null }],
      data: { message: JSON.stringify({ code: "search.scope", params: {} }) } } });
  });
}
for (const width of [1366, 1920]) {
  test(`wording fits at ${width}`, async ({ page, text }) => {
    await page.setViewportSize({ width, height: 900 });
    const overflow: boolean[] = [];
    await page.goto(UNKNOWN);
    await page.waitForLoadState("networkidle");
    const unknown = await page.locator("main").innerText();
    overflow.push(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth));
    await page.screenshot({ path: test.info().outputPath(`missing-${width}.png`) });
    await localSearch(page);
    await page.goto("/");
    await page.getByRole("combobox", { name: text("ui.search.placeholder") }).fill("nvid");
    await expect(page.getByRole("option").filter({ hasText: "SYNTHETIC NVIDIA" })).toBeVisible();
    overflow.push(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth));
    await page.screenshot({ path: test.info().outputPath(`search-${width}.png`) });
    expect(overflow).toEqual([false, false]);
    expect(unknown).toContain(text("ui.entity.fetch.missing_local")
      ?.replace("{{cik}}", "0009999999") ?? "missing-local-copy");
  });
}

test("search only offers analysis for complete local securities", async ({ page, text }) => {
  await localSearch(page);
  await page.goto("/");
  const search = page.getByRole("combobox", { name: text("ui.search.placeholder") });
  for (const term of ["nvid", "empty", "nvda"]) {
    const response = page.waitForResponse(reply => new URL(reply.url()).pathname === "/api/v1/search"
      && new URL(reply.url()).searchParams.get("q")?.toUpperCase() === term.toUpperCase());
    await search.fill(term);
    await response;
    await expect(page.getByRole("option").filter({ hasText: "SYNTHETIC NVIDIA" }))
      .toContainText(term === "empty" ? "EMPTY" : "NVDA");
    const action = page.getByRole("option", {
      name: text("ui.search.analysis").replace("{{ticker}}", term.toUpperCase()), exact: true });
    if (term === "nvda") {
      await expect(action).toBeVisible();
      await action.click();
      await expect(page).toHaveURL(/\/analysis\/monthly\?tickers=NVDA$/);
    } else await expect(action).toHaveCount(0);
  }
});

test("a missing company does not start an SEC fetch", async ({ page, text }) => {
  const posts: string[] = [];
  page.on("request", request => {
    if (request.method() === "POST" && request.url().endsWith("/api/v1/insider/fetch"))
      posts.push(request.url());
  });
  await page.goto(UNKNOWN);
  await expect(page.getByText(text("ui.entity.fetch.missing_local")
    .replace("{{cik}}", "0009999999"), { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: text("ui.entity.fetch.missing_button"), exact: true }))
    .toBeVisible();
  expect(posts).toEqual([]);
});
