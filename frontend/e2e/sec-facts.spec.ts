import { test, expect, translated, sample, output } from "./fixtures";
import type { Page } from "@playwright/test";
import path from "node:path";

const FACTS = {
  covered: 1104, ok: 1046, new: 12, failed: 3, partial: 1, none: 42, overdue: 61,
  latest_read: sample.clock, overdue_days: 3, overdue_warn_share: 0.05, overdue_warning: true,
};
const SIZES = [{ width: 2000, height: 1100 }, { width: 1366, height: 768 }];

/** The system status as served, with the SEC company facts line replaced. */
const serve = (page: Page, facts: object | null) => page.route("**/api/v1/system", async route => {
  const response = await route.fetch();
  await route.fulfill({ response, json: { ...await response.json(), sec_facts: facts } });
});

const fill = (template: string, values: Record<string, string>) =>
  Object.entries(values).reduce((value, [key, part]) => value.replace(`{{${key}}}`, part), template);

test("the data page counts the companies with SEC company facts and warns when many are overdue",
  async ({ page, text }, info) => {
    const encoded = JSON.stringify({ code: "health.sec_facts_overdue",
      params: { count: 61, covered: 1104, days: 3 } });
    await page.route("**/api/v1/system/health", route => route.fulfill({ json: {
      status: "issues", checked_at: sample.clock,
      groups: [{ key: "sec_facts_overdue", severity: "warning", count: 1, message: encoded,
        since: sample.clock, action: null }],
    } }));
    const system = page.locator('#data-system');
    const label = system.locator("dt", { hasText: text("ui.system.sec_facts") });
    // Before any company is covered the line is left out.
    await serve(page, null);
    for (const size of SIZES) {
      await page.setViewportSize(size);
      await page.goto("/data");
      await expect(system.getByText(text("ui.system.worker"), { exact: true })).toBeVisible();
      await expect(label).toHaveCount(0);
      await page.screenshot({ path: path.join(output,
        `sec-facts-before-${size.width}-${info.project.name}.png`) });
    }
    await page.unroute("**/api/v1/system");
    await serve(page, FACTS);
    const health = page.locator('#data-health');
    const warning = fill(text("health.sec_facts_overdue"),
      { count: "61", covered: "1104", days: "3" });
    for (const size of SIZES) {
      await page.setViewportSize(size);
      await page.goto("/data");
      await expect(label).toBeVisible();
      const value = label.locator("xpath=following-sibling::dd[1]");
      for (const part of [
        fill(text("ui.system.sec_facts_value"), { ok: "1,046", covered: "1,104" }),
        fill(text("ui.system.sec_facts_new"), { count: "12" }),
        fill(text("ui.system.sec_facts_failed"), { count: "4" }),
        fill(text("ui.system.sec_facts_overdue"), { count: "61" }),
      ]) await expect(value).toContainText(part);
      // The line stays on its own cells: nothing runs past the section.
      expect(await value.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true);
      await expect(health.getByText(warning, { exact: true })).toBeVisible();
      await translated(page);
      await page.screenshot({ path: path.join(output,
        `sec-facts-after-${size.width}-${info.project.name}.png`) });
      await system.screenshot({ path: path.join(output,
        `sec-facts-system-${size.width}-${info.project.name}.png`) });
    }
    await label.getByRole("button", { name: text("ui.view.more_info"), exact: true }).hover();
    await expect(page.getByRole("tooltip")).toContainText(
      fill(text("ui.system.sec_facts_info"), { days: "3", percent: "5" }));
  });
