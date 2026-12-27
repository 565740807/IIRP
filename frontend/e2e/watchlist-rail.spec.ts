import type { Page } from "@playwright/test";
import {
  test, expect, sample, translated, homeRows, homeRowsShown, openPaused, rail,
} from "./fixtures";


function boardItem(ticker: string, name: string | null, issuer: string | null,
  change: string | null, quiet = false) {
  return { ticker, name, issuer_id: issuer, added_at: sample.clock, quiet, quote: {
    price: change === null ? null : "101.5", currency: "USD", change, session: "close",
    end_date: "2026-10-09", as_of: null, delayed: false, fetched_at: sample.clock,
  }, sector: { id: "other", name_key: "ui.watchlist.rail.sector.other" }, marks: [] };
}

/**
 * The panel reads this list (in this order) instead of the shared database's; optional
 * features add no marks of their own.
 */
async function serveBoard(page: Page, items: ReturnType<typeof boardItem>[],
  updated = sample.clock) {
  await page.route("**/api/v1/*/marks?**", route => route.fulfill({ json: { items: {} } }));
  await page.route("**/api/v1/watchlist/board", route => route.fulfill({ json: {
    as_of: sample.clock, period: "post", updated_at: updated, limit: 500, items,
  } }));
}

test("the side panel lists watched stocks in order and opens one", async ({ page, text }) => {
  await serveBoard(page, [
    boardItem("SAMP", "SAMPLE INDUSTRIES", null, "-0.0125"),
    boardItem("DEMO", "Demo Corp", "0000000123", "0.0231"),
    boardItem("ZZZQ", null, null, null, true),
  ]);
  await page.goto("/");
  await homeRows(page);
  const rows = rail(page).locator("[data-watch-row]");
  // The server's order, not sorted by code or change.
  await expect(rows).toHaveCount(3);
  expect(await rows.evaluateAll(links => links.map(link => link.getAttribute("data-watch-row"))))
    .toEqual(["SAMP", "DEMO", "ZZZQ"]);
  await expect(rows.nth(0)).toContainText("Sample Industries");
  await expect(rows.nth(0)).toContainText("−1.25%");
  await expect(rows.nth(1)).toContainText("+2.31%");
  await expect(rows.nth(1).locator(".text-up")).toHaveCount(1);
  await expect(rows.nth(2)).toContainText(text("ui.watchlist.rail.no_name"));
  await expect(rail(page).getByRole("list").getByRole("listitem")).toHaveCount(3);
  // The stopped note also reaches the keyboard: it shows when the row has focus.
  await rows.nth(2).focus();
  await expect(page.getByRole("tooltip")).toContainText(text("ui.watchlist.rail.quiet_tip"));
  const footer = rail(page).locator("[data-watchlist-footer]");
  await expect(footer).toContainText(text("ui.watchlist.rail.period.post"));
  // Updated today: the time alone.
  await expect(footer).not.toContainText(/Oct|Sep/);
  await rows.nth(1).click();
  await expect(page).toHaveURL(/\/companies\/0000000123$/);
  await expect(rows.nth(1)).toHaveAttribute("aria-current", "page");
  await expect(rail(page).locator('[aria-current="page"]')).toHaveCount(1);
  // Without a company, the code opens its market page, as search links it.
  await expect(rows.nth(0)).toHaveAttribute("href", "/market/SAMP");

  // Updated on an earlier day: the date too.
  const earlier = new Date(Date.parse(sample.clock) - 86_400_000);
  await page.unroute("**/api/v1/watchlist/board");
  await serveBoard(page, [boardItem("DEMO", "Demo Corp", "0000000123", "0.0231")],
    earlier.toISOString());
  await page.goto("/");
  await expect(footer).toContainText(new Intl.DateTimeFormat("en-US",
    { month: "short", day: "numeric", timeZone: "America/New_York" }).format(earlier));

  await page.unroute("**/api/v1/watchlist/board");
  await serveBoard(page, []);
  await page.goto("/");
  const empty = rail(page).locator("[data-watchlist-empty]");
  await expect(empty).toContainText(text("ui.watchlist.rail.empty_title"));
  await expect(empty).toContainText(text("ui.watchlist.rail.empty_prices"));
  await expect(empty.getByLabel(text("ui.watchlist.rail.add_label"))).toBeVisible();
  await translated(page);
});

