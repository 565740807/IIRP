import { test, expect, translated } from "./fixtures";

// The filing wrote "N O G"; SEC's ticker table lists NOG for the CIK. The trade is
// older than the default six months: read the last ten trades.
test("a malformed filed ticker shows SEC's code and keeps the filed text on hover", async ({ page, text }) => {
  const filed = text("ui.ticker.filed").replace("{{raw}}", "N O G");
  await page.goto("/people/0000000905?rows=all&range=10t");
  const table = page.getByRole("grid", { name: text("ui.trades.table_label") });
  const chip = table.locator("[data-row-id]").first().getByText("NOG", { exact: true });
  await expect(chip).toBeVisible();
  await expect(chip).toHaveAttribute("title", filed);
  await expect(table.getByText("N O G", { exact: true })).toHaveCount(0);

  await page.goto("/companies/0000000150");
  await expect(page.getByText(filed)).toBeVisible();
  await translated(page);
});
