import fs from "node:fs";
import type { Page } from "@playwright/test";
import { test, expect, homeRows, openPaused, sample, translated } from "./fixtures";
import { layoutProblems, problemsByWindow } from "./layout";

const feed = (page: Page) => page.locator("[data-card]:has([data-testid=feed-list])");
const scroller = (page: Page) => page.locator("[data-card]:has([data-feed-scroll=block]) > :last-child");
const first = (page: Page) => page.locator("main [data-group-id]").first();

/** Forty made-up filings, and one more that is published when `arrive` is called. */
async function liveFeed(page: Page) {
  let arrived = false;
  let late: Record<string, unknown> = {};
  await page.route("**/api/v1/insider/feed-prices?**", route => route.fulfill({ json: { items: {}, price_mismatch_ratio: "0" } }));
  await page.route("**/api/v1/feed?**", async route => {
    const response = await route.fetch();
    const body = await response.json();
    const [group] = body.groups;
    late = { ...group, id: "late", revision_id: "late", accepted_at: sample.clock };
    body.groups = Array.from({ length: 40 }, (_, index) => ({ ...group, id: `row-${index}`, revision_id: `row-${index}` }));
    body.next_cursor = null;
    await route.fulfill({ response, json: body });
  });
  await page.route("**/api/v1/feed/updates?**", async route => {
    const query = new URL(route.request().url()).searchParams;
    const session = query.get("session_id")!;
    const waiting = arrived && session !== "after";
    await route.fulfill({ json: { session_id: session, target_session_id: waiting ? "after" : session, version: "1",
      new_count: waiting ? 1 : 0, changed_ids: waiting ? ["late"] : [], removed_ids: [],
      groups: waiting && query.get("include_groups") ? [late] : [], next_cursor: null, as_of: sample.clock,
      pending_summary: { total: 0, scope: null, stages: [], preview_limit: 0, preview_count: 0 }, pending_filings: [] } });
  });
  return { arrive: () => { arrived = true; } };
}

test("a new filing drops in at the top, and waits while the reader is on the list", async ({ page }) => {
  const { arrive } = await liveFeed(page);
  await openPaused(page, "/", () => first(page).isVisible());
  const pill = page.getByTestId("new-trades");
  // The pointer on the list: nothing moves, a button says one waits.
  await first(page).hover();
  arrive();
  await page.clock.runFor(6_000);
  await expect(pill).toBeVisible();
  await expect(first(page)).toHaveAttribute("data-group-id", "row-0");
  // Away from it the filing joins by itself, marked as new.
  await page.mouse.move(5, 5);
  await page.clock.runFor(1_000);
  await expect(first(page)).toHaveAttribute("data-group-id", "late");
  await expect(first(page).locator("[data-feed-mark=new]")).toBeVisible();
  await expect(pill).toHaveCount(0);
  await page.clock.runFor(16_000);
  await expect(page.locator("[data-feed-mark]")).toHaveCount(0);
});

test("further down new filings wait for the button, which goes back to the top", async ({ page }) => {
  const { arrive } = await liveFeed(page);
  await openPaused(page, "/", () => first(page).isVisible());
  await scroller(page).evaluate(box => box.scrollTo(0, 900));
  const row = page.locator("[data-group-id=row-12]");
  await expect(row).toBeVisible();
  // DEMO's optional ticker badge arrives separately and changes every copy's height.
  // A matching pair of boxes before that response is still an unfinished row.
  const marks = row.locator("[data-ticker-marks]");
  if (await marks.count()) {
    await expect.poll(async () => {
      await page.clock.runFor(16);
      return marks.locator(":scope > *").count();
    }).toBeGreaterThan(0);
  }
  await page.evaluate(async () => { await document.fonts.ready; });
  // Scrolling mounts more rows. Let the virtualizer measure them on the paused clock.
  const box = async () => {
    await page.clock.runFor(16);
    return row.boundingBox();
  };
  let seen = await box();
  await expect(async () => {
    const previous = seen;
    seen = await box();
    expect(seen).not.toBeNull();
    expect(seen).toEqual(previous);
  }).toPass({ timeout: 5_000 });
  arrive();
  await page.clock.runFor(6_000);
  const pill = page.getByTestId("new-trades");
  await expect(pill).toBeVisible();
  // What is being read stays where it is.
  expect(await row.boundingBox()).toEqual(seen);
  await pill.click();
  await page.clock.runFor(1_000);
  await expect(first(page)).toHaveAttribute("data-group-id", "late");
  expect(await scroller(page).evaluate(box => box.scrollTop)).toBe(0);
});

