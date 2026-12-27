import { test, expect, sample, output } from "./fixtures";
import path from "node:path";

for (const kind of ["monthly", "interval"]) {
  test(`${kind} source line distinguishes recomputing from stopped without inputs`,
    async ({ page, text }, info) => {
      const identifier = sample[kind];
      const original = await (await page.request.get(`/api/v1/analyses/${identifier}`)).json();
      for (const sector of ["auto", null]) {
        await page.setViewportSize({ width: sector ? 1366 : 1440, height: sector ? 768 : 900 });
        const view = structuredClone(original);
        view.status = "RUNNING";
        view.params.sector_benchmark = sector;
        view.freshness.expired = true;
        await page.route(`**/api/v1/analyses/${identifier}`,
          route => route.fulfill({ json: view }));
        await page.route(`**/api/v1/analyses/${identifier}/refresh*`,
          route => route.fulfill({ json: view }));
        await page.goto(`/analysis/${kind}?id=${identifier}`);
        await expect(page.getByText(text("ui.analysis.recomputing_prices"))).toBeVisible();
        await expect(page.getByText(text("ui.analysis.expired_refetching"))).toHaveCount(0);
        await page.screenshot({ path: path.join(output,
          `${kind}-recomputing-${sector ?? "none"}-${info.project.name}.png`) });
        await page.unroute(`**/api/v1/analyses/${identifier}`);
        await page.unroute(`**/api/v1/analyses/${identifier}/refresh*`);
      }
      // A scope that hit the recompute limit: no results, no inputs, a stop reason.
      const stopped = structuredClone(original);
      const [first] = stopped.batch.items;
      stopped.status = "PARTIAL";
      stopped.results = [];
      stopped.comparisons = {};
      stopped.progress = [];
      stopped.batch.items = [{ ...first, status: "PARTIAL", wait_reason: JSON.stringify({
        code: "sector.prices_incomplete_stopped", params: { symbol: "XLK", count: 3 } }) }];
      stopped.freshness = { ...stopped.freshness, sources: [], price_expires_at: null,
        expired: true, note: null };
      await page.route(`**/api/v1/analyses/${identifier}`,
        route => route.fulfill({ json: stopped }));
      await page.route(`**/api/v1/analyses/${identifier}/refresh*`,
        route => route.fulfill({ json: stopped }));
      await page.goto(`/analysis/${kind}?id=${identifier}`);
      // The stopped page must render before the absence checks below mean anything.
      await expect(page.getByRole("heading", { level: 1, name: text("ui.nav.research") })).toBeVisible();
      await expect(page.getByText(text("ui.analysis.no_results"))).toBeVisible();
      await expect(page.locator("main")).toContainText(`${first.symbol}: ${
        text("sector.prices_incomplete_stopped").replace("{{symbol}}", "XLK")
          .replace("{{count}}", "3")}`);
      await expect(page.getByText(text("ui.analysis.recomputing_prices"))).toHaveCount(0);
      await expect(page.getByText(text("ui.analysis.expired_refetching"))).toHaveCount(0);
      await expect(page.locator("[data-source-line]")).toHaveCount(0);
      await expect(page.locator("main")).not.toContainText(/24.hour cache|24 小时缓存|— 删除/);
      for (const width of [1366, 1440]) {
        await page.setViewportSize({ width, height: width === 1366 ? 768 : 900 });
        expect(await page.evaluate(() =>
          document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
        await page.screenshot({ path: path.join(output,
          `${kind}-stopped-source-${width}-${info.project.name}.png`) });
      }
    });
}