test("a watched fund without a company page opens its market page", async ({ page }) => {
  // IDXD has no company but daily prices kept long-term and a saved stock quote, like QQQ.
  await serveBoard(page, [
    boardItem("IDXD", "SYNTHETIC IDXD", null, "0.0040"),
    boardItem("DEMO", "Demo Corp", "0000000123", "0.0231"),
  ]);
  await page.goto("/");
  await homeRows(page);
  const rows = rail(page).locator("[data-watch-row]");
  await expect(rows.nth(0)).toHaveAttribute("href", "/market/IDXD");
  await expect(rows.nth(1)).toHaveAttribute("href", "/companies/0000000123");
  await rows.nth(0).click();
  await expect(page).toHaveURL(/\/market\/IDXD$/);
  await expect(rows.nth(0)).toHaveAttribute("aria-current", "page");
  const head = page.locator("main section").first();
  await expect(head).toContainText("IDXD");
  await expect(head.locator("[data-market-value]")).toHaveText(/\d/);
  await expect(head.locator("[data-watch-star=IDXD]")).toBeVisible();
  await expect(page.locator("main canvas:visible").first()).toBeVisible();
  await rows.nth(1).click();
  await expect(page).toHaveURL(/\/companies\/0000000123$/);
});

test.describe("adding", () => {
  // The code that is not a stock code goes to the server, which refuses it.
  test.use({ expectedApiFailures: [{ path: "/api/v1/watchlist", status: 422 }] });

test("add one code with Enter or paste several", async ({ page, text }) => {
  const list = { items: [], limit: 500, acknowledged_at: null };
  const watched = { ...list, items: [{ ticker: "DEMO", name: "Demo Corp",
    issuer_id: "0000000123", local: true, added_at: sample.clock }] };
  const sent: unknown[] = [];
  // Shared fixtures stay as they are: the server's answers are stand-ins.
  await page.route("**/api/v1/watchlist", async route => {
    if (route.request().method() !== "POST") return route.fulfill({ json: watched });
    const body = route.request().postDataJSON();
    if (body.ticker === "$$$") return route.fallback();
    sent.push(body);
    await route.fulfill({ json: list });
  });
  await page.route("**/api/v1/watchlist/import", async route => {
    sent.push(route.request().postDataJSON());
    await route.fulfill({ json: { ...list, added: ["AAPL", "MSFT"], existing: ["DEMO"],
      invalid: [], over_limit: [] } });
  });
  await page.goto("/");
  await homeRows(page);
  const open = rail(page).locator("[data-watchlist-add-open]");
  await open.click();
  const box = page.getByLabel(text("ui.watchlist.rail.add_label"));
  await expect(box).toBeFocused();
  // Already watched: the box stays open and says so.
  await box.fill("demo");
  await box.press("Enter");
  await expect(page.locator("[data-import-result]"))
    .toContainText(text("ui.watchlist.settings.import_existing"));
  await expect(box).toBeVisible();
  // Not a stock code: the error names the code as typed.
  await box.fill("$$$");
  await box.press("Enter");
  await expect(page.getByRole("alert")).toContainText("$$$");
  expect(sent).toEqual([]);
  await box.fill("nvda");
  await box.press("Enter");
  await expect.poll(() => sent).toEqual([{ ticker: "NVDA" }]);
  // One code added: the box closes.
  await expect(box).toBeHidden();
  await open.click();
  // Shift+Enter starts a new line; Enter imports the list.
  await box.fill("AAPL, MSFT");
  await box.press("Shift+Enter");
  await box.pressSequentially("DEMO");
  await expect(box).toHaveValue("AAPL, MSFT\nDEMO");
  await box.press("Enter");
  await expect.poll(() => sent.length).toBe(2);
  expect(sent[1]).toEqual({ text: "AAPL, MSFT\nDEMO" });
  // A pasted list shows what happened to each code and stays open.
  await expect(page.locator("[data-import-result]")).toContainText("AAPL, MSFT");
  await expect(box).toHaveValue("");
  await translated(page);
});
});

test("the side panel and the page share one quote request per refresh point", async ({
  page,
}) => {
  const posts: string[][] = [];
  // Accepted without queuing a fetch, so the shared database is not touched.
  await page.route("**/api/v1/insider/quotes", async route => {
    posts.push(route.request().postDataJSON().symbols);
    await route.fulfill({ status: 202, json: { requested: [] } });
  });
  const rows = rail(page).locator("[data-watch-row]");
  await openPaused(page, "/", async () => await homeRowsShown(page)
    && await rows.first().isVisible());
  const watched = await rows.evaluateAll(links =>
    links.map(link => link.getAttribute("data-watch-row")));
  const card = await page.locator("main [data-quote-symbol]:not([data-quote-symbol=''])").first()
    .getAttribute("data-quote-symbol");
  await page.clock.runFor(2_000);
  // Loading the page sends one request, with the panel's and the feed's codes.
  await expect.poll(() => posts.length).toBe(1);
  expect(posts[0]).toEqual(expect.arrayContaining([...watched, card]));
  const before = posts.length;
  for (let second = 0; second < 30; second += 3) {
    await page.clock.runFor(3_000);
    await page.waitForTimeout(20);
  }
  await page.clock.runFor(200);
  await expect.poll(() => posts.length).toBe(before + 1);
  // The panel's codes went out with the page's, in that one request.
  expect(posts.at(-1)).toEqual(expect.arrayContaining([...watched, card]));
});

