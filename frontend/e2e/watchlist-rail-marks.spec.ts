import path from "node:path";
import type { Page } from "@playwright/test";
import { test, expect, sample, translated, homeRows, rail } from "./fixtures";

const icons = (page: Page, ticker: string) =>
  rail(page).locator(`[data-watch-marks="${ticker}"] [data-watch-mark]`);
const kinds = (page: Page, ticker: string) => icons(page, ticker).evaluateAll(links =>
  links.map(link => link.getAttribute("data-watch-mark")));
// The board's kinds: an installed optional feature may add marks of its own from the shared data.
const BOARD = ["move", "earnings", "insider"];
const boardKinds = async (page: Page, ticker: string) =>
  (await kinds(page, ticker)).filter(kind => BOARD.includes(kind!));
/**
 * The home page with the panel's final rows. Its rows are new elements once dragging loads
 * (their handles appear), and a pointer resting on an icon of the rows before them moves
 * over no new icon, so a hover waits for the handles.
 */
async function railRows(page: Page) {
  await homeRows(page);
  await expect(rail(page).locator("[data-watch-handle]").first()).toBeAttached();
}
const msg = (code: string, params: Record<string, unknown> = {}) => JSON.stringify({ code, params });

const MOVE = { kind: "move", at: sample.clock, anchor: "chart", text: msg("watchlist.mark.move", {
  session: msg("watchlist.mark.session.post"), change: "-5.58", threshold: "5" }) };
const EARNINGS = { kind: "earnings", at: sample.clock, anchor: "earnings", text: msg(
  "watchlist.mark.earnings", { at: sample.clock, timing: msg("watchlist.mark.timing.post"),
    eps: msg("watchlist.mark.eps", { value: 3 }) }) };
const insider = (count: number, amount: string) => ({ kind: "insider", at: sample.clock,
  anchor: "insider", text: msg("watchlist.mark.insider", { count, at: sample.clock,
    sides: [msg("watchlist.mark.insider.sold", { amount })] }) });

function boardItem(ticker: string, name: string | null, issuer: string | null,
  marks: unknown[], price = "101.5") {
  return { ticker, name, issuer_id: issuer, added_at: sample.clock, quiet: false, quote: {
    price, currency: "USD", change: "-0.0558", session: "close", end_date: "2026-10-09",
    as_of: null, delayed: false, fetched_at: sample.clock,
  }, sector: { id: "other", name_key: "ui.watchlist.rail.sector.other" }, marks };
}

/**
 * The panel reads these rows; DEMO (a company here) is the one watched stock in the list.
 * Optional features' marks of the shared data (their /watchlist-signals reads) answer none,
 * so an optional feature's mark of DEMO does not take the place of the board's marks.
 */
async function serveBoard(page: Page, items: () => ReturnType<typeof boardItem>[]) {
  await page.route("**/api/v1/*/marks?**",
    route => route.fulfill({ json: { items: {} } }));
  await page.route("**/api/v1/*/watchlist-signals",
    route => route.fulfill({ json: { items: [] } }));
  await page.route("**/api/v1/watchlist/board", route => route.fulfill({ json: {
    as_of: sample.clock, period: "post", updated_at: sample.clock, limit: 500,
    move_threshold: 5, items: items() } }));
  await page.route("**/api/v1/watchlist", route => route.fulfill({ json: { items: [
    { ticker: "DEMO", name: "Demo Corp", issuer_id: "0000000123", local: true,
      added_at: sample.clock, seen_at: null }], limit: 500, acknowledged_at: null,
  move_threshold: 5 } }));
}

test("the side panel shows three marks in order and the rest on hover", async ({ page }) => {
  const notices: string[] = [];
  page.on("request", request => {
    if (/\/api\/v1\/watchlist\/(news|acknowledged)/.test(request.url())) notices.push(request.url());
  });
  await serveBoard(page, () => [
    boardItem("DEMO", "Demo Corp", "0000000123", [insider(3, "14430000.00"), EARNINGS, MOVE,
      insider(1, "250000.00")]),
    boardItem("SAMP", "Sample Industries", null, [MOVE]),
    boardItem("ZZZQ", null, null, []),
  ]);
  await page.goto("/");
  await railRows(page);
  // The home page has no watchlist notice any more; the marks are in the panel.
  await expect(page.locator("[data-watchlist-news]")).toHaveCount(0);
  expect(await kinds(page, "DEMO")).toEqual(["move", "earnings", "insider"]);
  expect(await boardKinds(page, "SAMP")).toEqual(["move"]);
  await expect(rail(page).locator('[data-watch-marks="ZZZQ"]')).toHaveCount(0);
  // Each icon is named by its own line of the hover.
  const move = icons(page, "DEMO").nth(0);
  await expect(move).toHaveAccessibleName("After hours −5.58% (threshold ±5%, change it in Settings)");
  await expect(icons(page, "DEMO").nth(2)).toHaveAccessibleName(/New Insider trades: 3 filings/);
  // The hover lists every mark, the fourth too (and any an optional feature adds).
  await move.hover();
  const tip = page.getByRole("tooltip");
  await expect(tip.locator("li").first()).toContainText("After hours −5.58%");
  expect(await tip.locator("li").count()).toBeGreaterThanOrEqual(4);
  await expect(tip).toContainText("after the close; EPS estimate 3");
  await expect(tip).toContainText("New Insider trades: 1 filing, sold $");
  // On keyboard focus too.
  await page.keyboard.press("Escape");
  await expect(tip).toHaveCount(0);
  await icons(page, "DEMO").nth(1).focus();
  await expect(tip).toContainText("New Insider trades: 1 filing, sold $");
  // An icon opens its block; the rest of the row opens the stock's home.
  await expect(move).toHaveAttribute("href", "/companies/0000000123#chart");
  await expect(icons(page, "DEMO").nth(2)).toHaveAttribute("href", "/companies/0000000123#insider");
  await expect(icons(page, "SAMP").nth(0)).toHaveAttribute("href", "/market/SAMP");
  await expect(rail(page).locator("[data-watch-row=DEMO]")).toHaveAttribute("href", "/companies/0000000123");
  expect(notices).toEqual([]);
});

