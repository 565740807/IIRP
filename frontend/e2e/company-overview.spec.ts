import { test, expect, sample, translated } from "./fixtures";
import { chartSpan as span, topicLink, tradeRows } from "./stock-page";

const DEMO = "/companies/0000000123";
const BLOCKS = ["chart", "insider-summary", "earnings", "month", "facts", "insider", "heat"];

test("the Insider headline explains partial amounts", async ({ page, text }) => {
  await page.route(/\/api\/v1\/companies\/0000000123\?/, async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    json.data.headline = [{ side: "buy", rows: 3, owners: 2, shares: "40",
      known_amount: "300", missing_price_rows: 1, price_mismatch_rows: 2,
      message: JSON.stringify({ code: "insider.headline_price_excluded", params: { count: 2 } }) }];
    await route.fulfill({ response, json });
  });
  await page.goto(`${DEMO}?tab=insider`);
  const note = text("insider.headline_price_excluded_other").replace("{{count}}", "2");
  const partial = page.getByText(note, { exact: true });
  await expect(partial).toBeVisible();
  await expect(partial.locator("..")).toContainText("$300");
  for (const width of [1366, 390]) {
    await page.setViewportSize({ width, height: 900 });
    expect(await partial.evaluate((node) => {
      const box = node.getBoundingClientRect();
      return box.left >= 0 && box.right <= innerWidth;
    })).toBe(true);
  }
});

async function chartReady(page: import("@playwright/test").Page) {
  await expect(page.locator("[data-testid=overview-chart] canvas").first()).toBeVisible();
}

const SUMMARY = /\/api\/v1\/companies\/0000000123\/insider-summary/;
const day = (back: number) =>
  new Date(Date.parse("2026-10-20T00:00:00Z") - back * 86_400_000).toISOString().slice(0, 10);
const priced = { estimated: false, missing_price_rows: 0 };
const sell = (shares: string, amount: string, plan = true) =>
  ({ side: "sell", trades: 12, plan, shares, amount, average: "163.65", ...priced });
const owner = (index: number) => ({ id: `owner-${index}`,
  roles: [index % 2 ? "Chief Executive Officer" : "10% owner"],
  name: index % 2 ? "VAN DER BERG-SMITHSON ALEXANDRA" : "HERSHEY TRUST CO TRUSTEE SCHOOL" });

/** Six months as a busy seller's: ten filings, the newest over two days by five joint
 * filers, the eighth both buying and selling, long names and roles. */
function busySummary(trades: number) {
  const filings = Array.from({ length: 10 }, (_, index) => ({
    accession: `filing-${index}`, transaction_id: `trade-${index}`,
    start_date: day(index * 2 + (index ? 0 : 1)), end_date: day(index * 2),
    owners: index ? [owner(index)] : [10, 12, 14, 16, 18].map(owner),
    sides: index === 7
      ? [sell("120000", "19638000.00", false),
        { side: "buy", trades: 1, plan: false, shares: "500", amount: "81825.00",
          average: "163.65", ...priced }]
      : [sell("1234567", "202035000.00")],
  }));
  return {
    issuer_id: "0000000123", months: 6, as_of: "2026-10-09T15:00:00+00:00",
    start_date: "2026-04-09", end_date: "2026-10-09", trades, trade_days: 128,
    last_date: day(0), sell: { people: 12, trades: trades - 5, amount: "1234567890.00", ...priced },
    buy: { people: 2, trades: 5, amount: "81825.00", ...priced }, plan_share: "99.62",
    amount_estimated: false, missing_price_rows: 0, price_mismatch_rows: 3,
    top_seller: { id: "owner-0", name: "HERSHEY TRUST CO TRUSTEE SCHOOL", roles: ["10% owner"],
      side: "sell", trades: 2300, amount: "1100000000.00", last_date: day(0) },
    filing_count: 140, filings,
  };
}

