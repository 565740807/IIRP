import type { Page } from "@playwright/test";
import { test, expect, sample, homeRows, pauseClock } from "./fixtures";
import { tradeList } from "./stock-page";

type Reads = { openReads: () => number };

// Counts the page's requests that are sent and not yet read back.
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    const send = window.fetch;
    let open = 0;
    const done = () => { open -= 1; };
    (window as unknown as Reads).openReads = () => open;
    window.fetch = (...args) => {
      open += 1;
      return send(...args).then(response => {
        void response.clone().arrayBuffer().then(done, done);
        return response;
      }, error => {
        done();
        throw error;
      });
    };
  });
});

// Run each interval rather than jumping past timers. Every response a step asked for arrives
// before the clock moves on, so re-read timers restart at the time they would without load;
// a test holding a response on purpose passes ``settle = false``.
async function advance(page: Page, seconds: number, settle = true) {
  for (let elapsed = 0; elapsed < seconds; elapsed += 3) {
    await page.clock.runFor(Math.min(3, seconds - elapsed) * 1000);
    if (settle) {
      await expect.poll(() => page.evaluate(() => (window as unknown as Reads).openReads()),
        { intervals: [10] }).toBe(0);
    } else await page.waitForTimeout(20);
    await page.clock.runFor(1);
  }
}

async function longFeed(page: Page) {
  await page.route("**/api/v1/insider/quotes", async route => {
    await route.fulfill({ json: { requested: [], batch_ids: [] } });
  });
  await page.route("**/api/v1/insider/feed-prices?**", async route => {
    await route.fulfill({ json: { items: {}, price_mismatch_ratio: "0" } });
  });
  await page.route("**/api/v1/feed?**", async route => {
    const response = await route.fetch();
    const feed = await response.json();
    const [first] = feed.groups;
    // More cards than the window holds, each for its own stock.
    feed.groups = Array.from({ length: 40 }, (_, index) => ({
      ...first, id: `${first.id}-${index}`, revision_id: `${first.revision_id}-${index}`,
      ticker: `W${index}`, quote_symbol: `W${index}`,
    }));
    feed.next_cursor = null;
    await route.fulfill({ response, json: feed });
  });
}

/** The list of a page's trades. */
const tradesOf = (page: Page, name: string) => name === "company" ? tradeList(page) : page.locator("main [data-list]").first();

// The wait rules do not depend on the language; the page tests show the notice in both.
function oneLanguage() {
  test.skip(test.info().project.name !== "en", "Language-independent wait rules");
}

for (const [name, href] of [
  ["home", "/"], ["company", "/companies/0000000123?tab=insider"],
  ["person", "/people/0000000456"], ["overview", "/insiders"],
]) {
  test(`${name}: stalled trade prices finish at 150 seconds and update automatically`,
    async ({ page, text }, info) => {
      // The home page's and a company's lists show the changes around a trade where they have the room.
      if (name === "home" || name === "company") await page.setViewportSize({ width: 2000, height: 1100 });
      await page.clock.install({ time: new Date(sample.clock) });
      let complete = false;
      let reads = 0;
      let posts = 0;
      await page.route("**/api/v1/insider/prices", async route => {
        posts += 1;
        await route.fulfill({ json: { requested: [], batch_ids: [] } });
      });
      await page.route("**/api/v1/insider/windows?**", async route => {
        reads += 1;
        const url = new URL(route.request().url());
        const items = (url.searchParams.get("items") ?? "").split(",").map(key => {
          const [ticker, date] = key.split("|");
          const change = { value: "0.1234", status: "available" };
          return { ticker, date, before: complete ? change : null, after: null };
        });
        const tickers = Object.fromEntries(items.map(item => [item.ticker, {
          status: complete ? "ready" : "fetching", fetched_at: complete ? sample.clock : null,
        }]));
        await route.fulfill({ json: { n: Number(url.searchParams.get("n")), items, tickers } });
      });
      if (name === "overview") {
        // The seeded overview already has prices; give it a trade needing a window fetch.
        const response = await page.request.get("/api/v1/insider/overview");
        const overview = await response.json();
        await page.route("**/api/v1/insider/overview?**", async route => {
          await route.fulfill({ json: {
            // Current quotes are settled here; their own wait is covered separately below.
            ...overview, quotes_pending: 0,
            price_keys: [{ ticker: "DEMO", date: "2026-10-08", issuer_id: "0000000123" }],
          } });
        });
      }
      await page.goto(href);
      if (name === "home") await homeRows(page);
      else await expect(name === "overview" ? page.locator("main [data-insider-stats]") : tradesOf(page, name)).toBeVisible();
      await expect.poll(() => reads).toBeGreaterThan(0);
      await pauseClock(page);
      const note = page.locator("[data-wait-note]").filter({ hasText: text("ui.window.stalled") });
      await advance(page, 100);
      // The notice lies over the page, so the trades of a company or a person stay put.
      const entity = name === "company" || name === "person";
      const table = tradesOf(page, name);
      const tableTop = () => table.evaluate(row => row.getBoundingClientRect().top);
      const top = entity ? await tableTop() : 0;
      await advance(page, 25);
      await expect(note).toBeVisible();
      if (entity) expect(await tableTop()).toBe(top);
      await expect(note.getByRole("button", { name: text("ui.view.retry") })).toBeEnabled();
      await page.screenshot({ path: info.outputPath("prices-stalled.png") });
      const slowStart = reads;
      await advance(page, 25);
      // The source has been pending for 150 seconds, beyond the quick-poll limit.
      expect(reads - slowStart).toBeLessThanOrEqual(1);
      complete = true;
      await advance(page, 30);
      await expect(note).toHaveCount(0);
      if (entity) expect(await tableTop()).toBe(top);
      if (name !== "overview") await expect(page.locator("main")).toContainText("+12.3%");
      expect(reads - slowStart).toBeLessThanOrEqual(2);
      expect(posts, "Slow reads must not enqueue more price work").toBe(0);
      await page.screenshot({ path: info.outputPath("prices-recovered.png") });
    });
}

