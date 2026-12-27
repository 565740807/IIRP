import type { Page } from "@playwright/test";
import { test, expect, sample, translated, homeRows, rail } from "./fixtures";

const rows = (page: Page) => rail(page).locator("[data-watch-row]");
const order = (page: Page) => rows(page).evaluateAll(links =>
  links.map(link => link.getAttribute("data-watch-row")));
const removeButton = (page: Page, ticker: string) =>
  rail(page).locator(`[data-watch-remove="${ticker}"]`);
const msg = (code: string, params: Record<string, unknown> = {}) =>
  JSON.stringify({ code, params });

const MOVE = { kind: "move", at: sample.clock, anchor: "chart", text: msg("watchlist.mark.move", {
  session: msg("watchlist.mark.session.post"), change: "-5.58", threshold: "5" }) };

function boardItem(ticker: string, name: string | null, change: string | null,
  { issuer = null, marks = [] }: { issuer?: string | null; marks?: unknown[] } = {}) {
  return { ticker, name, issuer_id: issuer, added_at: sample.clock, quiet: false, quote: {
    price: change === null ? null : "1012.5", currency: "USD", change, session: "close",
    end_date: "2026-10-09", as_of: null, delayed: false, fetched_at: sample.clock,
  }, sector: { id: "other", name_key: "ui.watchlist.rail.sector.other" }, marks };
}

// GEME is a mistyped code: no company, no name and no price.
const ITEMS = [
  boardItem("AAPL", "Apple Inc.", "0.0042"),
  boardItem("GEME", null, null),
  boardItem("DEMO", "Demo Corporation Holdings International Group", "-0.0125",
    { issuer: "0000000123", marks: [MOVE] }),
  boardItem("NVDA", "NVIDIA", "0.0310"),
];
const ALL = ITEMS.map(item => item.ticker);

/**
 * The panel and the list read this watchlist (in place of the shared database's): removing,
 * adding (at the end, as the server does) and saving an order change it. ``refuse`` answers
 * every removal with 503 database_unavailable after ``hold`` settles.
 */
async function serveList(page: Page, { refuse, hold }: {
  refuse?: boolean; hold?: Promise<void>;
} = {}) {
  let current = [...ALL];
  const calls = { removed: [] as string[], added: [] as string[], saved: [] as string[][] };
  const entries = () => ({ items: current.map(ticker => ({ ticker, name: null, issuer_id: null,
    local: true, added_at: sample.clock })), limit: 500, acknowledged_at: null });
  await page.route("**/api/v1/*/marks?**", route => route.fulfill({ json: { items: {} } }));
  await page.route("**/api/v1/watchlist", route => {
    if (route.request().method() === "POST") {
      const ticker = route.request().postDataJSON().ticker;
      calls.added.push(ticker);
      current = [...current, ticker];
    }
    return route.fulfill({ json: entries() });
  });
  await page.route("**/api/v1/watchlist/*", async route => {
    const request = route.request();
    const last = new URL(request.url()).pathname.split("/").at(-1)!;
    if (last === "board") return route.fulfill({ json: {
      as_of: sample.clock, period: "post", updated_at: sample.clock, limit: 500,
      items: current.map(ticker => ITEMS.find(item => item.ticker === ticker)),
    } });
    if (last === "order") {
      calls.saved.push(request.postDataJSON().tickers);
      current = request.postDataJSON().tickers;
      return route.fulfill({ json: entries() });
    }
    if (request.method() !== "DELETE") return route.fallback();
    calls.removed.push(last);
    await hold;
    if (refuse) return route.fulfill({ status: 503, json: { detail: {
      code: "http.database_unavailable", params: {} } } });
    current = current.filter(ticker => ticker !== last);
    return route.fulfill({ json: entries() });
  });
  return { calls, server: () => current };
}

/** The home page with the panel's final rows: they are new elements once dragging loads. */
async function railRows(page: Page) {
  await homeRows(page);
  await expect(rail(page).locator("[data-watch-handle]").first()).toBeAttached();
}

test("remove a watched stock from the side panel; undo puts it back in its place", async ({
  page, text,
}) => {
  const { calls, server } = await serveList(page);
  await page.goto("/");
  await railRows(page);
  const button = removeButton(page, "DEMO");
  await expect(button).toHaveCSS("opacity", "0");
  await rows(page).nth(2).hover();
  await expect(button).toHaveCSS("opacity", "1");
  await expect(button).toHaveAccessibleName(
    text("ui.watchlist.rail.remove").replace("{{ticker}}", "DEMO"));
  await button.click();
  await expect.poll(() => order(page)).toEqual(["AAPL", "GEME", "NVDA"]);
  await expect(page).toHaveURL(/\/$/);
  expect(calls.removed).toEqual(["DEMO"]);
  await expect.poll(server).toEqual(["AAPL", "GEME", "NVDA"]);
  const notice = rail(page).locator("[data-watchlist-removed]");
  await expect(notice)
    .toContainText(text("ui.watchlist.rail.removed").replace("{{ticker}}", "DEMO"));
  // Undo adds it again (at the end) and saves the order it had.
  await notice.locator("[data-watchlist-undo]").click();
  await expect(notice).toHaveCount(0);
  await expect.poll(() => calls.saved).toEqual([ALL]);
  expect(calls.added).toEqual(["DEMO"]);
  await expect.poll(() => order(page)).toEqual(ALL);
  await page.reload();
  await railRows(page);
  await expect.poll(() => order(page)).toEqual(ALL);
});

