import path from "node:path";
import type { Page } from "@playwright/test";
import { test, expect, output, sample, translated, homeRows, openSettings, rail } from "./fixtures";

const headToggle = (page: Page) => rail(page).locator('[data-rail-toggle="head"]');
const barToggle = (page: Page) => page.locator('header [data-rail-toggle="bar"]');
const fits = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const msg = (code: string, params: Record<string, unknown> = {}) =>
  JSON.stringify({ code, params });

const MOVE = { kind: "move", at: sample.clock, anchor: "chart", text: msg("watchlist.mark.move", {
  session: msg("watchlist.mark.session.post"), change: "-5.58", threshold: "5" }) };
const EARNINGS = { kind: "earnings", at: sample.clock, anchor: "earnings", text: msg(
  "watchlist.mark.earnings", { at: sample.clock, timing: msg("watchlist.mark.timing.post"),
    eps: msg("watchlist.mark.eps", { value: 3 }) }) };

function boardItem(ticker: string, name: string | null, issuer: string | null,
  change: string, marks: unknown[] = []) {
  return { ticker, name, issuer_id: issuer, added_at: sample.clock, quiet: false, quote: {
    price: "101.5", currency: "USD", change, session: "close", end_date: "2026-10-09",
    as_of: null, delayed: false, fetched_at: sample.clock,
  }, sector: { id: "other", name_key: "ui.watchlist.rail.sector.other" }, marks };
}

async function serveBoard(page: Page, items: ReturnType<typeof boardItem>[]) {
  await page.route("**/api/v1/watchlist/board", route => route.fulfill({ json: {
    as_of: sample.clock, period: "post", updated_at: sample.clock, limit: 500,
    move_threshold: 5, items } }));
}

/** Beside the page: the panel with its own button, or away with the top bar's button. */
async function expectBeside(page: Page, shown: boolean, width = 240) {
  if (!shown) {
    await expect(rail(page)).toHaveCount(0);
    await expect(barToggle(page)).toHaveAttribute("aria-expanded", "false");
    return;
  }
  await expect(rail(page)).toHaveAttribute("data-watchlist-rail", "beside");
  await expect(headToggle(page)).toHaveAttribute("aria-expanded", "true");
  await expect(barToggle(page)).toHaveCount(0);
  expect((await rail(page).boundingBox())!.width).toBe(width);
}

test("put the panel away and back with its button, the top bar's button and [", async ({
  page, text,
}) => {
  await page.goto("/");
  await homeRows(page);
  await expectBeside(page, true);
  await expect(headToggle(page)).toHaveAccessibleName(text("ui.watchlist.rail.collapse"));
  await headToggle(page).click();
  await expectBeside(page, false);
  await expect(barToggle(page)).toHaveAccessibleName(text("ui.watchlist.rail.expand"));
  await barToggle(page).click();
  await expectBeside(page, true);
  // From the keyboard the focus goes to the button that undoes it.
  await headToggle(page).press("Enter");
  await expect(barToggle(page)).toBeFocused();
  await barToggle(page).press("Enter");
  await expect(headToggle(page)).toBeFocused();
  await page.keyboard.press("[");
  await expectBeside(page, false);
  // Typed into the search box, or with a modifier, the key does nothing.
  const search = page.locator("header input").first();
  await search.focus();
  await page.keyboard.press("[");
  await expect(search).toHaveValue("[");
  await search.fill("");
  await search.blur();
  await page.keyboard.press("Control+[");
  await page.keyboard.press("Alt+[");
  await expectBeside(page, false);
  await page.keyboard.press("[");
  await expectBeside(page, true);
  await page.keyboard.press("[");
  // Remembered in this browser.
  await page.reload();
  await homeRows(page);
  await expectBeside(page, false);
  await page.setViewportSize({ width: 1600, height: 900 });
  await expectBeside(page, false);
  await barToggle(page).click();
  await page.reload();
  await homeRows(page);
  await expectBeside(page, true, 272);
});

test("below 1360px the panel is a drawer that closes when a stock is opened", async ({
  page, text,
}) => {
  const boards: string[] = [];
  page.on("request", request => {
    if (request.url().endsWith("/watchlist/board")) boards.push(request.url());
  });
  await page.setViewportSize({ width: 1359, height: 800 });
  await page.goto("/insiders");
  await expect(page.locator("main table:visible").first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  // Closed: the page has the whole width; the stocks are read once, for when it opens.
  await expect(rail(page)).toHaveCount(0);
  await expect.poll(() => boards.length).toBe(1);
  const width = () => page.locator("main").evaluate(element => element.getBoundingClientRect().width);
  const whole = await width();
  await barToggle(page).click();
  const drawer = page.locator('[data-watchlist-rail="drawer"]');
  await expect(drawer).toBeVisible();
  await expect(drawer).toBeFocused();
  await expect(drawer.locator("[data-watch-row]").first()).toBeVisible();
  // Over the page, which keeps its width, and under the top bar.
  expect(await width()).toBe(whole);
  const [box, bar] = [(await drawer.boundingBox())!, (await page.locator("[data-scroll-header]").first().boundingBox())!];
  expect(box.width).toBe(320);
  expect(box.y).toBe(bar.y + bar.height);
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);
  await expect(barToggle(page)).toBeFocused();
  await page.keyboard.press("[");
  await expect(drawer).toBeVisible();
  await drawer.locator('[data-watch-row="DEMO"]').click();
  await expect(page).toHaveURL(/\/companies\/0000000123$/);
  await expect(drawer).toHaveCount(0);
  await expect(page.locator("[data-entity-head]")).toBeVisible();
  // So does the browser's back; and under another window the key opens nothing.
  await page.keyboard.press("[");
  await expect(drawer).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/insiders$/);
  await expect(drawer).toHaveCount(0);
  await openSettings(page, text);
  const settings = page.getByRole("dialog");
  await settings.getByRole("heading").first().click();
  await page.keyboard.press("[");
  await expect(settings).toBeVisible();
  await expect(drawer).toHaveCount(0);
  await page.keyboard.press("Escape");
  // A wide window has the panel beside the page whatever the drawer did; back in a compact one
  // the drawer is closed.
  await page.setViewportSize({ width: 1361, height: 800 });
  await expectBeside(page, true);
  await page.setViewportSize({ width: 820, height: 800 });
  await expect(rail(page)).toHaveCount(0);
  expect(await fits(page)).toBe(true);
});