test("a line of the feed opens its trade beside the page, and closing leads back to it", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await homeRows(page);
  const line = page.locator("main [data-trade-line]").first();
  const link = line.locator("[data-trade-open]");
  const id = (await line.getAttribute("data-trade-line"))!;
  await expect(link).toHaveAttribute("href", `/transactions/${id}`);
  const sheet = page.locator("[data-preview-sheet]");
  await link.click();
  await expect(sheet.locator(`[data-trade-detail="${id}"]`)).toBeVisible();
  await expect(page).toHaveURL(/\/$/);
  await translated(page);
  await page.keyboard.press("Escape");
  await expect(sheet).toHaveCount(0);
  await expect(link).toBeFocused();
  // Beside the words the line opens it too; a name still leads to its own page.
  const box = (await line.boundingBox())!;
  await page.mouse.click(box.x + box.width - 3, box.y + box.height - 3);
  await expect(sheet.locator(`[data-trade-detail="${id}"]`)).toBeVisible();
  await page.keyboard.press("Escape");
  await line.locator('a[href^="/people/"]').first().click();
  await expect(page).toHaveURL(/\/people\//);
});

test("on a narrow page the button for new filings stays under the top bar, and by key too the feed goes on by itself",
  async ({ page }) => {
    const { arrive } = await liveFeed(page);
    await page.setViewportSize({ width: 900, height: 1000 });
    await openPaused(page, "/", () => first(page).isVisible());
    await page.evaluate(() => window.scrollTo({ top: 2_500, behavior: "instant" }));
    arrive();
    await page.clock.runFor(6_000);
    const pill = page.getByTestId("new-trades");
    await expect(pill).toBeInViewport({ ratio: 1 });
    const bar = (await page.locator("[data-scroll-header]").boundingBox())!;
    expect((await pill.boundingBox())!.y).toBeGreaterThanOrEqual(bar.y + bar.height);
    await pill.press("Enter");
    await page.clock.runFor(1_000);
    await expect(first(page)).toHaveAttribute("data-group-id", "late");
    await expect(pill).toHaveCount(0);
  });

test("the filters stand behind one button, and each one chosen can be taken off", async ({ page, text }) => {
  let lists = 0;
  page.on("request", request => { if (new URL(request.url()).pathname === "/api/v1/insider/indices") lists += 1; });
  await page.goto("/");
  await homeRows(page);
  expect(lists).toBe(0);
  await page.locator("[data-feed-options]").click();
  const panel = page.locator("[data-feed-options-panel]");
  // The index lists' dates are read only here.
  await expect(panel.getByText(/Unofficial list/).first()).toBeVisible();
  await panel.getByRole("radio", { name: text("ui.feed.order.transaction") }).click();
  await panel.locator("select").selectOption("all");
  await expect(page).toHaveURL(/filter=all/);
  await expect(page).toHaveURL(/order=transaction/);
  await page.keyboard.press("Escape");
  await expect(feed(page).locator("[data-filter-chip]")).toHaveCount(2);
  await feed(page).locator("[data-filter-chip=filter]").getByRole("button").click();
  await expect(page).not.toHaveURL(/filter=/);
  await feed(page).locator("[data-filter-reset]").click();
  await expect.poll(() => new URL(page.url()).search).toBe("");
});

test("every part of a filing is whole in the lines and in the table", async ({ page }) => {
  await page.goto("/");
  await homeRows(page);
  for (const width of [590, 960, 1101, 1366, 2000]) {
    await page.setViewportSize({ width, height: 900 });
    await page.waitForTimeout(300);
    expect(await layoutProblems(page, "[data-testid=feed-list]"), `${width}px`).toEqual([]);
    // An insider's name keeps its room.
    const names = await page.locator("main [data-group-id] li a[href^='/people/']").evaluateAll(links =>
      links.map(link => link.parentElement!.clientWidth));
    expect(Math.min(...names), `${width}px`).toBeGreaterThanOrEqual(96);
  }
  await translated(page);
});

const msg = (code: string, params: Record<string, unknown> = {}) => JSON.stringify({ code, params });
const move = { kind: "move", at: sample.clock, anchor: "chart", text: msg("watchlist.mark.move",
  { session: msg("watchlist.mark.session.regular"), change: "-5.60", threshold: "5" }) };
const insider = { kind: "insider", at: sample.clock, anchor: "insider", text: msg("watchlist.mark.insider",
  { count: 1, at: sample.clock, sides: [msg("watchlist.mark.insider.sold", { amount: "14430000.00" })] }) };