test("the price, the chart and the topic share the first screen, and no block covers another", async ({ page }) => {
  await page.route(SUMMARY, (route) => route.fulfill({ json: busySummary(2366) }));
  await page.goto(DEMO);
  await chartReady(page);
  // Optional features' blocks load their own data and code: measure once the page has settled.
  await page.waitForLoadState("networkidle");
  for (const [width, height] of [[2000, 1100], [1440, 900], [1366, 768], [1100, 800], [900, 1000], [600, 900]]) {
    await page.setViewportSize({ width, height });
    const at = `${width}×${height}`;
    const layout = () => page.evaluate(() => {
      const box = (node: Element) => {
        const { top, bottom, left, right } = node.getBoundingClientRect();
        return { top, bottom, left, right };
      };
      return {
        ids: [...document.querySelectorAll("main [data-card][id], main [data-overview-anchor]")].map((node) => node.id),
        chart: box(document.getElementById("chart")!), panel: box(document.querySelector("[data-slot=topic]")!),
        below: box(document.querySelector("[data-slot=below]")!),
        blocks: [...document.querySelectorAll("[data-topic] > [data-card], [data-slot=below] > [data-card]")]
          .map((node) => ({ id: node.id, ...box(node), wide: node.scrollWidth > node.clientWidth + 1 })),
        sideways: document.documentElement.scrollWidth > innerWidth,
      };
    });
    await expect.poll(async () => (await layout()).sideways, { message: at }).toBe(false);
    const now = await layout();
    for (const id of BLOCKS) expect(now.ids, at).toContain(id);
    // The chart keeps a readable height on the first screen at every size.
    expect(now.chart.bottom, at).toBeLessThanOrEqual(height);
    expect(now.chart.bottom - now.chart.top, at).toBeGreaterThanOrEqual(150);
    if (width >= 1100) {
      // The topic stands beside the chart from its top on; the blocks under the chart end with it.
      expect(now.panel.left, at).toBeGreaterThan(now.chart.right);
      expect(now.below.right, at).toBeLessThan(now.panel.left);
      expect(now.panel.top, at).toBeLessThan(now.chart.top);
    } else expect(now.panel.top, at).toBeGreaterThanOrEqual(now.chart.bottom);
    for (const [index, one] of now.blocks.entries()) {
      expect(one.wide, `${at} ${one.id}`).toBe(false);
      for (const other of now.blocks.slice(index + 1)) {
        const apart = one.bottom <= other.top + 1 || other.bottom <= one.top + 1
          || one.right <= other.left || other.right <= one.left;
        expect(apart, `${at} ${one.id} / ${other.id}`).toBe(true);
      }
    }
  }
});

test("the chart marks insider trades and reads the span chosen", async ({ page }) => {
  await page.goto(DEMO);
  await chartReady(page);
  const chart = page.getByTestId("overview-chart");
  await expect(chart).not.toHaveAttribute("data-markers", "0");
  const read = page.waitForRequest((request) => request.url().includes("/api/v1/insider/bars"));
  await span(page, "1y").click();
  const start = new URL((await read).url()).searchParams.get("start_date")!;
  const today = await page.evaluate(() => new Date().toISOString().slice(0, 10));
  const days = (Date.parse(today) - Date.parse(start)) / 86_400_000;
  expect(days).toBeGreaterThan(360);
  expect(days).toBeLessThan(370);
  await expect(span(page, "1y")).toHaveAttribute("data-state", "on");
});

test("figures and filings come from the server; All N is its count", async ({ page, text }) => {
  // Ten full pages, each pointing to another: the chart's reading stops at its limit.
  await page.route(/\/api\/v1\/companies\/0000000123\?/, async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    const number = Number(new URL(route.request().url()).searchParams.get("cursor") ?? 0);
    const items = Array.from({ length: 200 }, (_, index) => ({
      ...json.data.items[0], id: `copy-${number}-${index}`, accession: `copy-${number}-${index}`,
    }));
    const data = { ...json.data, items, next_cursor: String(number + 1) };
    await route.fulfill({ response, json: { ...json, data } });
  });
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route(SUMMARY, async (route) => {
    await held;
    await route.fulfill({ json: busySummary(2366) });
  });
  await page.goto(DEMO);
  const all = page.locator("#insider [data-card-more]");
  // Until the count arrives the link names none.
  await expect(all).toHaveText("All →");
  release();
  await expect(all).toHaveText("All 2366 →");
  const tiles = page.locator("[data-insider-tile]");
  await expect(tiles).toHaveCount(2);
  await expect(page.locator("[data-insider-tile=sell]")).toContainText("$1.23B");
  await expect(page.locator("[data-insider-tile=sell]")).toContainText("12 people");
  await expect(page.locator("[data-insider-tile=buy]")).toContainText("$81.8K");
  await expect(page.locator("#insider-summary dl")).toContainText("128");
  await expect(page.locator("#insider-summary dl")).toContainText("99.6%");
  const seller = page.locator("[data-top-seller]");
  await expect(seller).toContainText("10% owner");
  await expect(seller).toContainText("$1.1B · 2300 trades");
  await expect(page.locator("[data-insider-mismatch]")).toContainText("3 trades");
  // A line per filing: the newest dated over its two days, the eighth with both sides.
  const rows = tradeRows(page);
  await expect(rows).toHaveCount(10);
  await expect(rows.nth(0).getByRole("gridcell").first()).toHaveText("10/19–10/20");
  await expect(rows.nth(1).getByRole("gridcell").first()).toHaveText("10/18");
  await expect(rows.nth(0)).toContainText(text("ui.trades.plan"));
  await expect(rows.nth(0).locator("[data-joint]")).toHaveText("+4");
  await expect(rows.nth(0).getByRole("gridcell").last()).toHaveText("$202M");
  const both = rows.nth(7);
  await expect(both.locator("[data-side]")).toHaveText([text("ui.entity.legend.sell"),
    text("ui.entity.legend.buy")].map((word) => new RegExp(word)));
  await expect(both.getByRole("gridcell").last()).toHaveText("$19.6M$81.8K");
  await expect(rows.nth(0).locator("a")).toHaveAttribute("href", "/transactions/trade-0");
  // The chart, cut short, says so as the Insider tab does.
  await expect(page.locator("[data-chart-truncated]")).toContainText("2000");
  await all.click();
  await expect(page).toHaveURL(/[?&]tab=insider/);
  // Six months without a purchase or sale: a sentence in both blocks, no figures.
  await page.unroute(SUMMARY);
  await page.route(SUMMARY, (route) => route.fulfill({ json: {
    ...busySummary(0), sell: { people: 0, trades: 0, amount: null },
    buy: { people: 0, trades: 0, amount: null }, trade_days: 0, last_date: null,
    plan_share: null, price_mismatch_rows: 0, top_seller: null, filing_count: 0, filings: [] } }));
  await page.goto(DEMO);
  const none = text("ui.entity.overview.recent_empty");
  await expect(page.locator("#insider-summary")).toContainText(none);
  await expect(page.locator("#insider")).toContainText(none);
  await expect(tiles).toHaveCount(0);
  await expect(all).toHaveText("All 0 →");
  // Never fetched: both blocks say so alike.
  await page.unroute(/\/api\/v1\/companies\/0000000123\?/);
  await page.route(/\/api\/v1\/companies\/0000000123\?/, async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    const data = { ...json.data, status: "NOT_FETCHED", items: [], next_cursor: null };
    await route.fulfill({ response, json: { ...json, data } });
  });
  await page.goto(DEMO);
  const fetch = text("ui.entity.empty_not_fetched");
  await expect(page.locator("#insider-summary")).toContainText(fetch);
  await expect(page.locator("#insider")).toContainText(fetch);
  await expect(page.locator("#insider-summary")).not.toContainText(none);
});

