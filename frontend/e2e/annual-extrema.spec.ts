import { test, expect, sample, output, translated } from "./fixtures";
import path from "node:path";

test("monthly annual high and low month counts and year details", async ({ page, text }, info) => {
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const card = page.locator("#a-extrema");
  await expect(card).toBeVisible();
  await expect(card).toContainText(text("ui.analysis.extrema.high"));
  await expect(card).toContainText(text("ui.analysis.extrema.low"));
  await page.screenshot({ path: path.join(output, `monthly-extrema-${info.project.name}-1440.png`) });
  await card.locator("[data-extrema-years]").click();
  await expect(page.getByRole("dialog").locator("tbody tr")).toHaveCount(2);
  await translated(page);
  await page.keyboard.press("Escape");
  for (const width of [1366, 1440, 1920]) {
    await page.setViewportSize({ width, height: 1000 });
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
  await translated(page);
});