/** Three watched stocks: one that moved, one with Insider trades until they are seen, one quiet. */
async function changedBoard(page: Page) {
  let seen = false;
  const sent: string[] = [];
  const item = (ticker: string, issuer: string | null, marks: () => unknown[]) => () => ({ ticker, name: `${ticker} CORP`,
    issuer_id: issuer, added_at: sample.clock, seen_at: null, quiet: false, extended: null, overnight: null,
    quote: { price: "101.50", currency: "USD", change: "0.0125", session: "close", end_date: sample.clock.slice(0, 10),
      as_of: null, delayed: false, fetched_at: sample.clock },
    trend: { closes: ["99.10", "100.20", "101.50"], start_date: "2026-10-01", end_date: "2026-10-05" },
    sector: { id: "other", name_key: "ui.watchlist.rail.sector.other" }, marks: marks() });
  const items = [item("QUIT", null, () => []), item("MOVD", null, () => [move]),
    item("DEMO", "0000000123", () => seen ? [] : [insider])];
  await page.route("**/api/v1/watchlist/board", route => route.fulfill({ json: { as_of: sample.clock, period: "closed",
    updated_at: sample.clock, limit: 500, move_threshold: 5, items: items.map(make => make()) } }));
  // The installed modules' own marks are left out: this is about the board's.
  await page.route("**/watchlist-signals", route => route.fulfill({ json: { items: [] } }));
  await page.route("**/api/v1/watchlist/acknowledged", async route => {
    sent.push(route.request().postDataJSON().at);
    seen = true;
    await route.fulfill({ json: { items: [], limit: 500, acknowledged_at: sample.clock, move_threshold: 5 } });
  });
  return { sent };
}

test("the watched stocks with changes are listed, news first; a reason leads to its block, and all can be marked seen",
  async ({ page, text }) => {
    const { sent } = await changedBoard(page);
    await page.goto("/");
    const rows = page.locator("[data-changed-stock]");
    await expect(rows).toHaveCount(2);
    expect(await rows.evaluateAll(list => list.map(row => row.getAttribute("data-changed-stock")))).toEqual(["DEMO", "MOVD"]);
    // Only what came since the stock was last seen is new; a big move is not.
    await expect(rows.nth(0).locator("[data-change-new]")).toHaveCount(1);
    await expect(rows.nth(1).locator("[data-change-new]")).toHaveCount(0);
    await expect(rows.nth(1)).toContainText("−5.60%");
    await expect(rows.nth(0).locator("[data-change=insider] a")).toHaveAttribute("href", "/companies/0000000123#insider");
    await page.locator("[data-seen-all]").click();
    // The time the board was read, so that nothing published since is taken for seen.
    await expect.poll(() => sent).toEqual([sample.clock]);
    await expect(rows).toHaveCount(1);
    await expect(page.locator("[data-seen-all]")).toHaveCount(0);
    await expect(page.locator("#changes")).toContainText(text("ui.home.changes.count").replace("{{shown}}", "1").replace("{{count}}", "3"));
  });

test("without watched stocks the list of changes says how to add one", async ({ page, text }) => {
  await changedBoard(page);
  await page.route("**/api/v1/watchlist/board", async route => route.fulfill({ json: { as_of: sample.clock, period: "closed",
    updated_at: sample.clock, limit: 500, move_threshold: 5, items: [] } }));
  await page.goto("/");
  await expect(page.locator("#changes")).toContainText(text("ui.home.changes.no_stocks"));
});

test.describe("a finger", () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 820, height: 1180 } });
  test("a tap anywhere on a changed stock goes to its news", async ({ page }) => {
    await changedBoard(page);
    await page.goto("/");
    const row = page.locator("[data-changed-stock=DEMO]");
    await expect(row).toBeVisible();
    await row.tap({ position: { x: 20, y: 12 } });
    await expect(page).toHaveURL(/\/companies\/0000000123.*#insider$/);
  });
});

const root = new URL("../src/features/", import.meta.url);
const installed = fs.existsSync(root) && fs.readdirSync(root).some(name =>
  fs.existsSync(new URL(`${name}/index.tsx`, root)));

test("without optional modules the page leaves no hole for them", async ({ page }) => {
  test.skip(installed, "Runs against the public snapshot, with optional modules removed");
  await page.goto("/");
  await homeRows(page);
  await expect(page.locator("[data-slot=lead]")).toBeHidden();
  await expect(page.locator("[data-slot=side] > *")).toHaveCount(1);
  for (const [width, height] of [[820, 1180], [1366, 768], [2000, 1100]]) {
    await page.setViewportSize({ width, height });
    await page.waitForTimeout(200);
    expect(await layoutProblems(page, "main"), `${width}px`).toEqual([]);
  }
});

test("the whole page holds together in every window", async ({ page }) => {
  test.slow();
  await page.goto("/");
  await homeRows(page);
  await page.waitForLoadState("networkidle");
  expect(await problemsByWindow(page)).toEqual({});
  await translated(page);
});