test.describe("the Insider summary loading, failing and marking amounts", () => {
  const path = "/api/v1/companies/0000000123/insider-summary";
  test.use({ expectedApiFailures: [{ path, status: 500 }] });
  test("keeps the card's height, retries both blocks and marks estimated or missing prices",
    async ({ page }) => {
    let release = () => {};
    const held = new Promise<void>((resolve) => { release = resolve; });
    await page.route(SUMMARY, async (route) => {
      await held;
      await route.fulfill({ json: { ...busySummary(2366), price_mismatch_rows: 0 } });
    });
    await page.goto(DEMO);
    const card = page.locator("#insider-summary");
    await expect(card.locator("[data-insider-loading]")).toBeVisible();
    const loading = (await card.boundingBox())!.height;
    release();
    await expect(card.locator("[data-insider-tile]")).toHaveCount(2);
    expect(Math.abs((await card.boundingBox())!.height - loading)).toBeLessThanOrEqual(24);
    // A failed read shows the error in both blocks; the card's retry brings both back.
    await page.unroute(SUMMARY);
    await page.route(SUMMARY, (route) => route.fulfill({
      status: 500, json: { detail: { code: "internal" } } }));
    await page.goto(DEMO);
    for (const id of ["insider-summary", "insider"]) {
      await expect(page.locator(`#${id} [role=alert]`)).toBeVisible({ timeout: 15_000 });
    }
    await page.unroute(SUMMARY);
    const busy = busySummary(2366);
    const marked = {
      ...busy, amount_estimated: true, missing_price_rows: 2,
      sell: { ...busy.sell, estimated: true }, buy: { ...busy.buy, missing_price_rows: 2 },
      filings: busy.filings.map((filing, index) => index ? filing : {
        ...filing, sides: [{ ...filing.sides[0], estimated: true, missing_price_rows: 1 }] }),
    };
    await page.route(SUMMARY, (route) => route.fulfill({ json: marked }));
    await card.getByRole("button").click();
    await expect(card.locator("[data-insider-tile]")).toHaveCount(2);
    await expect(page.locator("#insider [role=alert]")).toHaveCount(0);
    await expect(tradeRows(page)).toHaveCount(10);
    await expect(card.locator("[data-insider-tile=sell]")).toContainText("Est.$1.23B");
    await expect(card.locator("[data-insider-tile=buy]")).toContainText("$81.8K*");
    await expect(card.locator("[data-insider-missing]")).toHaveText(
      "2 trades without a price not counted");
    await expect(tradeRows(page).first().getByRole("gridcell").last())
      .toHaveText("Est.$202M*");
  });
});

