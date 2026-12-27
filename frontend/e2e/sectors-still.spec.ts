import { test, expect } from "./fixtures";

// The filters and the line under them keep their height while the sectors are read, so the list
// does not move down when the data comes.
for (const [width, height] of [[2000, 1100], [1366, 768]]) {
  test(`the sectors table stays put as the data comes at ${width}×${height}`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height });
    await page.addInitScript(() => {
      const shifts: number[] = [];
      (window as unknown as { shifts: number[] }).shifts = shifts;
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries() as unknown as { value: number; hadRecentInput: boolean }[]) {
          if (!entry.hadRecentInput) shifts.push(entry.value);
        }
      }).observe({ type: "layout-shift", buffered: true });
    });
    let release = () => {};
    const held = new Promise<void>((resolve) => { release = resolve; });
    await page.route(/\/api\/v1\/sectors(\?|$)/, async (route) => {
      await held;
      await route.continue().catch(() => undefined);
    });
    await page.goto("/sectors");
    await expect(page.locator("[data-sector-status]")).toBeVisible();
    const tops = () => page.evaluate(() => ["[data-filter-bar]", "[data-sector-status]", "[data-sector-view]"]
      .map((part) => Math.round(document.querySelector(part)!.getBoundingClientRect().top)));
    const before = await tops();
    release();
    await expect(page.locator("main [data-list] [data-row-id]").first()).toBeVisible();
    await expect(page.locator("[data-column-settings]")).toBeVisible();
    expect(await tops()).toEqual(before);
    await page.waitForTimeout(500);
    const total = await page.evaluate(() =>
      (window as unknown as { shifts: number[] }).shifts.reduce((sum, value) => sum + value, 0));
    await info.attach(`cls-${width}`, { body: JSON.stringify({ total }), contentType: "application/json" });
    expect(total).toBeLessThanOrEqual(0.1);
  });
}
