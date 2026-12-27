import { test, expect, sample, translated } from "./fixtures";
import { tradeRows } from "./stock-page";
import type { Page } from "@playwright/test";

// A filing known only by its filing date is stored with that date's 22:00 Eastern bound;
// pages show the date alone and never that bound as the time SEC accepted it.
async function filedCell(page: Page, text: (key: string) => string) {
  // A company's trades are a table, a person's a list.
  const list = page.locator("main [data-list]");
  const table = page.getByRole("region", { name: text("ui.trades.table_label") });
  await expect(list.locator("[data-row-id]").or(table.locator("tbody tr")).first()).toBeVisible();
  await page.locator("[data-column-settings]").first().click();
  const shown = page.locator("[data-column-menu]")
    .getByRole("checkbox", { name: text("ui.trades.filed"), exact: true });
  if (!(await shown.isChecked())) await shown.check();
  await page.keyboard.press("Escape");
  if (await list.count()) return list.locator("[data-row-id]").first().locator("[data-column=filed]");
  const headers = await table.locator("thead th").allInnerTexts();
  const column = headers.findIndex(header => header.includes(text("ui.trades.filed")));
  expect(column).toBeGreaterThanOrEqual(0);
  return table.locator("tbody tr").first().locator("td").nth(column);
}

// The trade is older than the default six months: read the last ten trades.
for (const path of ["/people/0000000901?rows=all&range=10t"]) {
  test(`a filing-date-only trade shows its filing date without a time on ${path.split("?")[0]}`,
    async ({ page, text }) => {
    await page.goto(path);
    const cell = await filedCell(page, text);
    await expect(cell).toHaveText(/\d/);
    await expect(cell).not.toContainText(":");
    if (path.startsWith("/people")) await expect(cell.locator("span").first()).toHaveAttribute("title", text("ui.trades.filing_date_only"));
    else {
      await cell.locator("span").first().hover();
      await expect(page.getByRole("tooltip")).toContainText(text("ui.trades.filing_date_only"));
    }
    await translated(page);
  });
}

test("a filing-date-only trade shows its filing date without a time on a company's page", async ({ page, text }) => {
  await page.goto("/companies/0000000130?tab=insider&rows=all&range=10t");
  await expect(tradeRows(page).first()).toBeVisible();
  // The large view has every column.
  await page.locator("#insider > header").getByRole("button").last().click();
  const cell = page.getByRole("dialog").locator("[data-row-id] [data-column=filed]").first();
  await expect(cell).toHaveText(/\d/);
  await expect(cell).not.toContainText(":");
  await expect(cell.locator("[title]")).toHaveAttribute("title", text("ui.trades.filing_date_only"));
  await translated(page);
});

test("a filing-date-only trade page names the filing date and no acceptance time", async ({ page, text }) => {
  await page.goto(`/transactions/${sample.filing_date_only}`);
  const note = page.getByTestId("filing-date-only");
  await expect(note).toHaveText(text("ui.trades.filing_date_only"));
  const accepted = page.locator("dt", { hasText: text("ui.detail.accepted") }).locator("xpath=following-sibling::dd[1]");
  await expect(accepted).toHaveText(/\d/);
  await expect(accepted).not.toContainText(":");
  await translated(page);
});
