import path from "node:path";
import { test, expect, output, translated, sectionTab } from "../../../../e2e/fixtures";
import type { Page } from "@playwright/test";
import { problemsByWindow } from "../../../../e2e/layout";

// seed.py: DEMO computed (two items below the bar, one not ranked), a bank (CIK 199, watched by
// no one, so opening it marks no watched stock seen) with its financials not read, TEST covered
// and not computed yet; any other company is not covered.
const DEMO = "/companies/0000000123";
const SIZES = [{ width: 2000, height: 1100 }, { width: 1366, height: 768 }];
const tab = (page: Page) => page.locator("[data-stock-tab=checkup]");
// The seed's dates are fixed, so every clock and both languages show the same days: prices
// through 2026-10-07, the period to 2026-07-30 filed 2026-09-03, quarters 2021-11-13 to 2026-08-08.
const DAYS = {
  en: { session: "10/7/2026", end: "7/30/2026", filed: "9/3/2026", first: "11/13/2021", last: "8/8/2026" },
  zh: { session: "2026/10/7", end: "2026/7/30", filed: "2026/9/3", first: "2021/11/13", last: "2026/8/8" },
};
const view = (page: Page) => page.locator("[data-checkup-view]");

for (const size of SIZES) {
  test(`the checkup tab fits its items, notes and history at ${size.width}×${size.height}`,
    async ({ page, text }, info) => {
    await page.setViewportSize(size);
    await page.goto(`${DEMO}?tab=checkup`);
    await expect(view(page).locator("[data-checkup-item]")).toHaveCount(9);
    const days = DAYS[info.project.name as keyof typeof DAYS];
    await expect(view(page).locator("[data-checkup-item=net_income] td").last().locator("span")).toHaveText([
      text("ui.checkup.period_end").replace("{{end}}", days.end),
      text("ui.checkup.filed").replace("{{filed}}", days.filed)]);
    await expect(view(page).locator("[data-checkup-item=momentum] td").last()).toHaveText(
      text("ui.checkup.session").replace("{{session}}", days.session));
    await expect(view(page)).toContainText(text("ui.checkup.as_of").replace("{{session}}", days.session));
    await expect(view(page).locator("[data-checkup-history=revenue] [data-checkup-axis] span"))
      .toHaveText([days.first, days.last]);
    // A loss hangs under the zero line, where the other quarters stand on it.
    const loss = await view(page).locator("[data-checkup-history=net_income]").evaluate((node) => {
      const zero = Number(node.querySelector("line")!.getAttribute("y1"));
      return [...node.querySelectorAll("rect")].map((bar) => [bar.hasAttribute("data-loss"),
        Number(bar.getAttribute("y")) >= zero - 0.01]);
    });
    expect(loss.every(([marked, under]) => marked === under)).toBe(true);
    // The tab row comes with the company's filings, which may arrive after the checkup.
    await expect(sectionTab(page, "checkup")).toHaveAttribute("aria-current", "page");
    await expect(page.locator("#checkup h2")).toHaveText(text("ui.checkup.title"));
    await expect(view(page).locator("[data-checkup-history]")).toHaveCount(5);
    await expect(page.locator("#checkup-notes")).toContainText(text("ui.checkup.note.disclaimer"));
    await expect(view(page).locator("[data-checkup-notes]")).toContainText(text("ui.checkup.note.purpose"));
    await expect(view(page).locator("[data-checkup-item=gross_profit]")).toContainText(text("ui.checkup.fact.gross_profit"));
    const table = await view(page).locator("[data-slot=table-box]").evaluate((node) => node.scrollWidth - node.clientWidth);
    expect(table).toBe(0);
    await translated(page);
    await page.screenshot({ path: path.join(output, "shots", `checkup-${size.width}x${size.height}-${info.project.name}.png`), fullPage: true });
  });
}

test("the tab asks for the checkup only once opened and shows each kind of item", async ({ page, text }) => {
  const asked: string[] = [];
  page.on("request", (request) => { if (request.url().includes("/api/v1/checkup/")) asked.push(request.url()); });
  await page.goto(DEMO);
  await expect(tab(page)).toHaveText(text("ui.checkup.tab"));
  await page.waitForLoadState("networkidle");
  expect(asked).toEqual([]);
  await tab(page).click();
  await expect(page).toHaveURL(new RegExp(`${DEMO}\\?tab=checkup$`));
  await expect(view(page).locator("[data-checkup-item]")).toHaveCount(9);
  expect(asked).toHaveLength(1);
  await expect(view(page).locator("[data-checkup-summary]")).toHaveText(text("ui.checkup.answer_other")
    .replace("{{count}}", "2").replace("{{judged}}", "8").replace("{{items}}",
      [text("ui.checkup.short.dilution"), text("ui.checkup.short.gross_profit")].join(text("format.list_separator"))));
  // Each item says its bar.
  await expect(view(page).locator("[data-checkup-item=dilution]")).toContainText(text("ui.checkup.bar.dilution"));
  await expect(view(page).locator("[data-below=true]")).toHaveCount(2);
  await expect(view(page).locator("[data-checkup-item=dilution]")).toContainText("+12.1%");
  await expect(view(page).locator("[data-checkup-item=accruals]")).toContainText(
    text("ui.checkup.rank.sp500").replace("{{share}}", "31%").replace("{{count}}", "498"));
  await expect(view(page).locator("[data-checkup-item=volatility]")).toContainText(text("ui.checkup.reason.small_group"));
  await expect(view(page).locator("[data-checkup-history=net_income] rect[data-loss]")).toHaveCount(1);
  await page.goBack();
  await expect(page).toHaveURL(new RegExp(`${DEMO}$`));
  await expect(view(page)).toHaveCount(0);
});

test("a bank's four items are not applicable; pending and not covered companies say why", async ({ page, text }) => {
  await page.goto("/companies/0000000199?tab=checkup");
  await expect(view(page).locator("[data-state=not_applicable]")).toHaveCount(4);
  await expect(view(page).locator("[data-checkup-item=net_income]")).toContainText(text("ui.checkup.reason.not_read"));
  await expect(view(page).locator("[data-checkup-notes]")).toContainText(text("ui.checkup.not_applicable_note"));
  await expect(view(page)).toContainText(text("ui.checkup.history.none"));
  await page.goto("/companies/0000000125?tab=checkup");
  await expect(view(page).locator("[data-checkup-state=pending]")).toHaveText(text("ui.checkup.state.pending"));
  await page.goto("/companies/0000000140?tab=checkup");
  await expect(view(page).locator("[data-checkup-state=not_covered]")).toHaveText(text("ui.checkup.state.not_covered"));
});

test("the checkup holds together in every window", async ({ page }) => {
  await page.goto(`${DEMO}?tab=checkup`);
  await expect(view(page).locator("[data-checkup-item]")).toHaveCount(9);
  expect(await problemsByWindow(page, "[data-layout=study]")).toEqual({});
});