test("trade prices: retry and a new n restart quick reads after a stall",
  async ({ page, text }) => {
  oneLanguage();
  await page.clock.install({ time: new Date(sample.clock) });
  let reads = 0;
  let posts = 0;
  await page.route("**/api/v1/insider/prices", async route => {
    posts += 1;
    await route.fulfill({ json: { requested: ["DEMO"], batch_ids: [] } });
  });
  await page.route("**/api/v1/insider/windows?**", async route => {
    reads += 1;
    await route.fulfill({ json: {
      n: Number(new URL(route.request().url()).searchParams.get("n")), items: [],
      tickers: { DEMO: { status: "not_fetched", needed_start: "2026-01-01" } },
    } });
  });
  await page.goto("/companies/0000000123?tab=insider");
  await expect.poll(() => posts).toBe(1);
  await pauseClock(page);
  await advance(page, 125);
  const note = page.locator("[data-wait-note]");
  await expect(note).toBeVisible();
  await note.getByRole("button", { name: text("ui.view.retry") }).click();
  await advance(page, 3);
  await expect.poll(() => posts).toBe(2);
  await expect(note).toHaveCount(0);
  const before = reads;
  await advance(page, 9);
  expect(reads - before).toBeGreaterThanOrEqual(2);
  await advance(page, 120);
  await expect(note).toBeVisible();
  // Client navigation keeps the hook mounted, exercising its query identity reset.
  await page.evaluate(() => {
    history.pushState({}, "", "?n=10");
    dispatchEvent(new PopStateEvent("popstate"));
  });
  await expect(note).toHaveCount(0);
  await advance(page, 3);
  await expect.poll(() => posts).toBe(3);
});

test("trade prices: newly ready stocks renew the quick wait", async ({ page, text }) => {
  oneLanguage();
  await page.clock.install({ time: new Date(sample.clock) });
  await longFeed(page);
  let stage = 0;
  let reads = 0;
  await page.route("**/api/v1/insider/windows?**", async route => {
    reads += 1;
    const url = new URL(route.request().url());
    const symbols = (url.searchParams.get("items") ?? "").split(",").map(key => key.split("|")[0]);
    await route.fulfill({ json: {
      n: 5, items: [], tickers: Object.fromEntries(symbols.map(symbol => [symbol, {
        status: stage >= 2 || (stage >= 1 && symbol === "W0") ? "ready" : "fetching",
      }])),
    } });
  });
  // Wide enough that the feed shows the changes the prices are for.
  await page.setViewportSize({ width: 2000, height: 1100 });
  await page.goto("/");
  await homeRows(page);
  await expect.poll(() => reads).toBeGreaterThan(0);
  await pauseClock(page);
  await advance(page, 90);
  stage = 1;
  await advance(page, 6);
  const before = reads;
  await advance(page, 60);
  const note = page.locator("[data-wait-note]").filter({ hasText: text("ui.window.stalled") });
  await expect(note).toHaveCount(0);
  expect(reads - before).toBeGreaterThanOrEqual(15);
  await advance(page, 65);
  await expect(note).toBeVisible();
  stage = 2;
  await advance(page, 30);
  await expect(note).toHaveCount(0);
});

