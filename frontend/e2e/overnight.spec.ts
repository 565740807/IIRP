import type { Page } from "@playwright/test";
import { test, expect, sample, translated, homeRows, rail } from "./fixtures";

// The overnight hours are not on any of the suite's clocks: the server's answers are served
// as it gives them from 20:00 Eastern before a session to its open (iirp.market.stock_quotes).
const rows = (page: Page) => rail(page).locator("[data-watch-row]");
const words = (value: string) => value.replace(/\s*\{\{\w+\}\}\s*/g, "");
// Sunday 12/6 at 21:41 Eastern; the trades count toward Monday 12/7.
const clock = new Date(sample.clock);
const minutes = clock.getUTCHours() * 60 + clock.getUTCMinutes();
// The regular session in October: 9:30-16:00 Eastern is 13:30-20:00 UTC on weekdays.
const inSession = clock.getUTCDay() % 6 !== 0 && minutes >= 13 * 60 + 30 && minutes < 20 * 60;
const NIGHT_AT = "2026-12-07T02:41:00Z";

type Night = Record<string, unknown> | null;
const trade = (price: string, change: string, extra: Record<string, unknown> = {}): Night => ({
  state: "trade", price, change, at: NIGHT_AT, source: "BOATS Real Time Price",
  session_day: "2026-12-07", quiet: false, ended: false, ...extra });

function boardItem(ticker: string, overnight: Night, extended: unknown = null) {
  return { ticker, name: `${ticker} Corp`, issuer_id: null, added_at: sample.clock, quiet: false,
    quote: { price: "101.5", currency: "USD", change: "-0.0094", session: "close",
      end_date: "2026-12-04", as_of: null, delayed: false, fetched_at: sample.clock },
    extended, overnight, sector: { id: "other", name_key: "ui.watchlist.rail.sector.other" },
    marks: [] };
}

async function serveBoard(page: Page, items: ReturnType<typeof boardItem>[]) {
  await page.route("**/api/v1/*/marks?**", route => route.fulfill({ json: { items: {} } }));
  await page.route("**/api/v1/watchlist/board", route => route.fulfill({ json: {
    as_of: sample.clock, period: "overnight", updated_at: sample.clock, limit: 500,
    move_threshold: 5, items } }));
}

/** The stock header's read of DEMO with the given overnight answer. */
async function serveQuote(page: Page, symbol: string, overnight: Night) {
  await page.route(`**/api/v1/insider/quotes/${symbol}`, route => route.fulfill({ json: {
    symbol, price: "46.67", currency: "USD", quote_status: "CLOSED", overnight,
    today: { mode: "close", status: "available", value: "-0.0042", delayed: false,
      start_date: "2026-12-03", end_date: "2026-12-04" } } }));
}

test("in the overnight hours the side panel says so and each row shows its overnight trade", async ({ page, text }) => {
  await serveBoard(page, [
    boardItem("AAPL", trade("348.95", "0.002154")),
    boardItem("MSFT", trade("492.10", "-0.001420", { quiet: true, at: "2026-12-07T02:12:00Z" })),
    // No trade tonight: the after-hours price stays, else the row is as by day.
    boardItem("DELL", { state: "none" }, { session: "post", price: "356.40", change: "-0.0021",
      at: "2026-12-05T00:58:00Z" }),
    boardItem("TVTX", { state: "none" }),
  ]);
  await page.goto("/");
  await homeRows(page);
  await expect(rows(page)).toHaveCount(4);
  const line = (ticker: string) => rail(page).locator(`[data-watch-extended="${ticker}"]`);
  const night = (ticker: string) => rail(page).locator(`[data-watch-overnight="${ticker}"]`);
  // A trade takes the price and change columns, marked, with no line of its own.
  await expect(night("AAPL")).toContainText("$348.95");
  await expect(night("AAPL")).toContainText(text("ui.watchlist.rail.overnight_mark"));
  await expect(rows(page).nth(0)).toContainText("+0.22%");
  await expect(rows(page).nth(0)).not.toContainText("$101.50");
  await expect(night("AAPL")).toHaveAttribute("title", /BOATS Real Time Price/);
  await expect(line("AAPL")).toHaveCount(0);
  // Half an hour without a trade: the hover names its time.
  await expect(night("MSFT")).toHaveAttribute("title", /9:12/);
  await expect(rows(page).nth(1)).toContainText("−0.14%");
  await expect(line("DELL")).toContainText(text("ui.watchlist.rail.extended.post"));
  // No trade and no after-hours price: the row is as by day, one line shorter than DELL's.
  await expect(line("TVTX")).toHaveCount(0);
  await expect(night("TVTX")).toHaveCount(0);
  await expect(rows(page).nth(3)).toContainText("$101.50");
  const height = async (index: number) => (await rows(page).nth(index).boundingBox())!.height;
  expect(await height(3)).toBeLessThan(await height(2) - 8);
  expect(await height(0)).toBe(await height(3));
  await expect(rail(page).locator("[data-watchlist-footer]"))
    .toContainText(text("ui.watchlist.rail.period.overnight"));
});

