import type { Page } from "@playwright/test";
import {
  test, expect, sample, translated, homeRows, homeRowsShown, openPaused, rail,
} from "./fixtures";

const rows = (page: Page) => rail(page).locator("[data-watch-row]");
const order = (page: Page) => rows(page).evaluateAll(links =>
  links.map(link => link.getAttribute("data-watch-row")));

function boardItem(ticker: string, name: string, change: string | null) {
  return { ticker, name, issuer_id: null, added_at: sample.clock, quiet: false, quote: {
    price: change === null ? null : "101.5", currency: "USD", change, session: "close",
    end_date: "2026-10-09", as_of: null, delayed: false, fetched_at: sample.clock,
  }, sector: { id: "other", name_key: "ui.watchlist.rail.sector.other" }, marks: [] };
}

const ITEMS = [
  boardItem("AAPL", "Apple Inc.", "0.0042"),
  boardItem("MSFT", "Microsoft", "-0.0125"),
  boardItem("NOQT", "No Quote Corp", null),
  boardItem("NVDA", "NVIDIA", "0.0310"),
];

/**
 * The panel and the list read this order (in place of the shared database's) and a saved
 * order changes it. ``refuse`` answers the first save with 409 order_unknown for a code
 * that was removed elsewhere meanwhile (it leaves the list then); ``hold`` keeps every
 * save waiting until it settles. ``reads`` counts the board reads.
 */
async function serveList(page: Page, { refuse, hold }: {
  refuse?: string; hold?: Promise<void>;
} = {}) {
  let current = ITEMS.map(item => item.ticker);
  const saved: string[][] = [];
  const reads = { board: 0 };
  const entries = () => current.map(ticker => ({ ticker, name: null, issuer_id: null, local: true,
    added_at: sample.clock }));
  await page.route("**/api/v1/watchlist/board", route => {
    reads.board += 1;
    return route.fulfill({ json: {
      as_of: sample.clock, period: "post", updated_at: sample.clock, limit: 500,
      items: current.map(ticker => ITEMS.find(item => item.ticker === ticker)),
    } });
  });
  await page.route("**/api/v1/watchlist", route =>
    route.fulfill({ json: { items: entries(), limit: 500, acknowledged_at: null } }));
  await page.route("**/api/v1/watchlist/order", async route => {
    const tickers = route.request().postDataJSON().tickers;
    saved.push(tickers);
    if (refuse && saved.length === 1) {
      current = current.filter(ticker => ticker !== refuse);
      return route.fulfill({ status: 409, json: { detail: {
        code: "watchlist.order_unknown", params: { codes: refuse } } } });
    }
    await hold;
    current = tickers;
    await route.fulfill({ json: { items: entries(), limit: 500, acknowledged_at: null } });
  });
  return { saved, reads };
}

async function dragBelow(page: Page, from: number, to: number) {
  const handle = rail(page).locator("[data-watch-handle]").nth(from);
  const start = (await handle.boundingBox())!;
  const target = (await rows(page).nth(to).boundingBox())!;
  await page.mouse.move(start.x + start.width / 2, start.y + start.height / 2);
  await page.mouse.down();
  await page.mouse.move(start.x + start.width / 2, start.y + start.height / 2 + 8, { steps: 2 });
  await page.mouse.move(start.x + start.width / 2, target.y + target.height * 0.75, { steps: 8 });
  await page.mouse.up();
}

test("drag a watched stock into place with the mouse; settings list the same order", async ({
  page,
}) => {
  const { saved } = await serveList(page);
  await page.goto("/");
  await homeRows(page);
  await expect(rows(page)).toHaveCount(4);
  await dragBelow(page, 0, 2);
  const moved = ["MSFT", "NOQT", "AAPL", "NVDA"];
  await expect.poll(() => order(page)).toEqual(moved);
  expect(saved).toEqual([moved]);
  // The handle is its own button beside the link: the row still opens the stock.
  await expect(rail(page).locator("a [data-watch-handle], [data-watch-handle] a")).toHaveCount(0);
  await expect(rows(page).first()).toHaveAttribute("href", "/market/MSFT");
  // Read again later: the saved order stays.
  await page.reload();
  await expect.poll(() => order(page)).toEqual(moved);
  await page.evaluate(() => window.dispatchEvent(
    new CustomEvent("iirp:open-settings", { detail: "watchlist" })));
  await expect.poll(() => page.locator("[data-watchlist-table] tbody tr td:first-child")
    .allInnerTexts()).toEqual(moved);
});

