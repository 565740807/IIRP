import type { Page } from "@playwright/test";
import { test, expect, sample, translated, homeRows, rail } from "./fixtures";

const rows = (page: Page) => rail(page).locator("[data-watch-row]");
const order = (page: Page) => rows(page).evaluateAll(links =>
  links.map(link => link.getAttribute("data-watch-row")));
const pills = (page: Page) => rail(page).locator("[data-rail-sectors] [role=radio]");
/** The filter of one sector, by its place: all, then as ITEMS has them, most stocks first. */
const IDS = ["all", "information_technology", "communication_services", "consumer_discretionary", "other"];
const pill = (page: Page, id: string) => pills(page).nth(IDS.indexOf(id));

function boardItem(ticker: string, sector: string, change: string | null) {
  return { ticker, name: null, issuer_id: null, added_at: sample.clock, quiet: false, quote: {
    price: change === null ? null : "101.5", currency: "USD", change, session: "close",
    end_date: "2026-10-09", as_of: null, delayed: false, fetched_at: sample.clock,
  }, sector: { id: sector, name_key: sector === "other" ? "ui.watchlist.rail.sector.other"
    : `ui.sectors.name.${sector}` }, marks: [] };
}

const ITEMS = [
  boardItem("AAPL", "information_technology", "0.0042"),
  boardItem("MSFT", "information_technology", "-0.0125"),
  boardItem("ZZZQ", "other", null),
  boardItem("GOOGL", "communication_services", "-0.0060"),
  boardItem("AMZN", "consumer_discretionary", "0.0118"),
  boardItem("NVDA", "information_technology", "0.0310"),
  boardItem("META", "communication_services", "0.0204"),
  boardItem("TSLA", "consumer_discretionary", "-0.0233"),
];
const ALL = ITEMS.map(item => item.ticker);

/**
 * The panel and the settings list read this list (in place of the shared database's); a
 * saved order and a removal change it. ``saved`` lists the orders sent.
 */
async function serveList(page: Page) {
  let current = [...ALL];
  const saved: string[][] = [];
  const entries = () => ({ items: current.map(ticker => ({ ticker, name: null, issuer_id: null,
    local: true, added_at: sample.clock })), limit: 500, acknowledged_at: null });
  // Registered first, so the board and order routes below take their own paths.
  await page.route("**/api/v1/watchlist/*", route => {
    if (route.request().method() !== "DELETE") return route.fallback();
    const ticker = decodeURIComponent(new URL(route.request().url()).pathname.split("/").at(-1)!);
    current = current.filter(code => code !== ticker);
    return route.fulfill({ json: entries() });
  });
  await page.route("**/api/v1/watchlist/board", route => route.fulfill({ json: {
    as_of: sample.clock, period: "post", updated_at: sample.clock, limit: 500,
    items: current.map(ticker => ITEMS.find(item => item.ticker === ticker)),
  } }));
  await page.route("**/api/v1/watchlist", route => route.fulfill({ json: entries() }));
  await page.route("**/api/v1/watchlist/order", async route => {
    current = route.request().postDataJSON().tickers;
    saved.push(current);
    await route.fulfill({ json: entries() });
  });
  return { saved };
}

test("filter the side panel by sector, remembered, sorted by change too", async ({
  page, text,
}) => {
  await serveList(page);
  await page.goto("/");
  await homeRows(page);
  // Only the sectors among the watched stocks, with counts: most first, "Other" last.
  await expect(pills(page)).toHaveText([
    text("ui.watchlist.rail.sector.all"),
    `${text("ui.sectors.name.information_technology")} 3`,
    `${text("ui.sectors.name.communication_services")} 2`,
    `${text("ui.sectors.name.consumer_discretionary")} 2`,
    `${text("ui.watchlist.rail.sector.other")} 1`,
  ]);
  await expect(pill(page, "all")).toBeChecked();
  await expect(rail(page).getByRole("radiogroup", { name: text("ui.watchlist.rail.sector.label") }))
    .toBeVisible();
  await pill(page, "communication_services").click();
  await expect.poll(() => order(page)).toEqual(["GOOGL", "META"]);
  await expect(pill(page, "communication_services")).toBeChecked();
  await expect(pill(page, "all")).not.toBeChecked();
  // The head still counts every watched stock.
  await expect(rail(page).locator("[data-watchlist-count]")).toHaveText("8");
  await page.reload();
  await expect.poll(() => order(page)).toEqual(["GOOGL", "META"]);
  // By change within the sector, and back.
  await rail(page).locator("[data-rail-sort-change]").click();
  await expect.poll(() => order(page)).toEqual(["META", "GOOGL"]);
  await pill(page, "information_technology").click();
  await expect.poll(() => order(page)).toEqual(["NVDA", "AAPL", "MSFT"]);
  await pill(page, "all").click();
  await expect.poll(() => order(page)).toEqual(
    ["NVDA", "META", "AMZN", "AAPL", "GOOGL", "MSFT", "TSLA", "ZZZQ"]);
  await rail(page).locator("[data-rail-sort-custom]").click();
  await expect.poll(() => order(page)).toEqual(ALL);
  await page.reload();
  await expect(pill(page, "all")).toBeChecked();
});