test("overview quotes: progress and a changed filter renew the quick wait",
  async ({ page, text }) => {
  oneLanguage();
  const response = await page.request.get("/api/v1/insider/overview");
  const overview = await response.json();
  await page.clock.install({ time: new Date(sample.clock) });
  let pending = 2;
  let reads = 0;
  await page.route("**/api/v1/insider/quotes", async route => {
    await route.fulfill({ json: { requested: [], batch_ids: [] } });
  });
  await page.route("**/api/v1/insider/overview?**", async route => {
    reads += 1;
    await route.fulfill({ json: {
      ...overview, quote_symbols: ["DEMO", "OTHER"], quotes_pending: pending,
    } });
  });
  await page.goto("/insiders");
  await expect(page.locator("main [data-insider-stats]")).toBeVisible();
  await pauseClock(page);
  await advance(page, 90);
  pending = 1;
  await advance(page, 6);
  const before = reads;
  await advance(page, 60);
  const note = page.locator("[data-wait-note]");
  await expect(note).toHaveCount(0);
  expect(reads - before).toBeGreaterThanOrEqual(15);
  await advance(page, 65);
  await expect(note).toBeVisible();
  await page.locator("[data-facet=sector]").click();
  await page.clock.runFor(100);
  await page.getByRole("menuitemradio", {
    name: text("ui.sectors.name.information_technology"), exact: true,
  }).click();
  await advance(page, 3);
  await expect(note).toHaveCount(0);
  const changed = reads;
  await advance(page, 9);
  expect(reads - changed).toBeGreaterThanOrEqual(2);
});

test("home: changing visible rows keep a stalled note and slow reads", async ({ page, text }) => {
  // Over 400 clock seconds in settled steps: longer than most tests even on an idle host.
  test.slow();
  await page.clock.install({ time: new Date(sample.clock) });
  let complete = false;
  let reads = 0;
  let posts = 0;
  await page.route("**/api/v1/insider/prices", async route => {
    posts += 1;
    await route.fulfill({ json: { requested: [], batch_ids: [] } });
  });
  await longFeed(page);
  await page.route("**/api/v1/insider/windows?**", async route => {
    reads += 1;
    const url = new URL(route.request().url());
    const items = (url.searchParams.get("items") ?? "").split(",").map(key => {
      const [ticker, date] = key.split("|");
      const change = { value: "0.1234", status: "available" };
      return { ticker, date, before: complete ? change : null, after: null };
    });
    const tickers = Object.fromEntries(items.map(item => [item.ticker, {
      status: complete ? "ready" : "fetching", fetched_at: complete ? sample.clock : null,
    }]));
    await route.fulfill({ json: { n: Number(url.searchParams.get("n")), items, tickers } });
  });
  // A narrow page, where the feed scrolls with the window.
  await page.setViewportSize({ width: 900, height: 1000 });
  await page.goto("/");
  await homeRows(page);
  await expect.poll(() => reads).toBeGreaterThan(0);
  await pauseClock(page);
  const note = page.locator("[data-wait-note]").filter({ hasText: text("ui.window.stalled") });
  const firstRow = page.locator("main [data-group-id]").first();
  // The list alone matters here: its first row 300px down the window, whatever stands over it.
  const start = await firstRow.evaluate(row => {
    window.scrollBy({ top: row.getBoundingClientRect().top - 300, behavior: "instant" });
    return window.scrollY;
  });
  await advance(page, 100);
  const top = await firstRow.evaluate(row => row.getBoundingClientRect().top);
  await advance(page, 25);
  await expect(note).toBeVisible();
  // The note floats, so the rows stay where they were.
  expect(await firstRow.evaluate(row => row.getBoundingClientRect().top)).toBe(top);
  // Fewer and then more rows in view: the stocks still waiting keep their clocks.
  await page.setViewportSize({ width: 900, height: Math.ceil(top) + 120 });
  await advance(page, 3);
  await expect(note).toBeVisible();
  await page.setViewportSize({ width: 900, height: 1000 });
  await advance(page, 3);
  await expect(note).toBeVisible();
  // No visible rows means there is no visible wait, even with cached placeholder data.
  await page.setViewportSize({ width: 900, height: 200 });
  await advance(page, 3);
  await expect(note).toHaveCount(0);
  await page.setViewportSize({ width: 900, height: 1000 });
  await advance(page, 3);
  await expect(note).toBeVisible();
  // Rows scrolled in start their own wait; scrolling back shows the stalled rows again.
  await page.evaluate(() => window.scrollBy(0, 600));
  await advance(page, 3);
  await page.evaluate(top => window.scrollTo(0, top), start);
  await advance(page, 3);
  await expect(note).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("home-stalled.png") });
  const slowStart = reads;
  await advance(page, 60);
  await expect(note).toBeVisible();
  // At most two slow re-reads in a minute, besides the reads for rows that came into view.
  expect(reads - slowStart).toBeLessThanOrEqual(3);
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await advance(page, 125);
  await expect(note).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await advance(page, 3);
  const lastRow = page.locator("main [data-group-id]").last();
  const lastBottom = await lastRow.evaluate(row => row.getBoundingClientRect().bottom);
  const noteTop = await note.evaluate(row => row.getBoundingClientRect().top);
  expect(lastBottom).toBeLessThanOrEqual(noteTop);
  const scrolled = await page.evaluate(() => window.scrollY);
  complete = true;
  await advance(page, 30);
  await expect(note).toHaveCount(0);
  await expect(page.locator("main")).toContainText("+12.3%");
  // The room kept below the rows stays when the note goes, so the end of the list does not move.
  expect(await page.evaluate(() => window.scrollY)).toBe(scrolled);
  expect(posts, "Slow reads must not enqueue more price work").toBe(0);
});