test("the overview reads its history, summary and candles once, whatever range is kept",
  async ({ page }) => {
  const sixMonths: string[] = [];
  for (const kept of [null, "12m"]) {
    if (kept) {
      await page.evaluate((range) => localStorage.setItem("iirp.insider.range.company", range),
        kept);
    }
    const reads: string[] = [];
    const record = (request: import("@playwright/test").Request) => {
      const url = new URL(request.url());
      const read = url.pathname.startsWith("/api/v1/companies/")
        || url.pathname === "/api/v1/insider/bars";
      if (read) reads.push(`${url.pathname}?${url.searchParams}`);
    };
    page.on("request", record);
    await page.goto(DEMO);
    await chartReady(page);
    await page.waitForTimeout(1000);
    page.off("request", record);
    const summary = reads.filter((url) => url.includes("/insider-summary?"));
    const history = reads.filter((url) =>
      url.startsWith("/api/v1/companies/") && !summary.includes(url));
    const bars = reads.filter((url) => url.startsWith("/api/v1/insider/bars"));
    expect(history, String(kept)).toHaveLength(1);
    expect(bars, String(kept)).toHaveLength(1);
    expect(summary, String(kept))
      .toEqual(["/api/v1/companies/0000000123/insider-summary?months=6"]);
    sixMonths.push(history[0]);
  }
  expect(sixMonths[1]).toBe(sixMonths[0]);
});

test("the insiders' topic has the range, n and every trade beside the same chart",
  async ({ page, text }) => {
  await page.goto(DEMO);
  await expect(page.locator("#chart canvas").first()).toBeVisible();
  await page.locator("#chart canvas").first().evaluate((node) => { node.dataset.probe = "kept"; });
  await topicLink(page, "insider").click();
  await expect(page).toHaveURL(/tab=insider/);
  await expect(page.getByRole("group", { name: text("ui.range.label") })).toBeVisible();
  await expect(page.locator("main [data-n-picker]").first()).toBeVisible();
  await expect(page.getByRole("grid", { name: text("ui.trades.table_label") })).toBeVisible();
  // Back to the overview by the switch and to the insiders by the browser.
  await topicLink(page, "overview").click();
  await expect(page.locator("[data-topic=overview]")).toBeVisible();
  await page.goBack();
  await expect(page.locator("[data-topic=insider]")).toBeVisible();
  await expect(page.locator("#chart canvas").first()).toHaveAttribute("data-probe", "kept");
  await translated(page);
});

test("#chart, #insider and #earnings find and highlight their block", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  for (const anchor of ["chart", "insider", "earnings"]) {
    await page.goto(`${DEMO}#${anchor}`);
    const block = page.locator(`#${anchor}`);
    await expect(block).toHaveAttribute("data-highlight", "");
    await expect(block).toBeInViewport();
    await expect(block).toBeFocused();
    await expect(page.locator("main [data-highlight]")).toHaveCount(1);
  }
});

test("the next earnings block shows the known date, confirmed or expected", async ({ page, text }) => {
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(new Date(sample.clock));
  const ahead = (days: number) => new Date(Date.parse(`${today}T12:00:00Z`) + days * 86_400_000).toISOString().slice(0, 10);
  let answer: Record<string, unknown> = { symbol: "DEMO", day: ahead(2), at: `${ahead(2)}T20:05:00Z`, session: "post",
    expected: false };
  await page.route(/\/api\/v1\/market\/DEMO\/next-earnings/, (route) => route.fulfill({ json: answer }));
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto(DEMO);
  const block = page.locator("#earnings");
  await expect(block.locator('[data-next-earnings="confirmed"]')).toHaveAttribute("data-day", ahead(2));
  await expect(block).toContainText(text("ui.entity.overview.earnings_confirmed"));
  await expect(block.locator('[data-next-earnings="confirmed"]')).toHaveAttribute("title",
    new RegExp(`^${text("ui.entity.overview.earnings_session.post")}`));
  await expect(block).toContainText(text("ui.entity.overview.earnings_days").replace("{{count}}", "2"));
  await translated(page);
  answer = { symbol: "DEMO", day: ahead(20), at: null, session: null, expected: true };
  await page.reload();
  await expect(block.locator('[data-next-earnings="expected"]')).toHaveAttribute("data-day", ahead(20));
  await expect(block).toContainText(text("ui.entity.overview.earnings_expected"));
  answer = { symbol: "DEMO", day: null, at: null, session: null, expected: false };
  await page.reload();
  await expect(block.locator('[data-next-earnings="none"]')).toHaveText(text("ui.entity.overview.earnings_none"));
});

/** A block's way to its full view: the coming events' card has the earnings as its first line. */
const more = (page: import("@playwright/test").Page, id: string) =>
  page.locator(`#${id} > header [data-card-more], [data-overview-more=${id}]`);

