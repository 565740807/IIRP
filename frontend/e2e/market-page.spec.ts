import { test, expect, homeRows, translated } from "./fixtures";
import { problemsByWindow } from "./layout";
import { chartSpan } from "./stock-page";

test("a fund's chart goes back five years, an index's half a year", async ({ page }) => {
  await page.goto("/market/QQQ");
  await expect(page.locator("#chart canvas").first()).toBeVisible();
  const read = page.waitForRequest((request) => new URL(request.url()).pathname === "/api/v1/insider/bars");
  await chartSpan(page, "1y").click();
  expect(new URL((await read).url()).searchParams.get("ticker")).toBe("QQQ");
  await page.goto("/market/%5EGSPC");
  await expect(page.locator("#chart canvas").first()).toBeVisible();
  await expect(page.locator('[data-chart-controls] [data-value="6m"]')).toBeVisible();
  await expect(page.locator('[data-chart-controls] [data-value="1y"]')).toHaveCount(0);
  // The heat of the prices kept here; a month of the half year is marked on the chart.
  const cell = page.locator("[data-heat-cell='2026-9'] button");
  await cell.click();
  await expect(cell).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("[data-heat-cell='2026-2'] button")).toHaveCount(0);
});

test("an instrument without kept prices asks for them once and has no heat", async ({ page }) => {
  const asked: string[] = [];
  // Another test may have asked for its bars already: here they are missing until the page asks.
  await page.route(/\/api\/v1\/market\/%5EVIX(\/history.*)?$/, async (route) => {
    const post = route.request().method() === "POST";
    if (post) asked.push(route.request().url());
    const saved = await (await route.fetch({ url: route.request().url().replace(/\/history.*$/, ""), method: "GET" })).json();
    const detail = saved.data ?? saved;
    detail.history = { status: asked.length ? "fetching" : "missing", reason: null };
    detail.chart = { ...detail.chart, source: "quote" };
    await route.fulfill({ json: saved });
  });
  const studied: string[] = [];
  page.on("request", (request) => { if (request.url().includes("/seasonality")) studied.push(request.url()); });
  await page.goto("/market/%5EVIX");
  await expect(page.locator("[data-market-value]")).toHaveText(/\d/);
  await expect.poll(() => asked.length).toBe(1);
  await page.clock.fastForward(16_000);
  await page.waitForLoadState("networkidle");
  expect(asked).toHaveLength(1);
  expect(studied).toEqual([]);
  await expect(page.locator("#heat")).toHaveCount(0);
});

test("a fund whose chart reads a day's prices says when they were read and keeps its months", async ({ page, text }) => {
  await page.route(/\/api\/v1\/market\/QQQ$/, async (route) => {
    const saved = await (await route.fetch()).json();
    const detail = saved.data ?? saved;
    detail.history = { status: "fresh", reason: null };
    detail.chart = { ...detail.chart, source: "cache",
      fetched_at: "2026-10-23T14:00:00Z", expires_at: "2026-10-24T14:00:00Z" };
    await route.fulfill({ json: saved });
  });
  await page.goto("/market/QQQ");
  await expect(page.locator("#chart canvas").first()).toBeVisible();
  const source = page.locator("[data-chart-foot] [data-source-line]");
  await expect(source).toContainText(text("ui.analysis.fetched").split("{{")[0].trim());
  await expect(source).not.toContainText("ui.");
  // The months read the series kept here, whichever bars the chart draws.
  await expect(page.locator("#heat [data-heat]")).toBeVisible();
});

test("the chosen page is what the way back leads to", async ({ page, text }) => {
  await page.goto("/");
  await homeRows(page);
  await page.locator("main a[href^='/market/']").first().click();
  const back = page.locator("[data-page-back]");
  await expect(back).toHaveText(text("ui.page.home"));
  await back.click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/");
});

test("the code of a company's stock opens the company's page, and the way back passes over it", async ({ page }) => {
  await page.goto("/insiders/latest");
  await expect(page.locator("main [data-row-id]").first()).toBeVisible();
  await page.goto("/market/TEST?tab=insider");
  await expect(page).toHaveURL(/\/companies\/0000000125\?tab=insider$/);
  await expect(page.locator("[data-topic=insider]")).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/insiders\/latest$/);
});

for (const touch of [false, true]) {
  test.describe(touch ? "for fingers" : "for a mouse", () => {
    test.use({ hasTouch: touch, isMobile: touch });
    for (const [name, href] of [["an index", "/market/%5EGSPC"], ["a fund", "/market/QQQ"]]) {
      test(`${name}'s page fits every window ${touch ? "for fingers" : "for a mouse"}`, async ({ page }) => {
        test.setTimeout(90_000);
        await page.goto(href);
        await expect(page.locator("#chart canvas").first()).toBeVisible();
        await expect(page.locator("[data-heat]")).toBeVisible();
        await page.waitForLoadState("networkidle");
        await translated(page);
        // The features' own tables are checked in their suites.
        for (const part of ["[data-slot=hero]", "[data-slot=topic]", "#heat"])
          expect(await problemsByWindow(page, part), part).toEqual({});
      });
    }
  });
}