test.describe("failed trade price requests", () => {
  test.use({ expectedApiFailures: [{ path: "/api/v1/insider/prices", status: 503 }] });

  test("home: failure stops reads across row changes and retry recovers",
    async ({ page, text }) => {
    // Over 200 clock seconds in settled steps: longer than most tests even on an idle host.
    test.slow();
    await page.clock.install({ time: new Date(sample.clock) });
    await longFeed(page);
    let reads = 0;
    let posts = 0;
    let complete = false;
    let hold = false;
    let release = () => {};
    const blocked = new Promise<void>(resolve => { release = resolve; });
    await page.route("**/api/v1/insider/prices", async route => {
      posts += 1;
      await route.fulfill(complete
        ? { json: { requested: [], batch_ids: [] } }
        : { status: 503, json: {} });
    });
    await page.route("**/api/v1/insider/windows?**", async route => {
      reads += 1;
      if (hold) await blocked;
      const url = new URL(route.request().url());
      const items = (url.searchParams.get("items") ?? "").split(",").map(key => {
        const [ticker, date] = key.split("|");
        return { ticker, date, before: complete
          ? { value: "0.1234", status: "available" } : null, after: null };
      });
      const tickers = Object.fromEntries(items.map(item => [item.ticker, {
        status: complete ? "ready" : "not_fetched", needed_start: "2026-01-01",
      }]));
      await route.fulfill({ json: { n: Number(url.searchParams.get("n")), items, tickers } });
    });
    await page.setViewportSize({ width: 900, height: 1000 });
    await page.goto("/");
    await homeRows(page);
    await expect.poll(() => posts).toBeGreaterThan(0);
    await pauseClock(page);
    // Keep the next rows' response pending so the effect sees the old placeholder tickers.
    hold = true;
    const beforeScroll = reads;
    await page.evaluate(() => window.scrollBy(0, 1500));
    await advance(page, 3, false);
    expect(reads).toBeGreaterThan(beforeScroll);
    await page.evaluate(() => window.scrollTo(0, 0));
    await advance(page, 3, false);
    hold = false;
    release();
    await advance(page, 130);
    const note = page.locator("[data-wait-note]");
    await expect(note).not.toContainText(text("ui.window.stalled"));
    await expect(note).toContainText(text("ui.window.request_failed").replace("{{status}}", "503"));
    const stopped = reads;
    await advance(page, 60);
    expect(reads).toBe(stopped);
    // New window data may ask again: changing n and returning does not poison the old key.
    const beforeDataChange = posts;
    await page.evaluate(() => {
      history.pushState({}, "", "?n=10");
      dispatchEvent(new PopStateEvent("popstate"));
    });
    await advance(page, 3);
    await expect.poll(() => posts).toBeGreaterThan(beforeDataChange);
    const changedPosts = posts;
    await page.evaluate(() => {
      history.pushState({}, "", "?n=5");
      dispatchEvent(new PopStateEvent("popstate"));
    });
    await advance(page, 3);
    await expect.poll(() => posts).toBeGreaterThan(changedPosts);
    await expect(note).toContainText(text("ui.window.request_failed").replace("{{status}}", "503"));
    await page.screenshot({ path: test.info().outputPath("failed-prices-stopped.png") });
    const failedPosts = posts;
    complete = true;
    await note.getByRole("button", { name: text("ui.view.retry") }).click();
    await advance(page, 3);
    await expect.poll(() => posts).toBeGreaterThan(failedPosts);
    await expect(note).toHaveCount(0);
    await expect(page.locator("main")).toContainText("+12.3%");
    await page.screenshot({ path: test.info().outputPath("failed-prices-recovered.png") });
  });
});