test("a row in the drawer opens the stock; its marks' hover names every mark", async ({ page }) => {
  await serveBoard(page, [
    boardItem("SAMP", "SAMPLE INDUSTRIES", null, "-0.0125"),
    boardItem("DEMO", "Demo Corp", "0000000123", "0.0231", [EARNINGS, MOVE]),
  ]);
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/");
  await homeRows(page);
  await barToggle(page).click();
  const demo = rail(page).locator('[data-watch-row="DEMO"]');
  await expect(demo).toContainText("+2.31%");
  await expect(demo.locator(".text-up[data-watch-change]")).toHaveCount(1);
  await expect(rail(page).locator('[data-watch-row="SAMP"] .text-down')).toContainText("−1.25%");
  // The rows are new elements once dragging has loaded.
  await expect(rail(page).locator("[data-watch-handle]").first()).toBeAttached();
  await rail(page).locator('[data-watch-marks="DEMO"] [data-watch-mark=move]').hover();
  const lines = page.getByRole("tooltip").locator("[data-watch-mark-lines] li");
  // Both of the board's marks, and those an installed optional feature adds from the shared data.
  await expect.poll(() => lines.count()).toBeGreaterThanOrEqual(2);
  await expect(lines.first()).toContainText("5.58%");
  await translated(page);
});

test("a closed drawer loads no dragging", async ({ page }) => {
  const chunks: string[] = [];
  page.on("request", request => {
    if (/\/assets\/(vendor-dnd|RailSortable)-[^/]*\.js$/.test(request.url())) {
      chunks.push(request.url());
    }
  });
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/companies/0000000123");
  await expect(page.locator("main h2, main table").first()).toBeVisible();
  await page.waitForTimeout(1_500);
  expect(chunks).toEqual([]);
  await barToggle(page).click();
  await expect(rail(page).locator("[data-watch-handle]").first()).toBeAttached();
  expect(chunks.some(url => url.includes("/vendor-dnd-"))).toBe(true);
});

test("the panel and the page fit beside each other, and the drawer over it", async ({
  page, text,
}, info) => {
  // Ten pages, each from cold.
  test.setTimeout(75_000);
  const sizes = [[820, 900], [1280, 800], [1361, 768], [1440, 900], [2000, 1100]];
  for (const [width, height] of sizes) {
    await page.setViewportSize({ width, height });
    for (const [name, href] of [["home", "/"], ["company", "/companies/0000000123"]]) {
      await page.goto(href);
      await expect(page.locator("main h2, main table").first()).toBeVisible();
      if (name === "home") await homeRows(page);
      expect(await fits(page), `${name} ${width}`).toBe(true);
      if (width < 1360) await barToggle(page).click();
      await expect(rail(page).locator("[data-watch-row]").first()).toBeVisible();
      const where = `${name} ${width}`;
      expect(await fits(page), where).toBe(true);
      // Every row's price, change and code within the panel, and its line where it has closes.
      const cut = await rail(page).evaluate(panel => [...panel.querySelectorAll("[data-watch-row]")]
        .flatMap(row => [...row.querySelectorAll("[data-watch-price], [data-watch-change], [data-watch-code]")]
          .filter(part => part.scrollWidth > part.clientWidth + 1
            || part.getBoundingClientRect().right > row.getBoundingClientRect().right + 0.5)
          .map(part => `${row.getAttribute("data-watch-row")}: ${part.textContent}`)));
      expect(cut, where).toEqual([]);
      await expect(rail(page).getByRole("heading", { name: text("ui.watchlist.rail.title") })).toBeVisible();
      await page.screenshot({ path: path.join(output, "collapse", `${name}-${info.project.name}-${width}.png`) });
    }
  }
  await translated(page);
});

test("a row's small line has the stock's last closes, colored by its ends", async ({ page }) => {
  const trend = (closes: string[]) => ({ closes, start_date: "2026-08-12", end_date: "2026-10-08" });
  await serveBoard(page, [
    { ...boardItem("AAPL", "Apple Inc.", null, "-0.0125"), trend: trend(["100.00", "98.00", "104.00"]) },
    { ...boardItem("MSFT", "Microsoft", null, "0.0125"), trend: trend(["100.00", "98.00"]) },
    { ...boardItem("NEWQ", "New Quote Corp", null, "0.0125"), trend: null },
  ] as ReturnType<typeof boardItem>[]);
  await page.goto("/");
  await homeRows(page);
  const line = (ticker: string) => rail(page).locator(`[data-watch-row="${ticker}"] [data-sparkline]`);
  await expect(line("AAPL")).toHaveAttribute("data-sparkline", "up");
  await expect(line("MSFT")).toHaveAttribute("data-sparkline", "down");
  await expect(line("NEWQ")).toHaveAttribute("data-sparkline", "empty");
  // An empty place as wide as a line, so the prices stay in one column.
  const lefts = await rail(page).locator("[data-watch-price]")
    .evaluateAll(cells => cells.map(cell => Math.round(cell.getBoundingClientRect().right)));
  expect(new Set(lefts).size).toBe(1);
});
