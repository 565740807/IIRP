import { test, expect, translated } from "./fixtures";
import type { Locator, Page } from "@playwright/test";

// The backend labels a trade from its filers' three calendar years before (pytest covers the
// rule); the synthetic filers have no such years, so these pages are served labelled rows.
const LABELS = ["opportunistic", "routine"] as const;
const WIDTHS = [[1366, 768], [1440, 900], [1920, 1080], [2000, 1100]] as const;
type Row = { table?: string | null; code?: string | null };

function labelled<T extends Row>(rows: T[], open = (row: T) => row.table == null || (row.table === "I" && ["P", "S"].includes(row.code ?? ""))) {
  let index = 0;
  return rows.map((row) => (open(row) ? { ...row, pattern: LABELS[index++ % 2] } : row));
}

async function routeOverview(page: Page) {
  await page.route("**/api/v1/insider/overview**", async (route) => {
    const data = await (await route.fetch()).json();
    for (const name of ["large_buys", "large_sales", "executive_buys", "holding_increases"]) {
      data[name].items = labelled(data[name].items);
    }
    await route.fulfill({ json: data });
  });
}

async function routePerson(page: Page) {
  await page.route("**/api/v1/people/**", async (route) => {
    const data = await (await route.fetch()).json();
    if (Array.isArray(data.items)) {
      data.items = labelled(data.items);
      if (data.data) data.data.items = data.items;
    }
    await route.fulfill({ json: data });
  });
}

/** Each mark shows its whole text inside its own cell, beside a still readable neighbour. */
async function fits(marks: Locator, neighbour: (cell: Locator) => Locator) {
  const count = await marks.count();
  expect(count).toBeGreaterThan(0);
  for (let index = 0; index < count; index += 1) {
    const mark = marks.nth(index);
    const cell = mark.locator("xpath=ancestor::*[self::td or @role='gridcell'][1]");
    const [box, area, beside] = await Promise.all([mark.boundingBox(), cell.boundingBox(), neighbour(cell).boundingBox()]);
    expect(await mark.evaluate((node) => node.scrollWidth <= node.clientWidth)).toBe(true);
    expect(box!.x + box!.width).toBeLessThanOrEqual(area!.x + area!.width + 0.5);
    expect(beside!.width).toBeGreaterThanOrEqual(40);
    // One line: the mark sits on the neighbour's line, not under it.
    expect(Math.abs(box!.y + box!.height / 2 - (beside!.y + beside!.height / 2))).toBeLessThan(8);
  }
}

test("the routine and opportunistic marks fit the Insider overview's trade rows at each width", async ({ page }) => {
  await routeOverview(page);
  for (const tab of ["large_buys", "large_sales"]) {
    for (const [width, height] of WIDTHS) {
      await page.setViewportSize({ width, height });
      await page.goto(`/insiders?tab=${tab}`);
      const marks = page.locator("main [data-trade-pattern]");
      await expect(marks.first()).toBeVisible();
      await fits(marks, (cell) => cell.locator("a[href^='/people/']").first());
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    }
  }
  await translated(page);
});

test("a person page writes the year's habit once above the trades and marks rows with another at each width", async ({ page }) => {
  await routePerson(page);
  for (const [width, height] of WIDTHS) {
    await page.setViewportSize({ width, height });
    await page.goto("/people/0000000456");
    const habit = page.locator("main [data-trade-habit]");
    await expect(habit).toHaveCount(1);
    // The rows alternate the two labels: the habit is the newest row's, the others carry their mark.
    const shown = await habit.getAttribute("data-trade-habit");
    const other = LABELS.find((label) => label !== shown)!;
    const marks = page.locator("main [data-list] [data-trade-pattern]");
    await expect(marks.first()).toBeVisible();
    await expect(page.locator(`main [data-list] [data-trade-pattern='${other}']`)).toHaveCount(await marks.count());
    await fits(marks, (cell) => cell.locator("[data-slot=trade-side]").first());
    const line = await habit.evaluate((node) => ({ lines: Math.round(node.getBoundingClientRect().height / 24),
      cut: node.scrollWidth > node.clientWidth + 1 }));
    expect(line).toEqual({ lines: 1, cut: false });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
  await translated(page);
});

test("the mark states its rule below it on hover or focus and is absent from rows without a label", async ({ page }) => {
  await page.route("**/api/v1/insider/overview**", async (route) => {
    const data = await (await route.fetch()).json();
    data.large_buys.items = data.large_buys.items.map((row: object, index: number) =>
      ({ ...row, pattern: index === 0 ? "routine" : null }));
    await route.fulfill({ json: data });
  });
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.goto("/insiders?tab=large_buys");
  const rows = page.locator("main [data-row-id]");
  await expect(rows.first()).toBeVisible();
  const marks = page.locator("main [data-trade-pattern]");
  await expect(marks).toHaveCount(1);
  await expect(rows.first().locator("[data-trade-pattern='routine']")).toHaveText("Rtn", { useInnerText: true });
  await expect(marks.first()).toHaveAttribute("aria-label", "Routine");
  await marks.first().hover();
  const tip = page.getByRole("tooltip");
  await expect(tip).toContainText("Routine");
  await expect(tip).toContainText("not a buy or sell signal");
  // The rule opens below the mark, its name above the text, and leaves the tabs above free.
  const content = page.locator("[data-slot='tooltip-content']");
  const [mark, box, title, body] = await Promise.all([marks.first().boundingBox(), content.boundingBox(),
    content.locator("p").first().boundingBox(), content.locator("p").nth(1).boundingBox()]);
  expect(box!.y).toBeGreaterThanOrEqual(mark!.y + mark!.height - 1);
  expect(title!.y + title!.height).toBeLessThanOrEqual(body!.y + 1);
  await page.locator("main [data-slot=segmented] [role=radio]").last().click({ timeout: 2_000 });
  await page.mouse.move(5, 5);
  await page.goto("/insiders?tab=large_buys");
  // From the keyboard too.
  await marks.first().focus();
  await expect(tip).toContainText("not a buy or sell signal");
});