test("a company that left its index shows the day", async ({ page, text }) => {
  await page.route(/\/api\/v1\/securities\/DEMO\/classification$/, async (route) => {
    const response = await route.fetch();
    const saved = await response.json();
    Object.assign(saved.data ?? saved, { removed_on: "2026-09-21" });
    await route.fulfill({ response, json: saved });
  });
  await page.goto("/companies/0000000123");
  await expect(page.locator("#facts")).toContainText(text("ui.long_prices.removed").replace("{{date}}", "2026-09-21"));
});

test("each block's arrow opens its full view", async ({ page }) => {
  await page.goto(DEMO);
  // The overview is drawn before the company has loaded; the arrows that name the stock are
  // followed once they carry its ticker.
  const earnings = more(page, "earnings");
  await expect(earnings).toHaveAttribute("href", "/analysis/earnings?tickers=DEMO");
  await page.locator("[data-stock-tab=market]").click();
  await expect(page).toHaveURL(/[?&]tab=market/);
  await page.goBack();
  await expect(earnings).toHaveAttribute("href", "/analysis/earnings?tickers=DEMO");
  await earnings.click();
  await expect(page).toHaveURL(/\/analysis\/earnings\?tickers=DEMO/);
  await page.goBack();
  const heat = more(page, "heat");
  await expect(heat).toHaveAttribute("href", "/analysis/monthly?tickers=DEMO");
  await heat.click();
  await expect(page).toHaveURL(/\/analysis\/monthly\?tickers=DEMO/);
});

const COMPANY = /\/api\/v1\/companies\/0000000123\?/;
const NAMED = ["earnings", "month", "heat"];

test("the arrows that name the stock link only once its ticker is known", async ({ page }) => {
  // A class code with a dot, held back as on a slow network; its reads are served as DEMO's.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route(COMPANY, async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    json.data.entity.ticker = "BRK.B";
    await held;
    await route.fulfill({ response, json });
  });
  await page.route(/\/api\/v1\/.*BRK\.B/, (route) =>
    route.fallback({ url: route.request().url().replaceAll("BRK.B", "DEMO") }));
  await page.goto(DEMO);
  await expect(more(page, "insider")).toHaveAttribute("href", /tab=insider/);
  // Where each arrow sits in its block; the page header above grows as the company arrives.
  const place = (id: string) => more(page, id).evaluate((node) => {
    const own = node.getBoundingClientRect();
    const block = node.closest("[data-card]")!.getBoundingClientRect();
    return { right: block.right - own.right, top: own.top - block.top, width: own.width };
  });
  const places = [];
  for (const id of NAMED) {
    const arrow = more(page, id);
    await expect(arrow).toBeVisible();
    await expect(arrow).not.toHaveAttribute("href");
    places.push(await place(id));
  }
  await more(page, "earnings").click();
  await expect(page).toHaveURL(/\/companies\/0000000123$/);
  release();
  await expect(more(page, "earnings"))
    .toHaveAttribute("href", "/analysis/earnings?tickers=BRK.B");
  for (const id of ["month", "heat"]) {
    await expect(more(page, id))
      .toHaveAttribute("href", "/analysis/monthly?tickers=BRK.B");
  }
  // The words keep their place in the block when they become links.
  for (const [index, id] of NAMED.entries()) {
    const now = await place(id);
    for (const key of ["right", "top", "width"] as const) {
      expect(now[key]).toBeCloseTo(places[index][key], 0);
    }
  }
});

test("a company without a ticker has no arrow to an analysis of it", async ({ page }) => {
  await page.route(COMPANY, async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    json.data.entity.ticker = null;
    await route.fulfill({ response, json });
  });
  const read = page.waitForResponse(COMPANY);
  await page.goto(DEMO);
  await read;
  await expect(more(page, "insider-summary")).toBeVisible();
  for (const id of NAMED) await expect(more(page, id)).toHaveCount(0);
  await expect(page.locator("a[href*='tickers=']")).toHaveCount(0);
  await expect(more(page, "insider")).toHaveAttribute("href", /tab=insider/);
});

test("older links with a range or rows open the insiders; n alone keeps the overview",
  async ({ page }) => {
  for (const search of ["range=1y", "rows=all", "range=2026-01-01..2026-03-31"]) {
    await page.goto(`${DEMO}?${search}`);
    await expect(page).toHaveURL(/[?&]tab=insider/);
    await expect(page.locator("[data-topic=insider]")).toBeVisible();
    expect(new URL(page.url()).search).toContain(search.split("=")[0]);
  }
  // From there the overview opens, the range still in the link.
  await topicLink(page, "overview").click();
  await expect(page.locator("[data-topic=overview]")).toBeVisible();
  await expect(page).toHaveURL(/tab=overview/);
  await page.goto(`${DEMO}?n=3`);
  await expect(page.locator("[data-layout=entity]")).toBeVisible();
  expect(new URL(page.url()).searchParams.has("tab")).toBe(false);
});