test("a code without a company is removed, and the undo line leaves after a few seconds", async ({
  page,
}) => {
  const { server } = await serveList(page);
  await page.goto("/");
  await railRows(page);
  await expect(rows(page).nth(1)).toHaveAttribute("href", "/market/GEME");
  await rows(page).nth(1).hover();
  await removeButton(page, "GEME").click();
  await expect.poll(() => order(page)).toEqual(["AAPL", "DEMO", "NVDA"]);
  const notice = rail(page).locator("[data-watchlist-removed]");
  await expect(notice).toBeVisible();
  await expect(notice).toHaveCount(0, { timeout: 10_000 });
  expect(server()).toEqual(["AAPL", "DEMO", "NVDA"]);
  await page.reload();
  await railRows(page);
  await expect.poll(() => order(page)).toEqual(["AAPL", "DEMO", "NVDA"]);
});

test("pressing remove neither opens the stock nor starts a move", async ({ page }) => {
  const { calls } = await serveList(page);
  await page.goto("/");
  await railRows(page);
  await expect(rail(page).locator("a [data-watch-remove], [data-watch-remove] a")).toHaveCount(0);
  await rows(page).first().hover();
  const box = (await removeButton(page, "AAPL").boundingBox())!;
  // Held and moved past the drag's 4px start: nothing is picked up.
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height + 6, { steps: 4 });
  await expect(rail(page).locator("[data-dragging]")).toHaveCount(0);
  await page.mouse.up();
  await rows(page).first().hover();
  await removeButton(page, "AAPL").click();
  await expect.poll(() => order(page)).toEqual(["GEME", "DEMO", "NVDA"]);
  await page.waitForTimeout(300);
  await expect(page).toHaveURL(/\/$/);
  expect(calls.saved).toEqual([]);
});

test("remove with the keyboard: Tab from the row to its remove button, Enter", async ({
  page, text,
}) => {
  await serveList(page);
  await page.goto("/");
  await railRows(page);
  await rows(page).first().focus();
  await page.keyboard.press("Tab");
  const button = removeButton(page, "AAPL");
  await expect(button).toBeFocused();
  await expect(button).toHaveCSS("opacity", "1");
  await page.keyboard.press("Enter");
  await expect.poll(() => order(page)).toEqual(["GEME", "DEMO", "NVDA"]);
  await expect(page).toHaveURL(/\/$/);
  // The focus moves on to the next row, not to the page.
  await expect(rows(page).first()).toBeFocused();
  // The undo line is reached with the keyboard too.
  const undo = rail(page).locator("[data-watchlist-undo]");
  await expect(undo).toHaveText(text("ui.watchlist.rail.undo"));
  await undo.focus();
  await page.keyboard.press("Enter");
  await expect.poll(() => order(page)).toEqual(ALL);
});

test.describe("a refused removal", () => {
  test.use({ expectedApiFailures: [{ path: "/api/v1/watchlist/NVDA", status: 503 }] });

  test("a refused removal brings the row back and says why", async ({ page, text }) => {
    let release = () => {};
    const { calls } = await serveList(page, { refuse: true,
      hold: new Promise<void>(resolve => { release = resolve; }) });
    await page.goto("/");
    await railRows(page);
    await rows(page).nth(3).hover();
    await removeButton(page, "NVDA").click();
    // Gone at once, while the server has not answered.
    await expect.poll(() => order(page)).toEqual(["AAPL", "GEME", "DEMO"]);
    await expect.poll(() => calls.removed).toEqual(["NVDA"]);
    release();
    await expect.poll(() => order(page)).toEqual(ALL);
    const alert = rail(page).locator("[data-watchlist-remove-error]");
    await expect(alert).toContainText(text("ui.watchlist.rail.remove_failed")
      .replace("{{ticker}}", "NVDA").split("{{")[0].trim());
    await expect(alert).toContainText(text("http.database_unavailable"));
    await expect(rail(page).locator("[data-watchlist-removed]")).toHaveCount(0);
  });
});

