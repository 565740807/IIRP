import path from "node:path";
import type { Page } from "@playwright/test";
import { test, expect, sample, translated, homeRows, rail } from "./fixtures";

const rows = (page: Page) => rail(page).locator("[data-watch-row]");
const lines = (page: Page) => rail(page).locator("[data-watch-extended]");
const order = (page: Page) => rows(page).evaluateAll(links =>
  links.map(link => link.getAttribute("data-watch-row")));
const msg = (code: string, params: Record<string, unknown> = {}) => JSON.stringify({ code, params });
const MOVE = { kind: "move", at: sample.clock, anchor: "chart", text: msg("watchlist.mark.move", {
  session: msg("watchlist.mark.session.post"), change: "-5.58", threshold: "5" }) };
const EARNINGS = { kind: "earnings", at: sample.clock, anchor: "earnings", text: msg(
  "watchlist.mark.earnings", { at: sample.clock, timing: msg("watchlist.mark.timing.post"),
    eps: "" }) };

// Friday 10/9 at 19:59 Eastern: the last after-hours price before the weekend.
const FRIDAY_LATE = "2026-10-09T23:59:00Z";

type Extended = { session: "pre" | "post"; price: string; change: string; at: string } | null;

function boardItem(ticker: string, name: string, sector: string, extended: Extended,
  { price = "101.5", marks = [] as unknown[] } = {}) {
  return { ticker, name, issuer_id: null, added_at: sample.clock, quiet: false, quote: {
    price, currency: "USD", change: "-0.0094", session: "close", end_date: "2026-10-09",
    as_of: null, delayed: false, fetched_at: sample.clock,
  }, extended, sector: { id: sector, name_key: sector === "other" ? "ui.watchlist.rail.sector.other"
    : `ui.sectors.name.${sector}` }, marks };
}

const post = (price: string, change: string, at = FRIDAY_LATE): Extended =>
  ({ session: "post", price, change, at });

/**
 * The panel and the list read these rows (in place of the shared database's) in the given
 * period; a saved order changes them. ``saved`` lists the orders sent.
 */
async function serveBoard(page: Page, items: ReturnType<typeof boardItem>[], period: string) {
  let current = items.map(item => item.ticker);
  const saved: string[][] = [];
  const entries = () => ({ items: current.map(ticker => ({ ticker, name: null, issuer_id: null,
    local: true, added_at: sample.clock })), limit: 500, acknowledged_at: null });
  await page.route("**/api/v1/watchlist/board", route => route.fulfill({ json: {
    as_of: sample.clock, period, updated_at: sample.clock, limit: 500, move_threshold: 5,
    items: current.map(ticker => items.find(item => item.ticker === ticker)),
  } }));
  await page.route("**/api/v1/watchlist", route => route.fulfill({ json: entries() }));
  await page.route("**/api/v1/watchlist/order", async route => {
    current = route.request().postDataJSON().tickers;
    saved.push(current);
    await route.fulfill({ json: entries() });
  });
  return { saved };
}

test("the extended-hours line follows the market clock", async ({ page }) => {
  // The server's period at this run's clock: in session (no line), after hours (the line),
  // or the weekend (Friday's after-hours price with its time).
  const { period } = await (await page.request.get("/api/v1/watchlist/board")).json();
  const extended = period === "regular" ? null
    : post("94.42", "-0.055800", period === "post" ? sample.clock : FRIDAY_LATE);
  await serveBoard(page, [
    boardItem("AAPL", "Apple Inc.", "information_technology", extended),
    boardItem("MSFT", "Microsoft", "information_technology", null),
  ], period);
  await page.goto("/");
  await homeRows(page);
  await expect(rows(page)).toHaveCount(2);
  if (period === "regular") {
    await expect(lines(page)).toHaveCount(0);
    return;
  }
  const row = rows(page).first();
  await expect(lines(page)).toHaveCount(1);
  await expect(row.locator("[data-watch-extended]"))
    .toHaveText(period === "post" ? "Post" : "Post 7:59 PM");
  await expect(row).toContainText("$94.42");
  await expect(row).toContainText("−5.58%");
  await expect(row.locator(".text-down")).toHaveCount(2);
  // The time and day it was quoted on hover.
  await expect(row.locator("[data-watch-extended]")).toHaveAttribute("title",
    period === "post" ? /^Oct 9 / : "Oct 9 7:59 PM ET");
  // The row is still one link, read as one.
  await expect(row).toHaveAccessibleName(/Apple Inc\..*AAPL.*Post.*\$94\.42.*−5\.58%/);
});

