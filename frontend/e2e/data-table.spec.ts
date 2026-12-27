import { test, expect, translated } from "./fixtures";
import { tradeRows } from "./stock-page";
import type { Page } from "@playwright/test";

// A synthetic joint filing, like a private-equity group's: each row's first filer and five more.
const partners = ["PARTNERS V, L.P.", "TECHNOLOGY ASSOCIATES V, L.P.", "GROUP, L.L.C.",
  "PARTNERS VI, L.P.", "TECHNOLOGY INVESTORS V, L.P."].map((name, index) => ({
  id: `00000099${index}0`, name: `SYNTHETIC LAKE ${name}`,
  roles: [JSON.stringify({ code: "insider.role.ten_percent_owner", params: {} })],
  entity_type: "entity" }));

test("a joint filing row names one filer with a count and lists all on click",
  async ({ page, text }) => {
  await page.route(/\/api\/v1\/companies\/0000000123\?/, async route => {
    const response = await route.fetch();
    const body = await response.json();
    body.data.items = body.data.items.map((item: { owners: unknown[] }) =>
      ({ ...item, owners: [item.owners[0], ...partners] }));
    await route.fulfill({ response, json: body });
  });
  await page.goto("/companies/0000000123?tab=insider&rows=all");
  const row = tradeRows(page).first();
  await expect(row).toBeVisible();
  // One name: the row stays compact.
  const { height } = (await row.boundingBox())!;
  expect(height).toBeLessThanOrEqual(40);
  await expect(row.locator('a[href^="/people/"]')).toHaveCount(1);
  await expect(row.locator('a[href^="/people/00000099"]')).toHaveCount(0);
  const more = row.getByRole("button", { name: /5/ });
  await expect(more).toHaveText("+5");

  await more.hover();
  await expect(page.getByRole("tooltip")).toContainText("Synthetic Lake Group");
  await more.click();
  const list = page.getByRole("dialog");
  const heading = text("ui.trades.joint_filers_other") ?? text("ui.trades.joint_filers");
  await expect(list).toContainText(heading.replace("{{count}}", "6"));
  await expect(list).toContainText(text("insider.role.ten_percent_owner"));
  await expect(list.locator('a[href^="/people/"]')).toHaveCount(6);
  await expect(list.locator('a[href="/people/0000009920"]')).toBeVisible();
  // Opening the list does not select the row.
  await expect(row).not.toHaveAttribute("aria-selected", "true");
  await translated(page);
  await page.keyboard.press("Escape");
  await expect(list).toBeHidden();

  // The keyboard reaches the same list: Tab from the name to "+5", Enter opens it and
  // Escape closes it with focus back on "+5"; the row is not selected or opened.
  await row.locator('a[href^="/people/"]').focus();
  await page.keyboard.press("Tab");
  await expect(more).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(list.locator('a[href^="/people/"]')).toHaveCount(6);
  await page.keyboard.press("Escape");
  await expect(list).toBeHidden();
  await expect(more).toBeFocused();
  await expect(row).not.toHaveAttribute("aria-selected", "true");
  expect(new URL(page.url()).pathname).toBe("/companies/0000000123");
});

// A page update, such as choosing a trade for the chart, keeps the table's cells: an open hint or
// focus inside a row stays where it is.
test("selecting a trade leaves the cells of the trade table mounted", async ({ page }) => {
  await page.goto("/companies/0000000123?tab=insider&rows=all");
  const rows = tradeRows(page);
  await expect(rows.nth(1)).toBeVisible();
  // The mark stays on the element only while it is not rendered again from scratch.
  const name = rows.nth(1).locator('a[href^="/people/"]');
  await name.evaluate((element) => { element.dataset.probe = "kept"; });
  await rows.first().getByRole("gridcell").nth(2).click();
  await expect(rows.first()).toHaveAttribute("aria-selected", "true");
  await expect(name).toHaveAttribute("data-probe", "kept");
});

test("the Insider overview names one filer per joint filing with a count",
  async ({ page, text }) => {
  await page.route(/\/api\/v1\/insider\/overview\?/, async route => {
    const response = await route.fetch();
    const body = await response.json();
    // Whichever trades the seed has stand in as large buys, each filed with five partners.
    const sections = ["large_buys", "executive_buys", "holding_increases", "large_sales"];
    const items = sections.map(key => body[key].items).find(list => list.length) ?? [];
    body.large_buys = { ...body.large_buys, total: items.length, items: items.map(
      (item: { owners: unknown[] }) => ({ ...item, owners: [item.owners[0], ...partners] })) };
    await route.fulfill({ response, json: body });
  });
  await page.goto("/insiders?tab=large_buys");
  const row = page.locator("main [data-row-id]").first();
  await expect(row).toBeVisible();
  // As high as a row of a list, whoever filed it.
  const { height } = (await row.boundingBox())!;
  expect(height).toBeLessThanOrEqual(45);
  await expect(row.locator('a[href^="/people/"]')).toHaveCount(1);
  // The name has its own title for when the cell cuts it off.
  const lead = row.locator('a[href^="/people/"]');
  await expect(lead).toHaveAttribute("title", (await lead.textContent())!);
  const more = row.getByRole("button", { name: /5/ });
  await expect(more).toHaveText("+5");
  await more.hover();
  await expect(page.getByRole("tooltip")).toContainText("Synthetic Lake Partners VI, L.P.");
  await more.click();
  const list = page.getByRole("dialog");
  await expect(list.locator('a[href^="/people/"]')).toHaveCount(6);
  await expect(list).toContainText(text("insider.role.ten_percent_owner"));
  await translated(page);
  await page.keyboard.press("Escape");
  await expect(list).toBeHidden();
});