test("a mark opens its block; once seen the Insider mark leaves and the others stay",
  async ({ page }) => {
  let seen = false;
  await serveBoard(page, () => [boardItem("DEMO", "Demo Corp", "0000000123",
    seen ? [MOVE, EARNINGS] : [MOVE, EARNINGS, insider(3, "14430000.00")])]);
  await page.route("**/api/v1/watchlist/*/seen", async route => {
    seen = true;
    await route.fulfill({ json: { items: [], limit: 500, acknowledged_at: null, move_threshold: 5 } });
  });
  await page.goto("/");
  await homeRows(page);
  expect(await kinds(page, "DEMO")).toEqual(["move", "earnings", "insider"]);
  const written = page.waitForRequest(request => /\/watchlist\/DEMO\/seen$/.test(request.url()));
  await icons(page, "DEMO").nth(2).click();
  await expect(page).toHaveURL(/\/companies\/0000000123#insider$/);
  const block = page.locator("#insider");
  await expect(block).toHaveAttribute("data-highlight", "");
  await expect(block).toBeFocused();
  await written;
  await expect.poll(() => boardKinds(page, "DEMO")).toEqual(["move", "earnings"]);
  // The earnings icon finds its block on the same page.
  await icons(page, "DEMO").nth(1).click();
  await expect(page).toHaveURL(/\/companies\/0000000123#earnings$/);
  await expect(page.locator("#earnings")).toHaveAttribute("data-highlight", "");
});

test("a row with marks fits the panel and its hover reads whole", async ({ page }, info) => {
  const output = process.env.IIRP_E2E_OUTPUT_DIR!;
  const three = [MOVE, EARNINGS, insider(3, "14430000.00")];
  await serveBoard(page, () => [
    boardItem("GOOGL", "Alphabet Inc.", null, three, "1320.58"),
    boardItem("CRWD", "CrowdStrike Holdings", null, [EARNINGS, insider(1, "5110000.00")]),
    boardItem("DEMO", "Demo Corp", "0000000123", [MOVE]),
    boardItem("NVDA", "NVIDIA", null, three, "182.34"),
  ]);
  for (const [width, height] of [[1366, 768], [1440, 900]]) {
    await page.setViewportSize({ width, height });
    await page.goto("/");
    await railRows(page);
    await expect(icons(page, "GOOGL")).toHaveCount(3);
    const fits = await rail(page).evaluate(panel => [...panel.querySelectorAll("li")].map(item => {
      const row = item.querySelector("[data-watch-row]")!;
      const name = row.querySelector("[data-watch-name]")!.getBoundingClientRect();
      const price = row.querySelector("[data-watch-price]")!.getBoundingClientRect();
      const code = row.querySelector("[data-watch-code]")!;
      const marks = [...item.querySelectorAll("[data-watch-mark]")].map(icon =>
        icon.getBoundingClientRect());
      const line = code.getBoundingClientRect();
      return {
        ticker: row.getAttribute("data-watch-row"),
        inside: marks.every(icon => icon.right <= name.right + 0.5 && icon.right <= price.left + 0.5
          && Math.abs(icon.top + icon.height / 2 - line.top - line.height / 2) <= 1.5),
        after: marks.every(icon => icon.left >= line.right),
        whole: code.scrollWidth <= code.clientWidth,
      };
    }));
    // Icons stay in the name column after the code; a four-letter code beside them reads
    // whole (a longer one may shorten, its full text in the title).
    expect(fits.filter(row => !row.inside || !row.after)).toEqual([]);
    expect(fits.filter(row => row.ticker!.length <= 4 && !row.whole)).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth))
      .toBe(true);
    await icons(page, "GOOGL").nth(0).hover();
    const tip = page.getByRole("tooltip");
    await expect(tip.locator("li")).toHaveCount(3);
    expect(await page.locator("[data-watch-mark-lines]").evaluate(list => {
      const box = list.getBoundingClientRect();
      return box.left >= 0 && box.right <= window.innerWidth && box.bottom <= window.innerHeight
        && [...list.querySelectorAll("li span:last-child")].every(line =>
          line.scrollWidth <= line.clientWidth + 1);
    })).toBe(true);
    await page.screenshot({ path: path.join(output, `rail-marks-${info.project.name}-${width}.png`) });
    await page.mouse.move(width - 10, height - 10);
  }
  await translated(page);
});