test("move a watched stock with the keyboard, read out at every step", async ({ page, text }) => {
  const { saved } = await serveList(page);
  await page.goto("/");
  await homeRows(page);
  const handle = rail(page).locator('[data-watch-handle="AAPL"]');
  await expect(handle).toHaveAccessibleName(text("ui.watchlist.rail.drag.handle")
    .replace("{{ticker}}", "AAPL"));
  await expect(handle).toHaveAccessibleDescription(text("ui.watchlist.rail.drag.instructions"));
  const spoken = page.locator('[id^="DndLiveRegion"]');
  // dnd-kit listens for the arrows once the pick-up has been handled; a pause after each
  // key keeps the steps apart, as a person's are.
  const press = async (key: string) => {
    await page.keyboard.press(key);
    await page.waitForTimeout(200);
  };
  // Escape puts it back where it was and saves nothing.
  await handle.focus();
  await press("Space");
  // Picking up is read out, and not replaced at once by "at position 1".
  const picked = text("ui.watchlist.rail.drag.start").replace("{{ticker}}", "AAPL")
    .replace("{{position}}", "1").replace("{{total}}", "4");
  await expect(spoken).toContainText(picked);
  await page.waitForTimeout(300);
  await expect(spoken).toContainText(picked);
  await press("ArrowDown");
  await press("Escape");
  await expect(spoken).toContainText(text("ui.watchlist.rail.drag.cancel").split("{{")[0]);
  await expect.poll(() => order(page)).toEqual(["AAPL", "MSFT", "NOQT", "NVDA"]);
  expect(saved).toEqual([]);
  // Space picks it up, the arrows move it, Space drops it.
  await handle.focus();
  await press("Space");
  await press("ArrowDown");
  await press("ArrowDown");
  await press("Space");
  const moved = ["MSFT", "NOQT", "AAPL", "NVDA"];
  await expect.poll(() => order(page)).toEqual(moved);
  expect(saved).toEqual([moved]);
  await expect(spoken).toContainText("3");
  await expect(handle).toBeFocused();
});

test.describe("a refused order", () => {
  test.use({ expectedApiFailures: [{ path: "/api/v1/watchlist/order", status: 409 }] });

  test("a refused order puts the list back, reads it again and says why", async ({
    page, text,
  }) => {
    // NVDA was removed in another browser after this page read the list.
    const { saved } = await serveList(page, { refuse: "NVDA" });
    await page.goto("/");
    await homeRows(page);
    await dragBelow(page, 0, 2);
    await expect.poll(() => saved.length).toBe(1);
    await expect.poll(() => order(page)).toEqual(["AAPL", "MSFT", "NOQT"]);
    const alert = rail(page).locator("[data-watchlist-order-error]");
    await expect(alert).toContainText(text("ui.watchlist.rail.order_failed").split("{{")[0].trim());
    await expect(alert).toContainText(text("watchlist.order_unknown").replace("{{codes}}", "NVDA"));
    // The settings list was read again too, and dragging once more is saved.
    await page.evaluate(() => window.dispatchEvent(
      new CustomEvent("iirp:open-settings", { detail: "watchlist" })));
    await expect.poll(() => page.locator("[data-watchlist-table] tbody tr td:first-child")
      .allInnerTexts()).toEqual(["AAPL", "MSFT", "NOQT"]);
    await page.keyboard.press("Escape");
    await dragBelow(page, 0, 1);
    await expect.poll(() => order(page)).toEqual(["MSFT", "AAPL", "NOQT"]);
    expect(saved.at(-1)).toEqual(["MSFT", "AAPL", "NOQT"]);
    await expect(alert).toHaveCount(0);
  });
});

test("a slow save keeps the new order while the board is read again", async ({ page }) => {
  let release = () => {};
  const { saved, reads } = await serveList(page, {
    hold: new Promise<void>(resolve => { release = resolve; }),
  });
  await page.goto("/");
  await homeRows(page);
  await expect(rows(page)).toHaveCount(4);
  await dragBelow(page, 0, 2);
  const moved = ["MSFT", "NOQT", "AAPL", "NVDA"];
  await expect.poll(() => saved).toEqual([moved]);
  // The board is read again (every 10 seconds after hours) while the save waits; that read
  // still carries the old order, and the rows keep the new one.
  const before = reads.board;
  await expect.poll(() => reads.board, { timeout: 15_000 }).toBeGreaterThan(before);
  for (let check = 0; check < 5; check += 1) {
    expect(await order(page)).toEqual(moved);
    await page.waitForTimeout(100);
  }
  release();
  await expect.poll(() => reads.board).toBeGreaterThan(before + 1);
  expect(await order(page)).toEqual(moved);
});

