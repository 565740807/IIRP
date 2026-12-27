import type { Page } from "@playwright/test";
import { test, expect, translated } from "./fixtures";
import { problemsByWindow } from "./layout";

const TABS = ["cluster_buys", "large_sales", "holding_increases", "companies"];
const row = (page: Page) => page.locator("main [data-row-id]");

for (const touch of [false, true]) {
  test.describe(touch ? "for fingers" : "with a mouse", () => {
    test.use({ hasTouch: touch, isMobile: touch });
    for (const tab of TABS) {
      test(`the overview's ${tab} fit every window, ${touch ? "for fingers" : "with a mouse"}`, async ({ page }) => {
        await page.goto(`/insiders?days=90&min_amount=1&tab=${tab}`);
        await expect(page.locator("main [data-insider-stats]")).toBeVisible();
        await expect(page.locator("main [data-overview-rule]")).toBeVisible();
        await translated(page);
        expect(await problemsByWindow(page, "main")).toEqual({});
      });
    }
  });
}

test("a company's row opens its totals and the trades behind them", async ({ page, text }) => {
  const read = page.waitForResponse(response => response.url().includes("/api/v1/insider/overview?"));
  await page.goto("/insiders?days=90&tab=companies");
  const data = await (await read).json();
  await expect(row(page)).toHaveCount(data.companies.total);
  await row(page).nth(1).locator("[data-column=net_amount]").click();
  const company = data.companies.items[1].issuer_id;
  const preview = page.locator(`[data-company-preview="${company}"]`);
  await expect(preview).toBeVisible();
  const trades = preview.getByRole("table", { name: text("ui.overview.preview.trades") }).locator("tbody tr");
  await expect(trades.first()).toBeVisible();
  await expect(trades.first().locator('a[href^="/transactions/"]')).toHaveCount(1);
  // Another list starts with its own first row.
  await page.locator("main [data-slot=segmented] [role=radio]").nth(3).click();
  await expect(page).toHaveURL(/tab=large_sales/);
  await expect(preview).toHaveCount(0);
});

test("what is looked for opens over the page, by the keyboard too, and Escape closes it", async ({ page, text }) => {
  await page.goto("/insiders/latest");
  const box = page.getByRole("textbox", { name: text("ui.lookup.placeholder") });
  const results = page.locator("[data-lookup-results]");
  await expect(results).toHaveCount(0);
  await box.fill("demo");
  await expect(results.locator('a[href="/companies/0000000123"]')).toBeVisible();
  await expect(page).toHaveURL(/q=demo/);
  await page.keyboard.press("ArrowDown");
  await expect(results.locator("[data-lookup-row]").first()).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(results).toHaveCount(0);
  await box.fill("");
  await expect(page).not.toHaveURL(/q=/);
});

test("many delayed dates are one sentence that counts companies, all dates on hover", async ({ page, text }) => {
  let dates = 15;
  await page.route("**/api/v1/insider/overview?**", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    const [first] = body.companies.items;
    // Each company comes with two prices: it counts once.
    const late = (index: number) => ({ ...first.buy_price, quote_status: "delayed",
      quote_date: `2026-09-${String(1 + (index % dates)).padStart(2, "0")}` });
    body.cluster_buys.items = [];
    body.cluster_sales.items = [];
    body.companies.items = Array.from({ length: 16 }, (_, index) =>
      ({ ...first, issuer_id: `late-${index}`, buy_price: late(index), sell_price: late(index) }));
    await route.fulfill({ response, json: body });
  });
  await page.goto("/insiders");
  const line = page.locator("[data-quotes-delayed]");
  const [before, after] = text("ui.overview.quote_status.delayed_many").split("{{n}}").map((part) => part.split("{{day}}")[0]);
  await expect(line).toContainText(`${before}16${after}`);
  await expect(line).not.toContainText("·");
  await line.hover();
  expect((await page.getByRole("tooltip").first().textContent())!.split(" · ").length).toBeGreaterThanOrEqual(15);
  // Two dates are written out as they are.
  dates = 2;
  await page.reload();
  await expect(line).toContainText("·");
});
