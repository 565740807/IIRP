import type { Page } from "@playwright/test";
import { test, expect } from "./fixtures";
import { tradeRows } from "./stock-page";

const COMPANY = "/companies/0000000123";
const NAME = "VAN DER BERG-SMITHSON ALEXANDRA";
async function longFilings(page: Page) {
  await page.route("**/api/v1/companies/0000000123/insider-summary?**", async route => {
    const response = await route.fetch();
    const summary = await response.json();
    for (const filing of summary.filings) {
      filing.owners = [{ ...filing.owners[0], name: NAME, roles: ["Chief Financial Officer"] }];
      for (const side of filing.sides) side.plan = true;
    }
    await route.fulfill({ response, json: summary });
  });
}

/** Long names in the watchlist side panel. The panel reads its board again on its own, also as a
 * test ends; the board is read once here, so each read is answered at once and none is left
 * waiting for a fetch when the test's routes are removed. */
async function longNames(page: Page) {
  const board = await (await page.request.get("/api/v1/watchlist/board")).json();
  const names = ["ADVANCED MICRO DEVICES INCORPORATED", "ALPHABET CLASS A INCORPORATED"];
  board.items.forEach((item: { name: string }, index: number) => {
    item.name = names[index % names.length];
  });
  await page.route("**/api/v1/watchlist/board", route => route.fulfill({ json: board }));
}

async function longText(page: Page) {
  await longFilings(page);
  await longNames(page);
}

for (const width of [1366, 1920]) {
  test(`important text is readable at ${width}`, async ({ page }) => {
    await longText(page);
    await page.setViewportSize({ width, height: 900 });
    await page.goto(COMPANY);
    await expect(page.locator("[data-testid=overview-chart] canvas").first()).toBeVisible();
    await page.waitForLoadState("networkidle");
    await page.screenshot({ path: test.info().outputPath(`company-${width}.png`) });
    const company = await page.evaluate(() => {
      const person = document.querySelector("[data-filer]")!.closest("[role=gridcell]")!;
      const sides = [...document.querySelectorAll<HTMLElement>("#insider [data-side]")];
      const names = [...document.querySelectorAll("[data-watch-row]")].map(row => {
        const name = row.querySelector("[data-watch-name]")
          ?? row.firstElementChild!.firstElementChild!;
        return { whole: name.scrollWidth <= name.clientWidth + 1,
          text: name.textContent?.trim() };
      });
      return { person: person.getBoundingClientRect().width,
        sides: sides.every(side => side.scrollWidth <= side.clientWidth + 1), names };
    });
    expect(company.person).toBeGreaterThanOrEqual(120);
    expect(company.sides).toBe(true);
    expect(company.names.length).toBeGreaterThan(0);
    expect(company.names.every(item => item.whole), JSON.stringify(company.names)).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });
}

test("a filing's line opens its trade from the keyboard", async ({ page }) => {
  await longFilings(page);
  await page.goto(COMPANY);
  const rows = tradeRows(page);
  await expect(rows.first()).toContainText(/alexandra/i);
  await page.locator("#insider [role=grid]").focus();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/transactions\//);
});