test("overview: one notice retries both quotes and trade windows", async ({ page, text }) => {
  const response = await page.request.get("/api/v1/insider/overview");
  const overview = await response.json();
  await page.clock.install({ time: new Date(sample.clock) });
  let prices = 0;
  let quotes = 0;
  await page.route("**/api/v1/insider/prices", async route => {
    prices += 1;
    await route.fulfill({ json: { requested: [], batch_ids: [] } });
  });
  await page.route("**/api/v1/insider/quotes", async route => {
    quotes += 1;
    await route.fulfill({ json: { requested: [], batch_ids: [] } });
  });
  await page.route("**/api/v1/insider/overview?**", async route => {
    await route.fulfill({ json: {
      ...overview, quote_symbols: ["DEMO"], quotes_pending: 1,
      price_keys: [{ ticker: "DEMO", date: "2026-10-08", issuer_id: "0000000123" }],
    } });
  });
  await page.route("**/api/v1/insider/windows?**", async route => {
    await route.fulfill({ json: { n: 5, items: [], tickers: {
      DEMO: { status: "not_fetched", needed_start: "2026-01-01" },
    } } });
  });
  await page.goto("/insiders");
  await expect.poll(() => prices).toBe(1);
  await pauseClock(page);
  await advance(page, 125);
  const note = page.locator("[data-wait-note]");
  await expect(note).toHaveCount(1);
  await expect(note).toContainText(text("ui.window.stalled"));
  const before = { prices, quotes };
  await note.getByRole("button", { name: text("ui.view.retry") }).click();
  await advance(page, 3);
  expect(prices).toBeGreaterThan(before.prices);
  expect(quotes).toBeGreaterThan(before.quotes);
  await expect(note).toHaveCount(0);
});

// In the session the chart's legend names today's price, a line more on a phone: measure after it.
const todayAnswered = (page: Page) => page.waitForResponse("**/api/v1/prices/today")
  .then((response) => response.finished());

for (const [name, href] of [
  ["company", "/companies/0000000123?tab=insider"], ["person", "/people/0000000456"],
]) {
  test(`${name}: a mobile wait notice keeps the chart and table in place`, async ({ page }) => {
    oneLanguage();
    await page.setViewportSize({ width: 390, height: 844 });
    await page.clock.install({ time: new Date(sample.clock) });
    let complete = false;
    await page.route("**/api/v1/insider/windows?**", async route => {
      await route.fulfill({ json: { n: 5, items: [], tickers: {
        // Keep the header's ticker-confirmation badge independent of price readiness.
        DEMO: { status: complete ? "ready" : "fetching", confirmed: true },
      } } });
    });
    const today = todayAnswered(page);
    await page.goto(href);
    const table = tradesOf(page, name);
    await expect(table).toBeVisible();
    await today;
    await pauseClock(page);
    await advance(page, 100);
    const top = await table.evaluate(row => row.getBoundingClientRect().top);
    const note = page.locator("[data-wait-note]");
    await advance(page, 25);
    await expect(note).toBeVisible();
    expect(await table.evaluate(row => row.getBoundingClientRect().top)).toBe(top);
    await page.screenshot({ path: test.info().outputPath(`${name}-mobile-wait.png`) });
    complete = true;
    await advance(page, 30);
    await expect(note).toHaveCount(0);
    expect(await table.evaluate(row => row.getBoundingClientRect().top)).toBe(top);
  });
}


