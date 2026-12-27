import type { Page } from "@playwright/test";
import { test, expect, translated } from "./fixtures";
import { problemsByWindow } from "./layout";
import { topicLink, tradeRows } from "./stock-page";

const DEMO = "/companies/0000000123";
const HISTORY = /\/api\/v1\/companies\/0000000123\?/;
const total = (rows: number, known_amount: string | null) =>
  ({ rows, known_amount, missing_price_rows: 0, price_mismatch_rows: 0 });

/** DEMO with a purchase by one insider and two sales by another, summed as the server does. */
async function twoInsiders(page: Page) {
  await page.route(HISTORY, async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    const base = json.data.items[0];
    const who = (id: string, name: string) => ({ ...base.owners[0], id, name });
    const trade = (id: string, day: string, side: "P" | "S", owner: object) => ({ ...base, id, accession: id, table: "I",
      code: side, direction: side === "P" ? "A" : "D", transaction_date: day, amount: "1000000.00", owners: [owner] });
    const [buyer, seller] = [who("0000000901", "SYNTHETIC BUYER"), who("0000000902", "SYNTHETIC SELLER")];
    const items = [trade("sale-b", "2026-09-23", "S", seller), trade("buy-a", "2026-08-12", "P", buyer),
      trade("sale-a", "2026-07-15", "S", seller)];
    const person = (one: { id: string; name: string }, buy: object, sell: object, net: string) =>
      ({ id: one.id, name: one.name, roles: base.owners[0].roles, buy, sell, net, currency: null, last_date: "2026-09-23" });
    await route.fulfill({ response, json: { ...json, data: { ...json.data, items, total: 3, filings: 3, next_cursor: null,
      net: "-1000000.00", net_currency: null, people: [
        person(seller, total(0, null), total(2, "2000000.00"), "-2000000.00"),
        person(buyer, total(1, "1000000.00"), total(0, null), "1000000.00")] } } });
  });
}

const marks = (page: Page) => page.locator("#chart");

test("choosing someone keeps their trades on the chart and in the list until another stock opens", async ({ page, text }) => {
  await twoInsiders(page);
  await page.goto(`${DEMO}?tab=insider`);
  await expect(marks(page)).toHaveAttribute("data-markers", "3");
  await expect(page.locator("[data-insider-net]")).toHaveText("−$1M");
  const people = page.locator("#insider-people").getByRole("button");
  await expect(people.filter({ hasText: "Synthetic Seller" })).toContainText("−$2M");
  await people.filter({ hasText: "Synthetic Seller" }).click();
  await expect(marks(page)).toHaveAttribute("data-markers", "2");
  await expect(tradeRows(page)).toHaveCount(2);
  await expect(page.locator("#insider > header")).toContainText("Synthetic Seller");
  await page.getByRole("button", { name: text("ui.entity.insider.everyone") }).click();
  await expect(tradeRows(page)).toHaveCount(3);
  // The choice is of this stock: another one opens with everyone's trades.
  await people.filter({ hasText: "Synthetic Buyer" }).click();
  await expect(tradeRows(page)).toHaveCount(1);
  await page.locator('[data-watchlist-rail] a[href="/companies/0000000124"]').first().click();
  await expect(page).toHaveURL(/0000000124/);
  await expect(page.getByRole("button", { name: text("ui.entity.insider.everyone") })).toHaveCount(0);
});

test("a trade is chosen in the list and on the chart alike", async ({ page }) => {
  await twoInsiders(page);
  await page.goto(`${DEMO}?tab=insider`);
  const draws = async () => Number(await page.locator("#chart [role=img]").getAttribute("data-draws"));
  const row = page.locator("#insider [data-row-id=buy-a]");
  await expect(row).toBeVisible();
  await expect(marks(page)).toHaveAttribute("data-markers", "3");
  const before = await draws();
  await row.getByRole("gridcell").last().click();
  await expect(row).toHaveAttribute("aria-selected", "true");
  // Its mark gets its outline.
  await expect.poll(draws).toBeGreaterThan(before);
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/transactions\/buy-a/);
});

test("a month of this year is marked on the chart and taken back", async ({ page }) => {
  await page.goto(DEMO);
  await expect(page.locator("#chart canvas").first()).toBeVisible();
  const cell = page.locator("[data-heat-cell='2026-2'] button");
  await cell.click();
  await expect(cell).toHaveAttribute("aria-pressed", "true");
  // February is outside the six months shown: the year opens.
  await expect(page.locator('[data-chart-controls] [data-value="1y"]')).toHaveAttribute("data-state", "on");
  await cell.click();
  await expect(cell).toHaveAttribute("aria-pressed", "false");
  // Past years' months are not on the chart to mark.
  await expect(page.locator("[data-heat-cell='2025-2'] button")).toHaveCount(0);
});

test("another range offers its stretch of the chart, which leaves with the topic", async ({ page, text }) => {
  await page.goto(`${DEMO}?tab=insider`);
  const own = page.locator("[data-trades-span]");
  await expect(tradeRows(page).first()).toBeVisible();
  await expect(own).toHaveCount(0);
  await page.getByRole("radio", { name: text("ui.range.ten_trades") }).click();
  await expect(own).toHaveAttribute("aria-pressed", "true");
  // Another span of the chart leaves the list as it is.
  await page.locator('[data-chart-controls] [data-value="3m"]').click();
  await expect(own).toHaveAttribute("aria-pressed", "false");
  await expect(page).toHaveURL(/range=10t/);
  await topicLink(page, "overview").click();
  await expect(page.locator("[data-topic=overview]")).toBeVisible();
  await expect(own).toHaveCount(0);
});

test("a wide window has two topics, each once", async ({ page }) => {
  await page.setViewportSize({ width: 2560, height: 1300 });
  await page.goto(DEMO);
  await expect(page.locator("[data-slot=topic] [data-topic=overview]")).toBeVisible();
  await expect(page.locator("[data-slot=second] [data-topic=insider]")).toBeVisible();
  // The list under the chart is of the insiders beside it.
  await expect(page.locator("#insider [data-row-id] a[href^='/people/']").first()).toBeVisible();
  await topicLink(page, "insider").click();
  await expect(page.locator("[data-slot=topic] [data-topic=insider]")).toBeVisible();
  await expect(page.locator("[data-slot=second] [data-topic=overview]")).toBeVisible();
  await expect(page.locator("[data-topic]")).toHaveCount(2);
});

for (const touch of [false, true]) {
  test.describe(touch ? "for fingers" : "for a mouse", () => {
    test.use({ hasTouch: touch, isMobile: touch });
    test(`the insiders fit every window ${touch ? "for fingers" : "for a mouse"}`, async ({ page }) => {
      test.setTimeout(90_000);
      await twoInsiders(page);
      await page.goto(`${DEMO}?tab=insider`);
      await expect(tradeRows(page).first()).toBeVisible();
      await expect(page.locator("#chart canvas").first()).toBeVisible();
      await page.waitForLoadState("networkidle");
      await translated(page);
      expect(await problemsByWindow(page)).toEqual({});
    });
  });
}