test("sorted by change in the overnight hours, the rows follow the change they show", async ({ page }) => {
  // Today's changes run the other way from the overnight trades of AAPL and MSFT.
  const day = (item: ReturnType<typeof boardItem>, change: string) =>
    ({ ...item, quote: { ...item.quote, change } });
  await serveBoard(page, [
    day(boardItem("MSFT", trade("492.10", "-0.001420")), "0.04"),
    day(boardItem("TVTX", { state: "none" }), "-0.005"),
    day(boardItem("AAPL", trade("348.95", "0.002154")), "-0.03"),
    day(boardItem("DELL", { state: "none" }), "0.01"),
  ]);
  await page.goto("/");
  await homeRows(page);
  await rail(page).locator("[data-rail-sort-change]").click();
  const shown = async () => {
    const tickers = await rows(page).evaluateAll((links) =>
      links.map((link) => link.getAttribute("data-watch-row")));
    const changes = await rail(page).locator("[data-watch-change]").allTextContents();
    return { tickers, changes: changes.map((value) => Number(value.replace("−", "-")
      .replace(/[^0-9.+-]/g, ""))) };
  };
  // By today's change MSFT would lead and AAPL come last.
  await expect.poll(async () => (await shown()).tickers).toEqual(["DELL", "AAPL", "MSFT", "TVTX"]);
  const { changes } = await shown();
  expect(changes).toEqual([1, 0.22, -0.14, -0.5]);
  expect(changes).toEqual([...changes].sort((a, b) => b - a));
});

test("the stock header shows the overnight trade beside the close, or that there is none", async ({ page, text }) => {
  await serveQuote(page, "DEMO", trade("46.95", "0.006000"));
  await page.goto("/companies/0000000123");
  const chip = page.locator("[data-stock-overnight]");
  await expect(chip).toHaveAttribute("data-stock-overnight", "trade");
  await expect(chip).toContainText(text("ui.overnight.label"));
  await expect(chip).toContainText("$46.95");
  await expect(chip).toContainText("+0.60%");
  await expect(chip).toContainText("9:41 PM");
  await expect(chip).toHaveAttribute("title", /Dec 7/);
  // The close stays the header's price.
  await expect(page.locator("[data-stock-price]")).toContainText("$46.67");

  await page.unroute("**/api/v1/insider/quotes/DEMO");
  await serveQuote(page, "DEMO", trade("46.95", "0.006000", { ended: true }));
  await page.reload();
  await expect(chip).toContainText(`${words(text("ui.overnight.ended"))} 9:41 PM`);

  for (const state of ["none", "hidden"]) {
    await page.unroute("**/api/v1/insider/quotes/DEMO");
    await serveQuote(page, "DEMO", { state });
    await page.reload();
    await expect(chip).toHaveAttribute("data-stock-overnight", state);
    await expect(chip).toHaveText(text(`ui.overnight.${state}`));
  }
  // Outside the overnight hours there is nothing beside the price.
  await page.unroute("**/api/v1/insider/quotes/DEMO");
  await serveQuote(page, "DEMO", null);
  await page.reload();
  await expect(page.locator("[data-stock-price]")).toContainText("$46.67");
  await expect(chip).toHaveCount(0);
});

test("the home strip says overnight and shows SPY and QQQ under their indexes", async ({ page, text }) => {
  await serveBoard(page, [boardItem("AAPL", trade("348.95", "0.002154"))]);
  await serveQuote(page, "SPY", trade("684.33", "0.001800"));
  await serveQuote(page, "QQQ", trade("671.70", "0.002500"));
  await page.route("**/api/v1/insider/quotes", route => route.fulfill({ status: 202,
    json: { requested: route.request().postDataJSON().symbols } }));
  await page.goto("/");
  await homeRows(page);
  await expect(page.locator("[data-strip-overnight=SPY]")).toContainText("+0.18%");
  await expect(page.locator("[data-strip-overnight=QQQ]")).toContainText("+0.25%");
  // Out of the session the status line says overnight where it said the market was closed.
  if (inSession) return;
  const status = page.locator("[data-market-status]");
  await expect(status).toContainText(words(text("ui.market.overnight")).split(" · ")[0]);
  await expect(status).not.toContainText(text("ui.market.closed").split(" · ")[0]);
});