test("rows with an extended-hours line drag into place and filter by sector", async ({ page }) => {
  const { saved } = await serveBoard(page, [
    boardItem("AAPL", "Apple Inc.", "information_technology", post("230.10", "0.0062")),
    boardItem("GOOGL", "Alphabet", "communication_services", post("180.00", "-0.0120")),
    boardItem("MSFT", "Microsoft", "information_technology", null),
    boardItem("NVDA", "NVIDIA", "information_technology", post("182.34", "0.0310")),
  ], "closed");
  await page.goto("/");
  await homeRows(page);
  await expect(lines(page)).toHaveCount(3);
  // Mouse: the first row below the second.
  const handle = rail(page).locator("[data-watch-handle]").first();
  const start = (await handle.boundingBox())!;
  const target = (await rows(page).nth(1).boundingBox())!;
  await page.mouse.move(start.x + start.width / 2, start.y + start.height / 2);
  await page.mouse.down();
  await page.mouse.move(start.x + start.width / 2, start.y + start.height / 2 + 8, { steps: 2 });
  await page.mouse.move(start.x + start.width / 2, target.y + target.height * 0.75, { steps: 8 });
  await page.mouse.up();
  await expect.poll(() => order(page)).toEqual(["GOOGL", "AAPL", "MSFT", "NVDA"]);
  // Keyboard: NVDA up by one, a pause after each key as a person's (dnd-kit listens for the
  // arrows once the pick-up has been handled).
  await rail(page).locator('[data-watch-handle="NVDA"]').focus();
  for (const key of ["Space", "ArrowUp", "Space"]) {
    await page.keyboard.press(key);
    await page.waitForTimeout(200);
  }
  await expect.poll(() => order(page)).toEqual(["GOOGL", "AAPL", "NVDA", "MSFT"]);
  expect(saved).toEqual([["GOOGL", "AAPL", "MSFT", "NVDA"], ["GOOGL", "AAPL", "NVDA", "MSFT"]]);
  // One sector's rows keep their lines.
  await rail(page).locator("[data-rail-sectors]").getByRole("radio").nth(1).click();
  await expect.poll(() => order(page)).toEqual(["AAPL", "NVDA", "MSFT"]);
  await expect(lines(page)).toHaveCount(2);
});

test("the extended-hours line fits the panel", async ({ page }, info) => {
  const output = process.env.IIRP_E2E_OUTPUT_DIR!;
  const three = [MOVE, EARNINGS, MOVE];
  const items = (extended: boolean) => [
    boardItem("GOOGL", "Alphabet Inc.", "communication_services",
      extended ? post("1318.20", "-0.101200") : null, { price: "1320.58", marks: three }),
    boardItem("AAPL", "Apple Inc.", "information_technology",
      extended ? post("345.95", "0.006200") : null, { marks: [EARNINGS] }),
    boardItem("CRWD", "CrowdStrike Holdings", "information_technology",
      extended ? post("251.78", "-0.055800") : null, { marks: [MOVE, EARNINGS] }),
    boardItem("TSLA", "Tesla", "consumer_discretionary", null),
    boardItem("NBIS", "Nebius Group", "information_technology",
      extended ? post("174.00", "-0.045700") : null),
  ];
  for (const extended of [false, true]) {
    await page.unroute("**/api/v1/watchlist/board");
    await page.unroute("**/api/v1/watchlist");
    await page.unroute("**/api/v1/watchlist/order");
    await serveBoard(page, items(extended), "closed");
    for (const [width, height] of [[1366, 768], [1440, 900]]) {
      await page.setViewportSize({ width, height });
      await page.goto("/");
      await homeRows(page);
      await expect(lines(page)).toHaveCount(extended ? 4 : 0);
      const fits = await rail(page).evaluate(panel => [...panel.querySelectorAll("li")].map(item => {
        const row = item.querySelector("[data-watch-row]")!;
        const name = row.querySelector("[data-watch-name]")!.getBoundingClientRect();
        const price = row.querySelector("[data-watch-price]")!.getBoundingClientRect();
        const code = row.querySelector("[data-watch-code]")!.getBoundingClientRect();
        const marks = [...item.querySelectorAll("[data-watch-mark]")].map(icon =>
          icon.getBoundingClientRect());
        const label = row.querySelector("[data-watch-extended]");
        const line = label ? [...label.parentElement!.children] : [];
        const boxes = line.map(cell => cell.getBoundingClientRect());
        return {
          ticker: row.getAttribute("data-watch-row"),
          // The icons stay on the code line, in the name column.
          icons: marks.every(icon => icon.right <= name.right + 0.5 && icon.right <= price.left + 0.5
            && Math.abs(icon.top + icon.height / 2 - code.top - code.height / 2) <= 1.5),
          // The line sits under the code line, its three parts side by side, whole.
          under: boxes.every(box => box.top >= code.bottom - 0.5),
          apart: boxes.every((box, index) => index === 0 || box.left >= boxes[index - 1].right - 0.5),
          whole: line.every(cell => cell.scrollWidth <= cell.clientWidth + 0.5)
            && boxes.every(box => box.right <= row.getBoundingClientRect().right + 0.5),
        };
      }));
      expect(fits.filter(row => !row.icons || !row.under || !row.apart || !row.whole)).toEqual([]);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth))
        .toBe(true);
      await page.screenshot({ path: path.join(output,
        `rail-extended-${extended ? "after" : "before"}-${info.project.name}-${width}.png`) });
    }
  }
  await translated(page);
});