test.describe("inline price notices", () => {
  // Only this deliberately aborted price POST is allowed to fail.
  test.use({ tolerated: [/net::ERR_FAILED.*(?:insider\/prices|$)/] });
  for (const [name, href] of [
    ["company", "/companies/0000000123?tab=insider"], ["person", "/people/0000000456"],
  ]) {
    for (const width of [1440, 1366, 390]) {
      test(`${name}: ${width}px offline and stalled notices keep the table in place`,
        async ({ page, text }, info) => {
        await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
        await page.clock.install({ time: new Date(sample.clock) });
        let stage = "offline";
        let release = () => {};
        const blocked = new Promise<void>(resolve => { release = resolve; });
        await page.route("**/api/v1/insider/prices", async route => {
          if (stage === "offline") {
            await blocked;
            await route.abort("failed");
          } else await route.fulfill({ json: { requested: [], batch_ids: [] } });
        });
        await page.route("**/api/v1/insider/windows?**", async route => {
          await route.fulfill({ json: { n: 5, items: [], tickers: {
            DEMO: { status: stage === "offline" ? "not_fetched" : stage,
              needed_start: "2026-01-01", confirmed: true },
          } } });
        });
        const today = todayAnswered(page);
        await page.goto(href);
        const table = tradesOf(page, name);
        await expect(table).toBeVisible();
        // Loaded prices add the chart's source to its header; measure the table after that.
        await expect(page.locator("#chart canvas, [data-testid=entity-chart] canvas").first()).toBeVisible();
        await today;
        await pauseClock(page);
        // The price request stays unanswered until the table is measured.
        await advance(page, 3, false);
        // On the page: pressing the notice's button may scroll to it.
        const tableTop = () => table.evaluate(row => row.getBoundingClientRect().top + scrollY);
        const top = await tableTop();
        await page.screenshot({ path: info.outputPath(`${name}-${width}-idle.png`) });
        release();
        await advance(page, 3);
        const note = page.locator("[data-wait-note]");
        await expect(note).toContainText(text("ui.error.offline"));
        await page.screenshot({ path: info.outputPath(`${name}-${width}-offline.png`) });
        const failedTop = await tableTop();
        await info.attach("table-position", {
          body: JSON.stringify({ width, before: top, offline: failedTop }),
          contentType: "application/json",
        });
        expect.soft(failedTop, "Offline notice must not move the table").toBe(top);
        if (name === "company") {
          const geometry = (await note.boundingBox())!;
          const control = (await page.locator("[data-n-picker]").boundingBox())!;
          // Beside n, on its line.
          const retryBox = (await note.getByRole("button", { name: text("ui.view.retry") }).boundingBox())!;
          expect.soft(geometry.y).toBeGreaterThanOrEqual(control.y);
          expect.soft(geometry.y + geometry.height).toBeLessThanOrEqual(control.y + control.height);
          expect.soft(geometry.x + geometry.width).toBeLessThanOrEqual(width);
          expect.soft(geometry.height, "Long messages stay on one line").toBeLessThanOrEqual(20);
          expect.soft(retryBox.x).toBeGreaterThanOrEqual(control.x + control.width);
        } else {
          // Whole in the window, wherever the page is scrolled to, with its button.
          for (const part of [note, note.getByRole("button", { name: text("ui.view.retry") })]) {
            const box = (await part.boundingBox())!;
            expect.soft(box.x).toBeGreaterThanOrEqual(0);
            expect.soft(box.x + box.width).toBeLessThanOrEqual(width);
            expect.soft(box.y).toBeGreaterThanOrEqual(0);
            expect.soft(box.y + box.height).toBeLessThanOrEqual(page.viewportSize()!.height);
          }
        }
        await expect.soft(note.locator("[title]")).toHaveAttribute(
          "title", text("ui.error.offline"),
        );
        stage = "fetching";
        await note.getByRole("button", { name: text("ui.view.retry") }).click();
        await advance(page, 125);
        await expect(note).toContainText(text("ui.window.stalled"));
        expect(await tableTop()).toBe(top);
        await page.screenshot({ path: info.outputPath(`${name}-${width}-stalled.png`) });
        stage = "ready";
        await advance(page, 30);
        await expect(note).toHaveCount(0);
        expect(await tableTop()).toBe(top);
      });
    }
  }
});