/** Where the remove button sits against the row's code, price, change and marks. */
const layout = (page: Page, ticker: string) => page.evaluate(async code => {
  await document.fonts.ready;
  const panel = document.querySelector("[data-watchlist-rail]")!.getBoundingClientRect();
  const button = document.querySelector(`[data-watch-remove="${code}"]`)!
    .getBoundingClientRect();
  const link = document.querySelector(`[data-watch-row="${code}"]`)!;
  const parts = [...link.querySelectorAll("[data-watch-code], [data-watch-price], [data-watch-change]")]
    .concat([...document.querySelectorAll(`[data-watch-marks="${code}"] [data-watch-mark]`)])
    .map(part => part.getBoundingClientRect());
  const handle = document.querySelector(`[data-watch-handle="${code}"]`)!.getBoundingClientRect();
  const apart = (a: DOMRect, b: DOMRect) => a.right <= b.left || b.right <= a.left
    || a.bottom <= b.top || b.bottom <= a.top;
  return {
    clear: parts.every(part => apart(button, part)) && apart(button, handle),
    inside: button.left >= panel.left && button.right <= panel.right,
    target: button.width >= 24 && button.height >= 22,
  };
}, ticker);

test("the remove button and the undo line fit the side panel", async ({ page, text }) => {
  await serveList(page);
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("/");
  await railRows(page);
  // A one-line name and a long one that wraps.
  await rows(page).first().hover();
  expect(await layout(page, "AAPL")).toMatchObject({ clear: true, inside: true, target: true });
  await rows(page).nth(2).hover();
  expect(await layout(page, "DEMO")).toMatchObject({ clear: true, inside: true, target: true });
  await page.screenshot({ path: test.info().outputPath("hover.png") });
  await rows(page).nth(3).hover();
  await removeButton(page, "NVDA").click();
  const notice = rail(page).locator("[data-watchlist-removed]");
  await expect(notice).toContainText(text("ui.watchlist.rail.undo"));
  // One line: the text on one text line beside the undo button, nothing cut.
  expect(await notice.evaluate(line => {
    const undo = line.querySelector("[data-watchlist-undo]")!.getBoundingClientRect();
    const said = line.querySelector("span")!;
    const box = said.getBoundingClientRect();
    return { line: said.getClientRects().length === 1 && box.height <= 20
      && box.top < undo.bottom && undo.top < box.bottom,
      cut: line.scrollWidth > line.clientWidth + 1 || said.scrollWidth > said.clientWidth + 1,
      undo: undo.height <= 24 };
  })).toEqual({ line: true, cut: false, undo: true });
  await page.screenshot({ path: test.info().outputPath("undo.png") });
  await translated(page);
});

test.describe("on a touch screen", () => {
  // No hover there: the handles and the remove buttons show while the list is being edited.
  test.use({ hasTouch: true, isMobile: true });

  test("on a touch screen rows are moved and removed after Edit", async ({ page, text }) => {
    await serveList(page);
    await page.setViewportSize({ width: 1180, height: 820 });
    await page.goto("/");
    await homeRows(page);
    await page.locator("[data-rail-toggle=bar]").tap();
    await expect(rows(page)).toHaveCount(ALL.length);
    await expect(removeButton(page, "DEMO")).toBeHidden();
    const edit = rail(page).locator("[data-watchlist-edit]");
    await expect(edit).toHaveAccessibleName(text("ui.watchlist.rail.edit"));
    await edit.tap();
    await expect(edit).toHaveAccessibleName(text("ui.watchlist.rail.edit_done"));
    // Finger-sized, and over nothing of the row.
    await expect.poll(() => rail(page).evaluate(panel => [...panel.querySelectorAll("li")].flatMap(item => {
      const row = item.querySelector("[data-watch-row]")!;
      const parts = [...row.querySelectorAll("[data-watch-name], [data-watch-code], [data-watch-price], [data-watch-change]")]
        .map(part => part.getBoundingClientRect());
      return [...item.querySelectorAll("[data-watch-handle], [data-watch-remove]")].flatMap(button => {
        const box = button.getBoundingClientRect();
        const over = parts.some(part => box.left < part.right - 0.5 && part.left < box.right - 0.5
          && box.top < part.bottom && part.top < box.bottom);
        return box.width < 44 || box.height < 44 || over ? [button.getAttribute("aria-label")] : [];
      });
    })), { timeout: 5_000 }).toEqual([]);
    await page.screenshot({ path: test.info().outputPath("touch.png") });
    await removeButton(page, "DEMO").tap();
    await expect.poll(() => order(page)).toEqual(["AAPL", "GEME", "NVDA"]);
    await expect(page).toHaveURL(/\/$/);
    await edit.tap();
    await expect(removeButton(page, "AAPL")).toBeHidden();
  });
});
