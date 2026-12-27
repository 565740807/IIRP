import type { Page } from "@playwright/test";
import { test, expect, translated } from "./fixtures";

const stats = (page: Page) => page.locator("[data-insider-stats]");

function overviewRead(page: Page, days: string) {
  return page.waitForResponse((response) => {
    const url = new URL(response.url());
    return url.pathname === "/api/v1/insider/overview" && url.searchParams.get("days") === days;
  });
}

test("the totals are the server's, drawn from the trades of the lists", async ({ page }) => {
  const read = overviewRead(page, "90");
  await page.goto("/insiders?days=90&tab=companies");
  const data = await (await read).json();
  const companies = data.companies.items as { buy_people: number; sell_people: number }[];
  expect(companies.length).toBe(data.companies.total);
  for (const side of ["buy", "sell"] as const) {
    const totals = data.stats[side];
    expect(totals.trades).toBeGreaterThan(0);
    expect(totals.companies).toBe(companies.filter((item) => item[`${side}_people`] > 0).length);
    const line = stats(page).locator(`[data-stats-side=${side}]`);
    await expect(line.locator("[data-stats-counts]")).toContainText(`${totals.trades} trade`);
    await expect(line.locator("[data-stats-counts]")).toContainText(`${totals.people} insider`);
    await expect(line.locator("[data-stats-amount]")).not.toHaveText("—");
  }
  expect(data.stats.basis).toBe("trade_date");
  await expect(stats(page).locator("[data-stats-net]")).toBeVisible();
  // The sectors with trades, largest first, as the server orders them.
  const sectors = (data.stats.sectors as { id: string; companies: number }[])
    .filter((sector) => sector.companies > 0).map((sector) => sector.id);
  expect(sectors).toContain("information_technology");
  await expect.poll(() => stats(page).locator("[data-stats-part]").evaluateAll(
    (parts) => parts.map((part) => part.getAttribute("data-stats-part")))).toEqual(sectors);
});

test("filed today reads today's filings; an empty day names the latest one", async ({ page, text }) => {
  await page.goto("/insiders?tab=large_buys");
  await expect(stats(page)).toBeVisible();
  await page.locator("[data-facet=days]").click();
  const read = overviewRead(page, "today");
  await page.getByRole("menuitemradio", { name: text("ui.overview.today"), exact: true }).click();
  await expect(page).toHaveURL(/days=today/);
  const data = await (await read).json();
  // The seed files nothing on the clock's own day.
  expect(data.stats.basis).toBe("accepted");
  expect(data.stats.start_date).toBe(data.stats.end_date);
  expect(data.stats.buy.trades + data.stats.sell.trades).toBe(0);
  expect(data.stats.latest_filing_day < data.stats.end_date).toBe(true);
  const day = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" })
    .format(new Date(`${data.stats.latest_filing_day}T00:00:00Z`));
  const empty = stats(page).locator("[data-stats-empty-today]");
  await expect(empty).toContainText(text("ui.overview.stats.today_empty"));
  await expect(empty).toContainText(day);
  await expect(stats(page).locator("[data-stats-side]")).toHaveCount(0);
  await expect(page.locator("main [data-row-id]")).toHaveCount(0);
  await expect(page.locator("[data-facet=days][data-changed]")).toContainText(text("ui.overview.today"));
});

test("the sector table opens larger with each sector's industry groups", async ({ page }) => {
  const read = overviewRead(page, "90");
  await page.goto("/insiders?days=90");
  const { stats: totals } = await (await read).json();
  await stats(page).locator("[data-stats-open]").click();
  const focus = page.locator("[data-stats-focus]");
  await expect(focus).toBeVisible();
  // Eleven sectors and the unclassified row, each followed by its groups with trades.
  expect(totals.sectors).toHaveLength(12);
  await expect(focus.locator("tbody tr")).toHaveCount(12 + totals.groups.length);
  const first = totals.sectors[0].id;
  expect(first).toBe("information_technology");
  await expect(focus.locator("tbody tr").first()).toHaveAttribute("data-stats-row", first);
  await expect(focus.locator("tbody tr").nth(1)).toHaveAttribute("data-stats-row", "software_services");
  await page.keyboard.press("Escape");
  await expect(focus).toHaveCount(0);
});

test("a sector with companies placed by their SIC code is marked, unclassified last", async ({ page, text }) => {
  const read = overviewRead(page, "90");
  await page.goto("/insiders?days=90");
  const { stats: totals } = await (await read).json();
  const sectors = totals.sectors as { id: string; companies: number; sic_companies: number }[];
  // SMLC has no GICS or Yahoo sector; its SIC code places it in information technology.
  expect(sectors.find((sector) => sector.id === "information_technology")?.sic_companies).toBe(1);
  expect(sectors.at(-1)?.id).toBe("unclassified");
  await expect(stats(page).locator("[data-stats-part=information_technology] [data-stats-sic]"))
    .toHaveText(text("ui.overview.stats.sic_mark"));
  await stats(page).locator("[data-stats-open]").click();
  const focus = page.locator("[data-stats-focus]");
  await expect(focus.locator("[data-stats-row=sic]")).toContainText(text("ui.overview.stats.sic"));
  await expect(focus.locator("tbody tr").last()).toHaveAttribute("data-stats-row", "unclassified");
  await expect(focus.locator("[data-stats-sic-note]")).toBeVisible();
  await translated(page);
});

test("a chosen sector is shared among its industry groups", async ({ page }) => {
  const read = overviewRead(page, "90");
  await page.goto("/insiders?days=90&sector=information_technology");
  const data = await (await read).json();
  const groups = data.stats.groups.map((group: { id: string }) => group.id);
  expect(groups).toContain("software_services");
  await expect.poll(() => stats(page).locator("[data-stats-part]").evaluateAll(
    (parts) => parts.map((part) => part.getAttribute("data-stats-part")))).toEqual(groups);
  await expect(stats(page).locator("[data-stats-part=information_technology]")).toHaveCount(0);
});

for (const [width, height] of [[1366, 768], [1440, 900]]) {
  test(`the totals take three lines and leave list rows on a ${width}×${height} screen`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.goto("/insiders?days=90&tab=companies");
    const rows = page.locator("main [data-list] [data-row-id]");
    await expect(rows.first()).toBeVisible();
    await expect(stats(page).locator("[data-stats-side=sell]")).toBeVisible();
    const box = await stats(page).evaluate((element) => {
      const lines = [...element.querySelectorAll("[data-stats-side], [data-stats-range], [data-stats-net]")];
      return {
        height: element.getBoundingClientRect().height,
        overflow: lines.filter((line) => line.scrollWidth > line.clientWidth + 1).length,
      };
    });
    expect(box.height).toBeLessThanOrEqual(84);
    expect(box.overflow).toBe(0);
    const fit = await page.evaluate(() => {
      const row = document.querySelector("main [data-list] [data-row-id]")!.getBoundingClientRect();
      return Math.floor((window.innerHeight - row.top) / row.height);
    });
    expect(fit).toBeGreaterThanOrEqual(width === 1366 ? 8 : 11);
    await translated(page);
  });
}