test("scrolling the home page re-reads the side panel only for its own quotes", async ({
  page,
}) => {
  let price = "101.5";
  let reads = 0;
  const watched = boardItem("SAMP", "SAMPLE INDUSTRIES", null, "0.0125");
  // Closed, so the panel does not poll: every read comes after a quote request.
  await page.route("**/api/v1/watchlist/board", route => {
    reads += 1;
    return route.fulfill({ json: { as_of: sample.clock, period: "closed",
      updated_at: sample.clock, limit: 500,
      items: [{ ...watched, quote: { ...watched.quote, price } }],
    } });
  });
  const posts: string[][] = [];
  // Accepted without queuing a fetch, so the shared database is not touched.
  await page.route("**/api/v1/insider/quotes", async route => {
    posts.push(route.request().postDataJSON().symbols);
    await route.fulfill({ status: 202, json: { requested: [] } });
  });
  await page.route("**/api/v1/insider/feed-prices?**", async route => {
    await route.fulfill({ json: { items: {}, price_mismatch_ratio: "0" } });
  });
  await page.route("**/api/v1/insider/windows?**", async route => {
    const url = new URL(route.request().url());
    const symbols = (url.searchParams.get("items") ?? "").split(",").map(key => key.split("|")[0]);
    await route.fulfill({ json: { n: Number(url.searchParams.get("n")), items: [],
      tickers: Object.fromEntries(symbols.map(symbol => [symbol, { status: "ready" }])) } });
  });
  await page.route("**/api/v1/feed?**", async route => {
    const response = await route.fetch();
    const feed = await response.json();
    const [first] = feed.groups;
    // More cards than the window holds, each for its own stock.
    feed.groups = Array.from({ length: 120 }, (_, index) => ({
      ...first, id: `${first.id}-${index}`, revision_id: `${first.revision_id}-${index}`,
      ticker: `W${index}`, quote_symbol: `W${index}`,
    }));
    feed.next_cursor = null;
    await route.fulfill({ response, json: feed });
  });
  const row = rail(page).locator("[data-watch-row]").first();
  await openPaused(page, "/", async () => await homeRowsShown(page)
    && await row.filter({ hasText: "$101.50" }).isVisible());
  await page.clock.runFor(2_000);
  await expect.poll(() => posts.length).toBe(1);
  // The page's first request asks for the panel's code anew, so the panel reads again.
  await expect.poll(() => reads).toBeGreaterThanOrEqual(2);
  await page.waitForTimeout(200);
  const opened = reads;
  // The watched stock's saved quote changes on the server.
  price = "120.25";
  for (let screen = 0; screen < 4; screen++) {
    const sent = posts.length;
    await page.locator("[data-card]:has([data-feed-scroll=block]) > :last-child").evaluate(box => box
      .scrollBy(0, window.innerHeight / 2));
    // The cards scrolled in ask for their quotes a second after they show (well before the
    // refresh point, 30 seconds after the last request).
    await expect.poll(async () => {
      await page.clock.runFor(250);
      return posts.length;
    }, { intervals: [50], timeout: 2_000 }).toBe(sent + 1);
  }
  // Each scroll asked for the new cards' quotes, every request carrying the panel's code
  // too, and none of them read the panel again.
  expect(posts.slice(1).every(symbols => symbols.includes("SAMP"))).toBe(true);
  expect(reads).toBe(opened);
  // The refresh point asks for the panel's code again: the panel reads once and catches up.
  for (let second = 0; second < 30; second += 3) {
    await page.clock.runFor(3_000);
    await page.waitForTimeout(20);
  }
  await page.clock.runFor(200);
  // The answer shows after a timer of the page, which stands still with its paused clock.
  await expect.poll(async () => {
    await page.clock.runFor(1);
    return row.textContent();
  }).toContain("$120.25");
  expect(reads).toBe(opened + 1);
});
