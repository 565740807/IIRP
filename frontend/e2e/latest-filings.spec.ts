import type { Page } from "@playwright/test";
import { test, expect, sample, translated } from "./fixtures";
import { problemsByWindow } from "./layout";

const PAGE = "/insiders/latest";
const row = (page: Page) => page.locator("main [data-row-id]");
const chosen = (page: Page) => page.locator("main [data-row-id][aria-selected=true]");

/** Twelve companies' filings, copies of the first; ``change`` alters the feed before it is given. */
async function feed(page: Page, change: (feed: { groups: ReturnType<typeof JSON.parse>[] }, url: URL) => void = () => {}) {
  await page.route("**/api/v1/feed?**", async route => {
    const response = await route.fetch();
    const body = await response.json();
    const [first] = body.groups;
    body.groups = Array.from({ length: 12 }, (_, index) => ({ ...first, id: `group-${index}`, company: `Synthetic Number ${index}` }));
    body.next_cursor = null;
    change(body, new URL(route.request().url()));
    await route.fulfill({ response, json: body });
  });
}

for (const touch of [false, true]) {
  test.describe(touch ? "for fingers" : "with a mouse", () => {
    test.use({ hasTouch: touch, isMobile: touch });
    test(`the latest filings fit every window, ${touch ? "for fingers" : "with a mouse"}`, async ({ page }) => {
      await page.goto(PAGE);
      await expect(row(page).first()).toBeVisible();
      await expect(page.locator("main [data-current-price]").first()).toBeAttached();
      await translated(page);
      expect(await problemsByWindow(page, "main")).toEqual({});
    });
  });
}

test("the arrow keys choose a filing, whose trade stays while newer ones come in", async ({ page }) => {
  await feed(page);
  let waiting = 0;
  await page.route("**/api/v1/feed/updates?**", async route => {
    const url = new URL(route.request().url());
    const latest = url.searchParams.get("session_id")!;
    const now = new Date(sample.clock).toISOString();
    const [first] = (await (await page.request.get("/api/v1/feed?type=focus&order=accepted&index=all")).json()).groups;
    const groups = url.searchParams.has("include_groups")
      ? [{ ...first, id: "newer", company: "Synthetic Newer", accepted_at: now }] : [];
    await route.fulfill({ json: { new_count: groups.length ? 0 : waiting, target_session_id: groups.length ? "next" : latest,
      groups, removed_ids: [], next_cursor: null } });
    if (groups.length) waiting = 0;
  });
  await page.goto(PAGE);
  await expect(row(page)).toHaveCount(await row(page).count());
  await row(page).first().locator("[data-column=action]").click();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowDown");
  await expect(chosen(page)).toContainText("Synthetic Number");
  const id = await chosen(page).getAttribute("data-row-id");
  await expect(page.locator(`[data-preview="${id}"] [data-trade-detail]`)).toBeVisible();
  const address = page.url();
  waiting = 1;
  await expect(row(page).filter({ hasText: "Synthetic Newer" }).first()).toBeVisible({ timeout: 20_000 });
  await expect(chosen(page)).toHaveAttribute("data-row-id", id!);
  await expect(page.locator(`[data-preview="${id}"] [data-trade-detail]`)).toBeVisible();
  expect(page.url()).toBe(address);
});

test("another type of trade shows its own filings and no trade of the last ones", async ({ page, text }) => {
  await feed(page, (body, url) => {
    if (url.searchParams.get("type") === "buy") body.groups = [];
  });
  await page.goto(PAGE);
  await expect(page.locator("[data-trade-detail]")).toBeVisible();
  await page.getByRole("radio", { name: text("ui.feed.filter.buy"), exact: true }).click();
  await expect(page).toHaveURL(/filter=buy/);
  await expect(page.getByText(text("ui.feed.empty"))).toBeVisible();
  await expect(page.locator("[data-trade-detail]")).toHaveCount(0);
  await page.locator("[data-filter-reset]").click();
  await expect(page).not.toHaveURL(/filter=/);
  await expect(page.locator("[data-trade-detail]")).toBeVisible();
});

test("where there is no room beside the list a filing opens over it, and closing leads back to its row", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 1100 });
  await feed(page);
  await page.goto(PAGE);
  await expect(row(page).first()).toBeVisible();
  await expect(page.locator("[data-trade-detail]")).toHaveCount(0);
  await row(page).nth(1).locator("[data-column=action]").click();
  const sheet = page.locator("[data-preview-sheet]");
  await expect(sheet.locator("[data-trade-detail]")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(sheet).toHaveCount(0);
  await page.keyboard.press("ArrowDown");
  await expect(chosen(page)).toHaveAttribute("data-row-id", (await row(page).nth(2).getAttribute("data-row-id"))!);
});

test("several trades of one line are shown one at a time", async ({ page }) => {
  await feed(page, body => {
    const [first] = body.groups;
    const [trader] = first.trader_groups;
    const [trade] = first.transactions;
    body.groups = [{ ...first, trader_groups: [{ ...trader, rows: 2 }], transactions: [trade, { ...trade, id: "second", shares: "77" }] }];
  });
  await page.goto(PAGE);
  const lines = page.locator("[data-line-trades] button");
  await expect(lines).toHaveCount(2);
  const asked = page.waitForRequest(request => request.url().includes("/api/v1/transactions/second"));
  await page.route("**/api/v1/transactions/second?**", async route =>
    route.fulfill({ response: await page.request.get(`/api/v1/transactions/${sample.transaction}?n=5`) }));
  await lines.nth(1).click();
  await asked;
  await expect(page.locator("[data-trade-detail=second]")).toBeVisible();
});

test("a line worth more than its company shows the amount as filed", async ({ page, text }) => {
  await feed(page);
  await page.route("**/api/v1/insider/feed-prices?**", async route => {
    const response = await route.fetch();
    const json = await response.json();
    for (const key of Object.keys(json.items)) Object.assign(json.items[key], { price: "2900.00", price_check: "outsized",
      mismatch_ratio: "8", amount: null, reported_amount: "58000000.00" });
    await route.fulfill({ response, json });
  });
  await page.goto(PAGE);
  const amount = page.locator("main [data-amount-as-filed]").first();
  await expect(amount).toHaveText("$58.0M");
  await amount.hover();
  await expect(page.getByRole("tooltip")).toContainText(text("ui.overview.price_check.outsized_rule").replace("{{ratio}}", "8"));
});