async function dragBelow(page: Page, from: number, to: number) {
  const handle = rail(page).locator("[data-watch-handle]").nth(from);
  const start = (await handle.boundingBox())!;
  const target = (await rows(page).nth(to).boundingBox())!;
  await page.mouse.move(start.x + start.width / 2, start.y + start.height / 2);
  await page.mouse.down();
  await page.mouse.move(start.x + start.width / 2, start.y + start.height / 2 + 8, { steps: 2 });
  await page.mouse.move(start.x + start.width / 2, target.y + target.height * 0.75, { steps: 8 });
  await page.mouse.up();
  // The drag library stops the click that ends a drag at the document, and lets clicks through
  // again on a later timer; until then a click on a sector does nothing. Waits for that.
  await expect.poll(() => page.evaluate(() => {
    let reached = false;
    const reach = () => { reached = true; };
    document.addEventListener("click", reach);
    document.body.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    document.removeEventListener("click", reach);
    return reached;
  })).toBe(true);
}

test("moving stocks of one sector saves the whole list with the hidden ones in place", async ({
  page,
}) => {
  const { saved } = await serveList(page);
  await page.goto("/");
  await homeRows(page);
  await pill(page, "information_technology").click();
  await expect.poll(() => order(page)).toEqual(["AAPL", "MSFT", "NVDA"]);
  // AAPL dragged below NVDA: the three take the places technology held (1st, 2nd, 6th).
  await dragBelow(page, 0, 2);
  await expect.poll(() => order(page)).toEqual(["MSFT", "NVDA", "AAPL"]);
  const dragged = ["MSFT", "NVDA", "ZZZQ", "GOOGL", "AMZN", "AAPL", "META", "TSLA"];
  expect(saved).toEqual([dragged]);
  // With the keyboard: TSLA moved above AMZN among consumer discretionary.
  await pill(page, "consumer_discretionary").click();
  await expect.poll(() => order(page)).toEqual(["AMZN", "TSLA"]);
  const press = async (key: string) => {
    await page.keyboard.press(key);
    await page.waitForTimeout(200);
  };
  await rail(page).locator('[data-watch-handle="TSLA"]').focus();
  await press("Space");
  await press("ArrowUp");
  await press("Space");
  await expect.poll(() => order(page)).toEqual(["TSLA", "AMZN"]);
  const keyed = ["MSFT", "NVDA", "ZZZQ", "GOOGL", "TSLA", "AAPL", "META", "AMZN"];
  expect(saved).toEqual([dragged, keyed]);
  // Every stock again: the saved whole order.
  await pill(page, "all").click();
  await expect.poll(() => order(page)).toEqual(keyed);
});

test("removing a sector's last stock shows every stock again", async ({ page, text }) => {
  await serveList(page);
  await page.goto("/");
  await homeRows(page);
  await pill(page, "other").click();
  await expect.poll(() => order(page)).toEqual(["ZZZQ"]);
  await page.evaluate(() => window.dispatchEvent(
    new CustomEvent("iirp:open-settings", { detail: "watchlist" })));
  await page.getByRole("button", {
    name: text("ui.watchlist.settings.remove").replace("{{ticker}}", "ZZZQ"),
  }).click();
  await page.keyboard.press("Escape");
  await expect.poll(() => order(page)).toEqual(ALL.filter(ticker => ticker !== "ZZZQ"));
  await expect(pill(page, "all")).toBeChecked();
  await expect(pills(page)).toHaveCount(4);
  await page.reload();
  await expect(pill(page, "all")).toBeChecked();
});

for (const width of [1440, 1366]) {
  test(`the sector filters fit the side panel at ${width}`, async ({ page }) => {
    await serveList(page);
    await page.setViewportSize({ width, height: 800 });
    await page.goto("/");
    await homeRows(page);
    // Measured once the page's font has loaded and two frames have passed: the pills widen
    // with the font, and the chosen one is scrolled back into view when the next frame is drawn.
    const fits = () => page.evaluate(async () => {
      await document.fonts.ready;
      await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
      const panel = document.querySelector("[data-watchlist-rail]")!.getBoundingClientRect();
      const row = document.querySelector<HTMLElement>("[data-rail-sectors]")!;
      const box = row.getBoundingClientRect();
      const chosen = row.querySelector('[aria-checked="true"]')!.getBoundingClientRect();
      const buttons = [...row.querySelectorAll<HTMLElement>("[role=radio]")];
      return {
        // The row stays inside the panel and scrolls sideways when the pills are wider.
        inside: box.left >= panel.left && box.right <= panel.right + 1,
        panel: Math.round(panel.width),
        page: document.documentElement.scrollWidth <= window.innerWidth,
        // No pill is squeezed or cut, and the chosen one is in view.
        whole: buttons.every(button => button.scrollWidth <= button.clientWidth + 1
          && button.offsetHeight <= 32),
        seen: chosen.left >= box.left && chosen.right <= box.right + 1,
      };
    });
    expect(await fits()).toEqual({ inside: true, panel: 240, page: true, whole: true, seen: true });
    // The last pill chosen is scrolled into view, and stays chosen after a reload.
    await pill(page, "other").click();
    await expect.poll(() => order(page)).toEqual(["ZZZQ"]);
    expect(await fits()).toEqual({ inside: true, panel: 240, page: true, whole: true, seen: true });
    await page.reload();
    await expect.poll(() => order(page)).toEqual(["ZZZQ"]);
    expect(await fits()).toEqual({ inside: true, panel: 240, page: true, whole: true, seen: true });
    await translated(page);
  });
}