test("the month card is whole at every width, its estimate explained on hover", async ({ page, text }) => {
  await page.goto(DEMO);
  const estimate = page.locator("#month [data-month-estimate]");
  await expect(estimate).toHaveAttribute("title", new RegExp(text("ui.entity.overview.estimate_hint_sector").slice(0, 8)));
  await expect(page.locator("#month [data-month-next]")).toContainText(text("ui.entity.overview.ytd"));
  await expect(page.locator("#month [data-median-bar]")).toHaveCount(12);
  for (const [width, height] of [[2000, 1100], [1440, 900], [1366, 768], [600, 900]]) {
    await page.setViewportSize({ width, height });
    const cut = () => page.locator("#month").evaluate((card) =>
      [card, ...card.querySelectorAll("p")].some((node) => node.scrollWidth > node.clientWidth + 1));
    await expect.poll(cut, { message: `${width}×${height}` }).toBe(false);
  }
  await translated(page);
});

test("the month card says the estimate matches its peers when under a point apart",
  async ({ page, text }) => {
  // The seeded estimate is 11 points from its sector's; here it is 0.4 points away.
  await page.route(/\/api\/v1\/securities\/DEMO\/seasonality/, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    const estimate = body.this_month.estimate;
    body.this_month.estimate = { ...estimate,
      up_chance: (Number(estimate.peer_up_chance) + 0.004).toFixed(4) };
    await route.fulfill({ response, json: body });
  });
  const read = page.waitForResponse((response) =>
    response.url().includes("/api/v1/securities/DEMO/seasonality"));
  await page.setViewportSize({ width: 2000, height: 1100 });
  await page.goto(DEMO);
  const { this_month: now } = await (await read).json();
  const chance = `${Math.round(Number(now.estimate.up_chance) * 100)}%`;
  const same = text("ui.entity.overview.estimate_sector_same").replace("{{chance}}", chance);
  const estimate = page.locator("#month [data-month-estimate]");
  await expect(estimate).toHaveText(`· ${same}`);
});

test("the month card and the heat show the monthly study of the stored prices",
  async ({ page }) => {
  const read = page.waitForResponse((response) =>
    response.url().includes("/api/v1/securities/DEMO/seasonality"));
  await page.setViewportSize({ width: 2000, height: 1100 });
  await page.goto(DEMO);
  const data = await (await read).json();
  expect(data.status).toBe("available");
  const now = data.this_month;
  await expect(page.locator("[data-month-line]"))
    .toContainText(`up ${now.up} of ${now.n} years`);
  // Beside the count: the chance shrunk toward the sector's in this month, and the sector's.
  const percent = (value: string) => `${Math.round(Number(value) * 100)}%`;
  await expect(page.locator("[data-month-estimate]")).toContainText(
    `est. ${percent(now.estimate.up_chance)} up (sector ${percent(now.estimate.peer_up_chance)})`);
  // The sector's mean median (seeded at 1.2%) on the median's hover.
  await expect(page.locator("[data-month-line] [title]").first())
    .toHaveAttribute("title", "Same sector, same month median +1.2%");
  await expect(page.locator("[data-month-next]")).toContainText("YTD");
  // Newest year first; the month in progress is framed, and only that cell.
  const rows = page.locator("[data-heat] tbody tr");
  await expect(rows).toHaveCount(data.years.length);
  await expect(rows.first().locator("th")).toHaveText(String(data.current_year));
  const running = page.locator("[data-heat] [aria-current=date]");
  await expect(running).toHaveCount(1);
  await expect(running).toHaveAttribute("data-heat-cell",
    `${data.current_year}-${data.current_month}`);
  await expect(running).toHaveCSS("outline-width", "2px");
  // A past cell shows the server's change in whole percent.
  const past = data.years[1].cells[0];
  const whole = Math.round(Number(past.change) * 100);
  await expect(page.locator(`[data-heat-cell="${data.years[1].year}-1"]`))
    .toHaveText(whole === 0 ? "0" : String(whole).replace("-", "\u2212"));
  // The bottom row writes "up/n" when the block is wide enough, else only the years up.
  const { up, n } = data.months[0];
  await expect(async () => {
    const shown = await page.locator("[data-heat-up]").evaluate((row) => ({
      form: row.getAttribute("data-heat-up"), first: row.querySelector("td")?.textContent }));
    expect(shown.first).toBe(shown.form === "full" ? `${up}/${n}` : String(up));
  }).toPass();
});