test("sort by today's change, remembered; no dragging while sorted", async ({ page, text }) => {
  const { saved } = await serveList(page);
  await page.goto("/");
  await homeRows(page);
  const change = rail(page).locator("[data-rail-sort-change]");
  await expect(change).toHaveAttribute("aria-pressed", "false");
  await change.click();
  // The board's numbers, highest first; the stock without a price last.
  await expect.poll(() => order(page)).toEqual(["NVDA", "AAPL", "MSFT", "NOQT"]);
  await expect(change).toHaveAttribute("aria-pressed", "true");
  await expect(rail(page).locator("[data-watch-handle]")).toHaveCount(0);
  const custom = rail(page).locator("[data-rail-sort-custom]");
  await expect(custom).toHaveText(text("ui.watchlist.rail.sort.custom"));
  await custom.focus();
  await expect(page.getByRole("tooltip")).toContainText(text("ui.watchlist.rail.sort.custom_tip"));
  await page.reload();
  await expect.poll(() => order(page)).toEqual(["NVDA", "AAPL", "MSFT", "NOQT"]);
  await expect(rail(page).locator("[data-watch-handle]")).toHaveCount(0);
  // Back to the reader's own order, which can be dragged again.
  await rail(page).locator("[data-rail-sort-custom]").click();
  await expect.poll(() => order(page)).toEqual(["AAPL", "MSFT", "NOQT", "NVDA"]);
  await expect(rail(page).locator("[data-watch-handle]")).toHaveCount(4);
  await page.reload();
  await expect(rail(page).locator("[data-rail-sort-change]"))
    .toHaveAttribute("aria-pressed", "false");
  expect(saved).toEqual([]);
});

test("sorted by change, every row asks for quotes in the one request per refresh point", async ({
  page,
}) => {
  // More watched stocks than the panel shows at once.
  const many = Array.from({ length: 49 }, (_, index) =>
    boardItem(`S${String(index).padStart(2, "0")}`, `Stock ${index}`, null));
  const codes = many.map(item => item.ticker);
  await page.route("**/api/v1/watchlist/board", route => route.fulfill({ json: {
    as_of: sample.clock, period: "post", updated_at: sample.clock, limit: 500, items: many,
  } }));
  const posts: string[][] = [];
  // Accepted without queuing a fetch, so the shared database is not touched.
  await page.route("**/api/v1/insider/quotes", async route => {
    posts.push(route.request().postDataJSON().symbols);
    await route.fulfill({ status: 202, json: { requested: [] } });
  });
  await openPaused(page, "/", async () => await homeRowsShown(page)
    && await rows(page).count() === 49);
  await page.clock.runFor(2_000);
  // In list order only the rows in view ask.
  await expect.poll(() => posts.length).toBe(1);
  const asked = codes.filter(code => posts[0].includes(code));
  expect(asked.length).toBeGreaterThan(0);
  expect(asked.length).toBeLessThan(codes.length);
  await rail(page).locator("[data-rail-sort-change]").click();
  await page.clock.runFor(2_000);
  // Sorted by change, the rows out of view are asked for too: one more request with all.
  await expect.poll(() => posts.length).toBe(2);
  expect(posts[1]).toEqual(expect.arrayContaining(codes));
  for (let second = 0; second < 30; second += 3) {
    await page.clock.runFor(3_000);
    await page.waitForTimeout(20);
  }
  await page.clock.runFor(200);
  // The next refresh point sends one request, again with every code.
  await expect.poll(() => posts.length).toBe(3);
  expect(posts[2]).toEqual(expect.arrayContaining(codes));
});

test("the side panel's sort controls fit at 1366", async ({ page }) => {
  await serveList(page);
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("/");
  await homeRows(page);
  const fits = () => page.evaluate(() => {
    const panel = document.querySelector("[data-watchlist-rail]")!;
    const cut = [...panel.querySelectorAll("button, a span")].filter(element =>
      !element.querySelector("span") && element.scrollWidth > element.clientWidth + 1
      && !element.hasAttribute("title"));
    // The handle stays left of the row's text, and its target is at least 24px square.
    const handle = panel.querySelector("[data-watch-handle]")?.getBoundingClientRect();
    const name = panel.querySelector("[data-watch-name]")?.getBoundingClientRect();
    return { cut: cut.map(element => element.textContent), page:
      document.documentElement.scrollWidth <= window.innerWidth,
      apart: !handle || !name || handle.right <= name.left + 2,
      target: !handle || (handle.width >= 24 && handle.height >= 24) };
  });
  expect(await fits()).toEqual({ cut: [], page: true, apart: true, target: true });
  await rail(page).locator("[data-rail-sort-change]").click();
  await expect(rail(page).locator("[data-rail-sort-custom]")).toBeVisible();
  expect(await fits()).toEqual({ cut: [], page: true, apart: true, target: true });
  await translated(page);
});
