import path from "node:path";
import { test, expect, output, translated } from "./fixtures";

// Every home quote delayed, as before the worker has fetched them: the status line in the page's head
// shows "Updating…" while the first update runs, then the delayed badge. The head keeps its height
// and one line. The S&P 500 itself late, a notice over the page says so.
test("the home status line keeps one height when the delayed badge arrives", async ({ page, text }, info) => {
  await page.route(/\/api\/v1\/home$/, async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    for (const quote of (json.data ?? json).market ?? []) {
      quote.freshness = "delayed";
      quote.reason = JSON.stringify({ code: "quote.delay.stale", params: {} });
    }
    await route.fulfill({ response, json });
  });
  for (const [width, height] of [[1366, 768], [2000, 1100]]) {
    await page.setViewportSize({ width, height });
    await page.goto("/");
    const line = page.locator("[data-page-head]");
    await expect(line.locator("[data-market-status]")).toBeVisible();
    const first = (await line.boundingBox())!.height;
    const badge = line.locator("[data-market-delayed]");
    await expect(badge).toBeVisible();
    expect((await line.boundingBox())!.height, `${width}`).toBe(first);
    // One line, as tall as a control; a long reason is cut, whole on hover.
    expect(first, `${width}`).toBeLessThanOrEqual(33);
    await expect(page.locator("[data-notice]").filter({ hasText: text("ui.notice.delayed") })).toBeVisible();
    await expect(badge).toHaveAttribute("title", /\S/);
    await translated(page);
    await line.screenshot({ path: path.join(output, `home-status-line-${info.project.name}-${width}.png`) });
  }
});

// The placeholders and what takes their place are as tall: nothing under them moves when the
// quotes come (the animated numbers have room above and below their line).
test("the market strips keep their placeholders' height when the quotes come", async ({ page }) => {
  let held = true;
  // The quotes and the sectors' changes, held until the placeholders are measured.
  await page.route(/\/api\/v1\/(home|sectors)$/, async (route) => {
    const response = await route.fetch();
    while (held) await new Promise((resolve) => setTimeout(resolve, 50));
    await route.fulfill({ response });
  });
  for (const [width, height] of [[1366, 768], [2000, 1100]]) {
    held = true;
    await page.setViewportSize({ width, height });
    await page.goto("/");
    // The index strip, and the bars of the sectors' card.
    const strips = [page.locator("[data-index-strip]"), page.locator("[data-sector-index]")];
    for (const strip of strips) await expect(strip.locator("[data-slot=skeleton]").first()).toBeVisible();
    const heights = () => Promise.all(strips.map(async (strip) => (await strip.boundingBox())!.height));
    const before = await heights();
    held = false;
    for (const strip of strips) await expect(strip.locator("a").first()).toBeVisible();
    await page.waitForTimeout(500);
    expect(await heights(), `${width}`).toEqual(before);
  }
});