test("the heat's up counts fit a wide block and one narrowed by its container",
  async ({ page, text }) => {
  const read = page.waitForResponse((response) =>
    response.url().includes("/api/v1/securities/DEMO/seasonality"));
  await page.goto(DEMO);
  const { n } = (await (await read).json()).months[0];
  const row = page.locator("[data-heat-up]");
  // The header and every count on one line inside its cell.
  const fit = () => row.evaluate((node) => {
    const cells = [...node.children] as HTMLElement[];
    return { cut: cells.filter((cell) => cell.scrollWidth > cell.clientWidth + 1)
      .map((cell) => cell.textContent), tall: node.getBoundingClientRect().height > 26 };
  });
  // About 530 pixels wide: each month writes its count in full.
  await page.addStyleTag({ content: "#heat { flex: none !important; width: 580px; }" });
  await expect(row).toHaveAttribute("data-heat-up", "full");
  await expect(row.locator("th")).toHaveText(text("ui.entity.overview.up_row"));
  await expect(row.locator("td").first()).toHaveText(new RegExp(`^\\d+/${n}$`));
  expect(await fit()).toEqual({ cut: [], tall: false });
  // The window is the same; only the block is narrower.
  await page.addStyleTag({ content: "#heat { width: 400px; }" });
  await expect(row).toHaveAttribute("data-heat-up", "short");
  await expect(row.locator("th"))
    .toHaveText(text("ui.entity.overview.up_row_of").replace("{{n}}", String(n)));
  await expect(row.locator("td").first()).toHaveText(/^\d+$/);
  expect(await fit()).toEqual({ cut: [], tall: false });
});

test("the heat's figures keep inside their cells, written tight in a narrower block",
  async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto(DEMO);
  await expect(page.locator("[data-heat-median]")).toBeVisible();
  const cells = () => page.locator("[data-heat] tbody td, [data-heat-median] td").evaluateAll(
    (nodes) => nodes.map((node) => ({ text: node.textContent ?? "",
      over: node.scrollWidth > node.clientWidth + 1 })));
  await page.addStyleTag({ content: "#heat { flex: none !important; width: 420px; }" });
  await expect(page.locator("[data-heat]")).not.toHaveAttribute("data-heat-tight", /.*/);
  const wide = await cells();
  expect(wide.filter((cell) => cell.over)).toEqual([]);
  expect(wide.some((cell) => cell.text.includes("+"))).toBe(true);
  // Narrower, smaller and a rise without its plus sign (a fall keeps its minus).
  await page.addStyleTag({ content: "#heat { width: 320px; }" });
  await expect(page.locator("[data-heat]")).toHaveAttribute("data-heat-tight", "true");
  const tight = await cells();
  expect(tight.filter((cell) => cell.over)).toEqual([]);
  expect(tight.filter((cell) => cell.text.includes("+"))).toEqual([]);
});

