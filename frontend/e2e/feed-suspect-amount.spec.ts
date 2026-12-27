import type { Page } from "@playwright/test";
import { test, expect, homeRows } from "./fixtures";

const line = (price: string, check: "mismatch" | "outsized", ratio: string, filed: string) => ({
  price, estimated: false, range_low: null, range_high: null, current_price: "10.00",
  change_percent: null, relation: null, quote_date: null, quote_status: "missing",
  amount: null, amount_estimated: false, reported_amount: filed, price_check: check,
  mismatch_ratio: ratio, foreign_listing: false,
});

/**
 * The first card gets two lines: one with a price unlike the market's (mismatch) and one worth
 * more than the company (outsized). Neither is counted; the backend gives each its filed amount.
 */
async function suspectLines(page: Page) {
  let card = "";
  let keys: string[] = [];
  await page.route("**/api/v1/feed?**", async route => {
    const response = await route.fetch();
    const feed = await response.json();
    const [first] = feed.groups;
    const [trader] = first.trader_groups;
    first.trader_groups = [trader, { ...trader, id: `${trader.id}-outsized` }];
    card = first.id;
    keys = first.trader_groups.map((item: { id: string }) => `${first.revision_id}:${item.id}`);
    await route.fulfill({ response, json: feed });
  });
  await page.route("**/api/v1/insider/feed-prices?**", async route => {
    const response = await route.fetch();
    const json = await response.json();
    json.items[keys[0]] = line("250.00", "mismatch", "25", "2500000.00");
    json.items[keys[1]] = line("2900.00", "outsized", "8", "58000000.00");
    await route.fulfill({ response, json });
  });
  await page.goto("/");
  await homeRows(page);
  return page.locator(`main [data-group-id="${card}"]`);
}

test("a line worth more than the company shows its filed amount greyed, as a mismatch does",
  async ({ page }) => {
    const card = await suspectLines(page);
    const amounts = card.locator("[data-amount-as-filed]");
    await expect(amounts).toHaveCount(2);
    await expect(amounts.nth(0)).toContainText("$2.50M");
    await expect(amounts.nth(1)).toContainText("$58.0M");
    const colors = await amounts.evaluateAll(nodes => nodes.map(node => getComputedStyle(node).color));
    const muted = await page.evaluate(() => {
      const probe = document.createElement("span");
      probe.className = "text-muted-foreground";
      document.body.append(probe);
      const color = getComputedStyle(probe).color;
      probe.remove();
      return color;
    });
    expect(colors).toEqual([muted, muted]);
    // The price keeps its warning mark, with the ratio in its label.
    await expect(card.locator('svg[aria-label="≈25× market"]')).toHaveCount(1);
    await expect(card.locator('svg[aria-label="≈8× market cap"]')).toHaveCount(1);
  });

test("the filed amount of a line worth more than the company explains why it is not counted",
  async ({ page, text }) => {
    const card = await suspectLines(page);
    const amount = card.locator("[data-amount-as-filed]").nth(1);
    await expect(amount).toBeVisible();
    // The amount fits its column without being cut.
    expect(await amount.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true);
    await amount.hover();
    const tip = page.getByRole("tooltip");
    await expect(tip).toContainText(text("ui.feed.suspect_amount").split("{{")[0].trim());
    await expect(tip).toContainText(text("ui.overview.price_check.outsized_rule").replace("{{ratio}}", "8"));
  });
