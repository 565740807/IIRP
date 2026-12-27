import type { Page } from "@playwright/test";
import { test, expect, sample } from "./fixtures";

const url = () => `/analysis/earnings?a=${sample.earnings}`;

/** The stored analysis compares with nothing: give each window a market's box to draw. */
async function withMarket(page: Page) {
  await page.route(`**/api/v1/events/analyses/${sample.earnings}*`, async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    data.benchmark = "^GSPC";
    for (const stats of Object.values<Record<string, unknown>>(data.tickers[0].result.summary))
      stats.benchmark_box = { ...stats };
    await route.fulfill({ response, json: data });
  });
}

test("the windows show as box plots or as figures, all of them in the large view", async ({ page, text }) => {
  await withMarket(page);
  await page.goto(url());
  const card = page.locator("#e-box");
  await expect(card.locator("[data-box-chart]")).toHaveAttribute("data-box-chart", "4");
  // The market's boxes stand beside the ticker's only when asked for.
  await card.getByRole("checkbox").check();
  await expect(card.locator("[data-box-chart]")).toHaveAttribute("data-box-chart", "8");
  await card.locator('[data-value="table"]').click();
  await expect(card.locator("[data-row-id]")).toHaveCount(4);
  await expect(card.locator('[data-row-id="reaction"]')).toContainText(text("ui.events.window.reaction"));
  await card.locator("[data-card-zoom]").click();
  const large = page.locator("[data-large-view]");
  await expect(large.locator("[data-box-chart]")).toBeVisible();
  await expect(large.getByRole("columnheader", { name: text("ui.analysis.col.quartiles") })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(large).toHaveCount(0);
  await expect(card.locator("[data-card-zoom]")).toBeFocused();
});

test("fiscal quarters are a way of grouping, ranked by the server in the large view", async ({ page, text }) => {
  await page.goto(url());
  const card = page.locator("#e-groups");
  await card.locator('[data-value="quarter"]').click();
  const bars = card.locator("[data-bar-row]");
  const count = await bars.count();
  expect(count).toBeGreaterThan(0);
  await bars.first().click();
  const large = page.locator("[data-large-view]");
  await expect(large.locator("[data-box-chart]")).toHaveAttribute("data-box-chart", String(count));
  const list = large.locator("[data-list]").first();
  await expect(list.getByRole("columnheader", { name: text("ui.analysis.col.rank") })).toBeVisible();
  await expect(list.locator("[data-row-id]")).toHaveCount(count);
  await expect(list.locator('[data-row-id] [data-column="rank"]').first()).toHaveText("1");
  // Another window changes the figures under the same groups.
  await large.getByLabel(text("ui.events.col.window"), { exact: true }).selectOption("gap");
  await expect(list).toHaveAttribute("aria-label", new RegExp(text("ui.events.window.gap")));
});

test("filters that leave no event say so and can be cleared", async ({ page, text }) => {
  await page.goto(`${url()}&q=4`);
  const answer = page.locator("[data-result-headline]");
  await expect(answer).toHaveText(text("ui.events.conclusion.filtered").replace("{{ticker}}", "DEMO"));
  await expect(page.locator("#e-path")).toHaveCount(0);
  await page.locator("[data-event-filters] [data-filter-reset]").click();
  await expect(page.locator("#e-path")).toBeVisible();
  await expect(answer).toContainText("DEMO");
  expect(new URL(page.url()).searchParams.has("q")).toBe(false);
});
