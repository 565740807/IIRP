import { test, expect, translated } from "./fixtures";

const SILENT = [{ symbol: "CNH=X", last_bar: null }, { symbol: "GONE", last_bar: "2026-08-14" }];

test("series the source has no prices for are listed in the long-term section", async ({ page, text }) => {
  // The synthetic stack has no silent series; the saved inventory gets two added.
  await page.route(/\/api\/v1\/long-prices$/, async route => {
    const saved = await (await route.fetch()).json();
    await route.fulfill({ json: { ...saved, silent: SILENT } });
  });
  await page.goto("/data?tab=prices");
  const section = page.getByRole("region", { name: text("ui.long_prices.title") });
  const summary = section.getByText(text("ui.long_prices.silent_list").replace("{{count}}", "2"));
  await summary.click();
  const list = section.locator("details").filter({ hasText: text("ui.long_prices.silent_list").replace("{{count}}", "2") });
  await expect(list.getByText(`CNH=X · ${text("ui.long_prices.silent_never")}`)).toBeVisible();
  await expect(list.getByText(`GONE · ${text("ui.long_prices.silent_recent").replace("{{date}}", "2026-08-14")}`))
    .toBeVisible();
  for (const width of [1366, 390]) {
    await page.setViewportSize({ width, height: 900 });
    // Each line wraps inside the section; none is clipped.
    expect(await section.evaluate(node => {
      const box = node.getBoundingClientRect();
      return [...node.querySelectorAll("details summary, details p")].every(child => {
        const own = child.getBoundingClientRect();
        return own.left >= box.left - 1 && own.right <= box.right + 1 && child.scrollWidth <= child.clientWidth + 1;
      });
    })).toBe(true);
  }
  await translated(page);
});