for (const [width, height] of [[1440, 900], [1366, 768], [1366, 640]]) {
  test(`the heat's oldest year stays above its totals at ${width}×${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.goto(DEMO);
    await chartReady(page);
    await expect(page.locator("[data-heat-up]")).toBeVisible();
    await page.locator("#heat").scrollIntoViewIfNeeded();
    // The years scroll inside the block between the months and the totals, which stay.
    const bounds = await page.locator("[data-heat]").evaluate((table) => {
      const area = table.closest("#heat")!.lastElementChild as HTMLElement;
      area.scrollTop = area.scrollHeight;
      const box = (selector: string) => table.querySelector(selector)!.getBoundingClientRect();
      const row = box("tbody tr:last-child");
      const first = box("[data-heat-median] td");
      const block = area.getBoundingClientRect();
      return { scrolls: area.scrollHeight > area.clientHeight + 1, top: row.top, bottom: row.bottom,
        head: box("thead th").bottom, median: first.top, up: box("[data-heat-up] td").bottom, end: block.bottom };
    });
    expect(bounds.scrolls).toBe(true);
    expect(bounds.top).toBeGreaterThanOrEqual(bounds.head - 1);
    expect(bounds.bottom).toBeLessThanOrEqual(bounds.median + 1);
    expect(bounds.up).toBeLessThanOrEqual(bounds.end + 1);
  });
}

test("without long-term prices the month card's Compute starts the monthly study",
  async ({ page, text }) => {
  await page.route("**/api/v1/securities/DEMO/seasonality", (route) => route.fulfill({ json: {
    symbol: "DEMO", status: "no_prices", current_year: 2026, current_month: 10,
    reason: JSON.stringify({ code: "seasonality.no_long_prices", params: { symbol: "DEMO" } }),
    historical_years: [], months: [], years: [], this_month: null, next_month: null,
    year_to_date: null, cutoff_date: null, first_date: null, complete_through: null,
  } }));
  let body: { kind?: string; tickers?: string[] } = {};
  await page.route("**/api/v1/analyses", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    body = route.request().postDataJSON();
    await route.fulfill({ response: await page.request.get(`/api/v1/analyses/${sample.monthly}`) });
  });
  await page.goto(DEMO);
  await expect(page.locator("#month")).toContainText(
    text("seasonality.no_long_prices").replace("{{symbol}}", "DEMO"));
  await expect(page.locator("#heat")).toContainText(text("ui.entity.overview.heat_none"));
  await page.locator("[data-seasonality-compute]").click();
  await expect(page).toHaveURL(new RegExp(`/analysis/monthly\\?id=${sample.monthly}`));
  expect(body).toMatchObject({ kind: "monthly", tickers: ["DEMO"] });
});

// The filed DUALB class has saved prices under DUAL-B, ahead of filed DUALA.
const DUAL = "/companies/0000000140";

test("a two-class issuer reads its saved class and names the other", async ({ page, text }) => {
  const reads: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/")) reads.push(decodeURIComponent(url.pathname + url.search));
  });
  await page.goto(DUAL);
  await expect(page.locator("[data-stock-price]")).toHaveAttribute("data-stock-price", /intraday|close/);
  await expect(page.locator("[data-other-classes]"))
    .toHaveText(text("ui.entity.stock.other_classes").replace("{{codes}}", "DUALA"));
  await chartReady(page);
  // The trade is on the chart: its row carries the code the chart reads.
  await expect(page.getByTestId("overview-chart")).not.toHaveAttribute("data-markers", "0");
  await expect(page.locator("#month [data-month-line]")).toBeVisible();
  await expect(page.locator("#heat [data-heat]")).toBeVisible();
  expect(reads.some((read) => read.includes("/insider/windows?items=DUAL-B|"))).toBe(true);
  expect(reads.some((read) => read.includes("/securities/DUAL-B/seasonality"))).toBe(true);
  expect(reads.filter((read) => /DUALA|DUALB|DUAL[,. ]/.test(read))).toEqual([]);
});

test("a two-class issuer's other class stays on the title line at 1366 pixels",
  async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto(DUAL);
  await expect(page.locator("[data-stock-price]")).toHaveAttribute("data-stock-price", /intraday|close/);
  const others = page.locator("[data-other-classes]");
  await expect(others).toBeVisible();
  const layout = await others.evaluate((node) => {
    const code = node.parentElement!.querySelector("[data-stock-code]")!.getBoundingClientRect();
    const box = node.getBoundingClientRect();
    return { cut: node.scrollWidth > node.clientWidth, lines: Math.round(box.height / 18),
      apart: Math.abs((box.top + box.bottom) / 2 - (code.top + code.bottom) / 2) };
  });
  expect(layout.cut).toBe(false);
  expect(layout.lines).toBeLessThanOrEqual(1);
  expect(layout.apart).toBeLessThan(6);
  await translated(page);
});

test("without a complete past year the card names no next month and draws no medians",
  async ({ page }) => {
  await page.route("**/api/v1/securities/DEMO/seasonality", async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    const empty = (item: { month: number }) => ({ month: item.month, n: 0, up: 0, median: null });
    await route.fulfill({ response, json: { ...json, months: json.months.map(empty),
      this_month: empty(json.this_month), next_month: empty(json.next_month) } });
  });
  await page.setViewportSize({ width: 2000, height: 1100 });
  await page.goto(DEMO);
  await expect(page.locator("[data-month-line]")).toContainText("no complete past year");
  await expect(page.locator("[data-month-next]")).toContainText("YTD");
  await expect(page.locator("[data-month-next]")).not.toContainText("Next");
  await expect(page.locator("[data-month-next]")).not.toContainText("0/0");
  await expect(page.locator("[data-median-bar]")).toHaveCount(0);
});

test.describe("a failed seasonality read", () => {
  test.use({ expectedApiFailures: [{ path: "/api/v1/securities/DEMO/seasonality", status: 500 }] });

  test("offers a retry", async ({ page, text }) => {
    let failing = true;
    await page.route("**/api/v1/securities/DEMO/seasonality", (route) => failing
      ? route.fulfill({ status: 500, json: { detail: "failed" } }) : route.continue());
    await page.goto(DEMO);
    const retry = page.locator("#month").getByRole("button", { name: text("ui.view.retry") });
    await expect(retry).toBeVisible({ timeout: 15_000 });
    await expect(page.locator("#heat").getByRole("button", { name: text("ui.view.retry") }))
      .toBeVisible();
    failing = false;
    await retry.click();
    await expect(page.locator("[data-month-line]")).toBeVisible();
    await expect(page.locator("[data-heat]")).toBeVisible();
  });
});