test("overnight words fit on one line in the header and the side panel", async ({ page }) => {
  await serveBoard(page, [boardItem("AAPL", trade("348.95", "0.002154")),
    boardItem("TVTX", { state: "none" }), boardItem("BKNG", trade("5348.95", "0.002154"))]);
  await serveQuote(page, "DEMO", trade("46.95", "0.006000"));
  await page.goto("/companies/0000000123");
  const chip = page.locator("[data-stock-overnight]");
  await expect(chip).toBeVisible();
  // One line under the price, not cut by the header.
  const box = (await chip.boundingBox())!;
  expect(box.height).toBeLessThan(26);
  const line = (await page.locator("[data-head-line]").boundingBox())!;
  expect(line.height).toBeLessThan(26);
  expect(box.x + box.width).toBeLessThanOrEqual(line.x + line.width + 1);
  // The overnight price and its mark stay inside the row.
  const night = rail(page).locator('[data-watch-overnight="AAPL"]');
  await expect(night).toBeVisible();
  const mark = (await night.locator("[data-watch-overnight-mark]").boundingBox())!;
  const row = (await rows(page).first().boundingBox())!;
  expect(mark.x).toBeGreaterThanOrEqual(row.x);
  expect(mark.y + mark.height).toBeLessThanOrEqual(row.y + row.height);
  // The mark is in the price's column, before a four-digit price too: it never reaches into
  // the code column, where the code's mark icons are.
  for (const ticker of ["AAPL", "BKNG"]) {
    const cell = rail(page).locator(`[data-watch-overnight="${ticker}"]`);
    const column = (await cell.boundingBox())!;
    const own = (await cell.locator("[data-watch-overnight-mark]").boundingBox())!;
    expect(own.x).toBeGreaterThanOrEqual(column.x - 0.5);
    expect(await cell.evaluate((node) => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  }
  await translated(page);
});

const msg = (code: string, params: Record<string, unknown> = {}) => JSON.stringify({ code, params });
const MARKS = [
  { kind: "move", at: sample.clock, anchor: "chart", text: msg("watchlist.mark.move", {
    session: msg("watchlist.mark.session.post"), change: "-5.58", threshold: "5" }) },
  { kind: "earnings", at: sample.clock, anchor: "earnings", text: msg("watchlist.mark.earnings", {
    at: sample.clock, timing: msg("watchlist.mark.timing.post"), eps: msg("watchlist.mark.eps", { value: 3 }) }) },
  { kind: "insider", at: sample.clock, anchor: "insider", text: msg("watchlist.mark.insider", {
    count: 3, at: sample.clock, sides: [msg("watchlist.mark.insider.sold", { amount: "14430000.00" })] }) },
];

test("a long overnight price leaves a four-letter code and its three marks whole", async ({ page }) => {
  // Names without the code in them, three mark icons each, and prices of four and five digits.
  const item = (ticker: string, name: string, price: string) =>
    ({ ...boardItem(ticker, trade(price, "0.002154")), name, marks: MARKS });
  await page.route("**/api/v1/*/watchlist-signals", route => route.fulfill({ json: { items: [] } }));
  await serveBoard(page, [item("BKNG", "Booking Holdings", "5348.95"), item("AAPL", "Apple", "348.95"),
    item("AZOX", "Auto Parts Holdings", "12345.67")]);
  for (const [width, height] of [[2000, 1100], [1366, 768]]) {
    await page.setViewportSize({ width, height });
    await page.goto("/");
    await expect(rail(page).locator('[data-watch-marks="BKNG"] [data-watch-mark]')).toHaveCount(3);
    const fits = await rail(page).evaluate(panel => [...panel.querySelectorAll("li")].flatMap(item => {
      const row = item.querySelector("[data-watch-row]");
      if (!row) return [];
      const code = row.querySelector("[data-watch-code]")!;
      const night = row.querySelector("[data-watch-overnight]")!.getBoundingClientRect();
      const mark = row.querySelector("[data-watch-overnight-mark]")!.getBoundingClientRect();
      const icons = [...item.querySelectorAll("[data-watch-mark]")].map(icon => icon.getBoundingClientRect());
      const apart = (a: DOMRect, b: DOMRect) =>
        a.right <= b.left + 0.5 || b.right <= a.left + 0.5 || a.bottom <= b.top + 0.5 || b.bottom <= a.top + 0.5;
      // Each icon is what a press at its middle reaches.
      const pressed = [...item.querySelectorAll("[data-watch-mark]")].every(icon => {
        const box = icon.getBoundingClientRect();
        const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
        return !!hit && (hit === icon || icon.contains(hit));
      });
      return [{
        ticker: row.getAttribute("data-watch-row"),
        whole: code.scrollWidth <= code.clientWidth,
        icons: icons.length,
        apart: icons.every((icon, index) => icons.slice(index + 1).every(other => apart(icon, other))
          && apart(icon, night) && apart(icon, mark) && icon.left >= code.getBoundingClientRect().right - 0.5),
        pressed,
        markInside: mark.left >= night.left - 0.5 && mark.right <= night.right + 0.5,
      }];
    }));
    expect(fits.map(row => row.ticker).sort(), `${width}`).toEqual(["AAPL", "AZOX", "BKNG"]);
    for (const row of fits) {
      expect(row, `${width} ${row.ticker}`).toMatchObject({ whole: true, icons: 3, apart: true, pressed: true,
        markInside: true });
    }
  }
});
