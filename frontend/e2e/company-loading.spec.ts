import path from "node:path";
import type { Page, Request } from "@playwright/test";
import { test, expect, output, sample, pageTitle, pauseClock } from "./fixtures";

const DEMO = "0000000123";
const SUMMARY = `/api/v1/companies/${DEMO}/insider-summary`;
const BLOCKS = ["chart", "insider-summary", "month", "insider", "heat"];
const OWN = BLOCKS.map((id) => `#${id}`);
const BUSY = { detail: { code: "http.database_busy", params: {} } };
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** The company whose overview a request reads, by CIK or code; null for any other request. */
function overviewId(url: URL) {
  const company = url.pathname.match(/^\/api\/v1\/companies\/(\d+)/);
  if (company) return company[1];
  const study = url.pathname.match(/^\/api\/v1\/securities\/([^/]+)\/seasonality$/);
  if (study) return study[1];
  if (url.pathname === "/api/v1/insider/bars") return url.searchParams.get("ticker");
  if (url.pathname === "/api/v1/insider/windows") return "windows";
  return null;
}
const overviewRead = (request: Request) => overviewId(new URL(request.url()));

/** Holds every overview read of the page for ``ms`` before it goes on; ``release`` lets all go. */
async function slowReads(page: Page, ms: number) {
  let release = () => {};
  const released = new Promise<void>((resolve) => { release = resolve; });
  await page.route((url) => overviewId(url) !== null,
    async (route) => {
      await Promise.race([wait(ms), released]);
      // A read of a page left meanwhile has gone.
      await route.continue().catch(() => undefined);
    });
  return release;
}

/**
 * Each overview block: "content", "moving" (a placeholder whose sweep runs), "still" (a
 * placeholder without it) or "empty".
 */
function blockStates(page: Page) {
  return page.locator("#chart, [data-card]").evaluateAll((blocks, ids) => {
    const sweeping = document.getAnimations().flatMap((animation) => {
      const effect = animation.effect as KeyframeEffect | null;
      return (animation as CSSAnimation).animationName === "shimmer"
        && animation.playState === "running" && effect?.pseudoElement === "::after"
        && effect.target ? [effect.target] : [];
    });
    return blocks.filter((block) => ids.includes(block.id)).map((block) => {
      const body = (block.id === "chart" ? block : block.lastElementChild) as HTMLElement;
      const waiting = body.querySelector("[data-loading]");
      const state = waiting
        ? (sweeping.some((target) => waiting.contains(target)) ? "moving" : "still")
        : body.querySelector("canvas, table, [role=grid], [data-insider-tile]") || body.innerText.trim()
          ? "content" : "empty";
      return [block.id, state];
    });
  }, BLOCKS);
}

async function openFromRail(page: Page) {
  const row = page.locator(`[data-watchlist-rail] a[href="/companies/${DEMO}"]`).first();
  await expect(row).toBeVisible();
  return row;
}

test("every overview block shows its content or a moving outline while reads are slow",
  async ({ page, text }) => {
  // The suite runs without motion; this one checks the motion.
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.goto("/");
  const row = await openFromRail(page);
  const board = await (await page.request.get("/api/v1/watchlist/board")).json();
  const watched = board.items.find((item: { ticker: string }) => item.ticker === "DEMO");
  const release = await slowReads(page, 3_000);
  try {
    await row.click();
    // From the moment the page's code has loaded (its own wait is the route's skeleton).
    await expect(page.locator("[data-layout=entity]")).toBeVisible();
    const opened = Date.now();
    // The code and name the side panel knows show while every read still waits.
    await expect(page.locator("[data-stock-code]")).toHaveText("DEMO", { timeout: 1_000 });
    await expect(pageTitle(page).locator("[data-slot=skeleton]")).toHaveCount(0);
    await expect(pageTitle(page))
      .toContainText(new RegExp(watched.name.split(" ")[0], "i"));
    const states: Record<string, string>[] = [];
    for (const at of [200, 1_500, 2_500]) {
      await wait(Math.max(0, opened + at - Date.now()));
      const now = Object.fromEntries(await blockStates(page));
      states.push(now);
      expect(Object.keys(now).sort(), `at ${at} ms`).toEqual([...BLOCKS].sort());
      for (const [id, state] of Object.entries(now)) {
        expect(["content", "moving"], `${id} at ${at} ms`).toContain(state);
      }
      // A second into the wait each waiting block says it is loading.
      const notes = page.locator(OWN.map((id) => `${id} [data-loading] [data-loading-note]`)
        .join());
      if (at >= 1_500) {
        expect(await notes.count()).toBe(await page.locator(OWN.map((id) => `${id} [data-loading]`)
          .join()).count());
        if (await notes.count()) await expect(notes.first()).toHaveText(text("ui.wait.loading"));
      } else expect(await notes.count()).toBe(0);
    }
    expect(states[0]["insider-summary"]).toBe("moving");
  } finally {
    release();
  }
  await expect(page.locator("#insider-summary [data-insider-tile]")).toHaveCount(2);
  await expect(page.locator(OWN.map((id) => `${id} [data-loading]`).join())).toHaveCount(0);
});

test.describe("a busy database", () => {
  test.use({ expectedApiFailures: [{ path: SUMMARY, status: 503 }] });
  test("is retried with a note, and only the last failure is an error", async ({ page, text }) => {
    test.setTimeout(90_000);
    let answers = 0;
    let busyAnswers = 2;
    await page.route((url) => url.pathname === SUMMARY, async (route) => {
      answers += 1;
      if (answers <= busyAnswers) await route.fulfill({ status: 503, json: BUSY });
      else await route.continue();
    });
    const alerts = () => page.locator("#insider-summary [role=alert], #insider [role=alert]")
      .count();
    await page.emulateMedia({ reducedMotion: "no-preference" });
    await page.goto(`/companies/${DEMO}`);
    const note = page.locator("#insider-summary [data-loading=busy] [data-loading-note]");
    await expect(note).toHaveText(text("ui.wait.busy").replace("{{attempt}}", "1"));
    await expect(page.locator("#insider [data-loading=busy]")).toBeVisible();
    // The outline keeps moving under the note.
    expect(Object.fromEntries(await blockStates(page))["insider-summary"]).toBe("moving");
    await expect(note).toHaveText(text("ui.wait.busy").replace("{{attempt}}", "2"),
      { timeout: 8_000 });
    expect(await alerts()).toBe(0);
    await expect(page.locator("#insider-summary [data-insider-tile]")).toHaveCount(2,
      { timeout: 8_000 });
    expect(await alerts()).toBe(0);
    expect(answers).toBe(3);
    // Busy at every try: the error comes after the last retry, with its own retry.
    answers = 0;
    busyAnswers = Infinity;
    await page.goto(`/companies/${DEMO}`);
    await expect(note).toHaveText(text("ui.wait.busy").replace("{{attempt}}", "1"));
    await wait(8_000);
    expect(await alerts()).toBe(0);
    await expect(page.locator("#insider-summary [role=alert]")).toBeVisible({ timeout: 15_000 });
    expect(answers).toBe(4);
    await expect(page.locator("#insider [role=alert]").getByRole("button")).toBeVisible();
    // The error stands in the middle of the block's room, not at its top over a blank.
    const [block, error] = await Promise.all([
      page.locator("#insider").boundingBox(), page.locator("#insider [data-block-error]")
        .boundingBox()]);
    expect(error!.height).toBeGreaterThan(block!.height / 2);
  });
});

test("a row rested on is read ahead: the page opens on it at once and marks only then",
  async ({ page }) => {
  const seen: { url: string; body: unknown }[] = [];
  page.on("request", (request) => {
    if (request.method() === "PUT" && request.url().includes("/seen")) {
      seen.push({ url: request.url(), body: request.postDataJSON() });
    }
  });
  // Hold the first-screen feed so idle prefetch cannot satisfy a hover assertion.
  // Release the drag module only after the pointer rests on a plain row: this used to
  // unmount the row's timer before its 150 ms dwell ended.
  let releaseFeed = () => {};
  let releaseRows = () => {};
  const feed = new Promise<void>((resolve) => { releaseFeed = resolve; });
  const rows = new Promise<void>((resolve) => { releaseRows = resolve; });
  await page.route((url) => url.pathname === "/api/v1/feed", async (route) => {
    await feed;
    // Leaving home may have canceled the held first-screen query.
    await route.continue().catch(() => undefined);
  });
  await page.route(/\/assets\/RailSortable-[^/]+\.js$/, async (route) => {
    await rows;
    await route.continue();
  });
  const studied = (code: string) => page.waitForResponse((response) =>
    new URL(response.url()).pathname === `/api/v1/securities/${code}/seasonality`);
  const asked: string[] = [];
  page.on("request", (request) => asked.push(new URL(request.url()).pathname));
  const sampPath = "/api/v1/companies/0000000124";
  await page.clock.install({ time: new Date(sample.clock) });
  try {
    await page.goto("/");
    const row = await openFromRail(page);
    await pauseClock(page);
    await expect(page.locator("[data-watch-handle]")).toHaveCount(0);
    const [, sampRead] = await Promise.all([
      page.waitForRequest((request) => new URL(request.url()).pathname === sampPath),
      studied("SAMP"),
      (async () => {
        await page.locator(`[data-watchlist-rail] a[href='/companies/0000000124']`)
          .first().hover();
        releaseRows();
        await expect(page.locator('[data-watch-handle="SAMP"]')).toBeVisible();
        await page.clock.runFor(149);
        expect(asked).not.toContain(sampPath);
        // Moving within the same link must keep the original dwell deadline.
        await page.locator('[data-watch-row="SAMP"] [data-watch-name]').hover();
        await page.clock.runFor(1);
      })(),
    ]);
    await sampRead.finished();
    const [history, demoRead] = await Promise.all([
      page.waitForResponse((response) =>
        new URL(response.url()).pathname === `/api/v1/companies/${DEMO}`),
      studied("DEMO"),
      (async () => {
        await row.hover();
        await page.clock.runFor(149);
        await page.locator('header > a[href="/"]').hover();
        await page.clock.runFor(1);
        expect(asked).not.toContain(`/api/v1/companies/${DEMO}`);
        // The keyboard's focus shares the delegated path and reads without a dwell.
        await row.focus();
      })(),
    ]);
    await demoRead.finished();
    await page.setViewportSize({ width: 1440, height: 1000 });
    const asOf = (await history.json()).data.as_of;
    expect(seen).toEqual([]);
    // Let route loading and chart initialization use the browser's normal frame loop.
    // Keep the home feed held: its own windows read is unrelated to the company's cache.
    await page.clock.resume();
    const reads: string[] = [];
    page.on("request", (request) => {
      if (overviewRead(request)) reads.push(request.url());
    });
    await row.click();
    // Once the page's own code has loaded (the route's wait), its content is there at once.
    await expect(page.locator("[data-layout=entity]")).toBeVisible();
    await expect(page.locator("#insider-summary [data-insider-tile]")).toHaveCount(2,
      { timeout: 300 });
    await expect(page.locator(OWN.map((id) => `${id} [data-loading]`).join())).toHaveCount(0);
    await expect(page.locator("[data-testid=overview-chart] canvas").first()).toBeVisible();
    await pauseClock(page);
    await page.clock.runFor(1_500);
    expect(reads).toEqual([]);
    // Opening it marks it seen up to the time of the read it shows.
    await expect.poll(() => seen.length).toBeGreaterThan(0);
    expect(seen.every((item) => item.url.includes("/watchlist/DEMO/seen"))).toBe(true);
    expect(seen[0].body).toEqual({ at: asOf });
  } finally {
    releaseRows();
    releaseFeed();
  }
});

/** Overview reads by company and time: when each started and ended, in page order. */
function recordReads(page: Page) {
  const log: { id: string; start: number; end?: number }[] = [];
  const cik: Record<string, string> = { DEMO: DEMO, SAMP: "0000000124" };
  page.on("request", (request) => {
    const id = overviewRead(request);
    if (id && id !== "windows") log.push({ id: cik[id] ?? id, start: Date.now() });
  });
  page.on("requestfinished", (request) => {
    const id = overviewRead(request);
    const entry = log.find((item) => item.id === (cik[id ?? ""] ?? id) && !item.end);
    if (entry) entry.end = Date.now();
  });
  return log;
}

test("the home page reads every watched company ahead, one at a time, and stops when hidden",
  async ({ page }) => {
  await slowReads(page, 400);
  const log = recordReads(page);
  await page.goto("/");
  await openFromRail(page);
  const order = await page.locator("[data-watchlist-rail] [data-watch-row]").evaluateAll(
    (rows) => rows.map((row) => row.getAttribute("href")?.split("/").pop()).filter(Boolean));
  await expect.poll(() => new Set(log.filter((item) => item.end).map((item) => item.id)).size,
    { timeout: 20_000 }).toBe(2);
  await expect.poll(() => log.every((item) => item.end), { timeout: 10_000 }).toBe(true);
  const [first, second] = order;
  const firstEnd = Math.max(...log.filter((item) => item.id === first).map((item) => item.end!));
  const secondStart = Math.min(...log.filter((item) => item.id === second)
    .map((item) => item.start));
  expect(secondStart).toBeGreaterThanOrEqual(firstEnd);
  // Hidden while the first company is read: the second is not.
  log.length = 0;
  await page.goto("/");
  await expect.poll(() => log.length, { timeout: 15_000 }).toBeGreaterThan(0);
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  const started = log[0].id;
  await wait(5_000);
  expect(log.filter((item) => item.id !== started)).toEqual([]);
});

test.describe("the home page's reads ahead and a busy database", () => {
  test.use({ expectedApiFailures: [{ path: `/api/v1/companies/${DEMO}`, status: 503 }] });
  test("stop at the first busy answer", async ({ page }) => {
    await page.route((url) => url.pathname === `/api/v1/companies/${DEMO}`,
      (route) => route.fulfill({ status: 503, json: BUSY }));
    const log = recordReads(page);
    await page.goto("/");
    await openFromRail(page);
    const order = await page.locator("[data-watchlist-rail] [data-watch-row]").evaluateAll(
      (rows) => rows.map((row) => row.getAttribute("href")?.split("/").pop()));
    test.skip(order[0] !== DEMO, "DEMO leads the synthetic watchlist");
    await expect.poll(() => log.length, { timeout: 15_000 }).toBeGreaterThan(0);
    await wait(5_000);
    // One busy answer, no retry and no other company read after it.
    expect(log.map((item) => item.id)).toEqual([DEMO]);
  });
});

test("a quiet minute on the home page reads the side panel no more than before", async ({
  page,
}) => {
  test.setTimeout(120_000);
  let board = 0;
  page.on("request", (request) => {
    if (new URL(request.url()).pathname === "/api/v1/watchlist/board") board += 1;
  });
  const log = recordReads(page);
  await page.goto("/");
  await openFromRail(page);
  const home = await (await page.request.get("/api/v1/home")).json();
  const period = (await (await page.request.get("/api/v1/watchlist/board")).json()).period;
  board = 0;
  const minute = 60_000;
  await wait(minute);
  // Its own poll while a session is open, and one read at each 30-second quote refresh point.
  const polls = period === "closed" ? 0
    : Math.floor(minute / (home.refresh.home_poll_seconds * 1000));
  expect(board).toBeLessThanOrEqual(polls + 3);
  // Two watched companies, each read once: at most six reads apiece, none read again.
  const byCompany: Record<string, typeof log> = {};
  for (const item of log) (byCompany[item.id] ??= []).push(item);
  expect(Object.keys(byCompany).sort()).toEqual([DEMO, "0000000124"]);
  for (const reads of Object.values(byCompany)) expect(reads.length).toBeLessThanOrEqual(6);
  test.info().annotations.push({ type: "reads", description: JSON.stringify({
    board, polls, period, prefetch: Object.fromEntries(Object.entries(byCompany)
      .map(([id, reads]) => [id, reads.length])) }) });
});

test("without motion the outline stands still and says it is loading", async ({ page, text }) => {
  // As the suite runs, and as a reader who asked for less motion sees it.
  await page.emulateMedia({ reducedMotion: "reduce" });
  const release = await slowReads(page, 3_000);
  try {
    await page.goto(`/companies/${DEMO}`);
    const waiting = page.locator("#insider-summary [data-loading]");
    await expect(waiting).toBeVisible();
    await expect(waiting.locator("[data-loading-note]")).toHaveText(text("ui.wait.loading"),
      { timeout: 500 });
    expect(await waiting.locator(".skeleton").first().evaluate(
      (node) => getComputedStyle(node, "::after").display)).toBe("none");
    for (const [id, state] of await blockStates(page)) {
      expect(["content", "still"], id).toContain(state);
    }
  } finally {
    release();
  }
});

test.describe("the waiting notes", () => {
  test.use({ expectedApiFailures: [[SUMMARY, "/api/v1/securities/DEMO/seasonality",
    "/api/v1/insider/bars"].map((failed) => ({ path: failed, status: 503 })), { option: true }] });
  test("fit every block at desktop widths", async ({ page, text }, info) => {
    test.setTimeout(60_000);
    // Each read of the summary, the study and the candles is busy once, then waits.
    let release = () => {};
    const released = new Promise<void>((resolve) => { release = resolve; });
    const answered = new Set<string>();
    const busyOnce = (url: URL) => /\/insider-summary|\/seasonality|\/insider\/bars/
      .test(url.pathname);
    await page.route(busyOnce, async (route) => {
      const key = new URL(route.request().url()).pathname;
      if (!answered.has(key)) {
        answered.add(key);
        await route.fulfill({ status: 503, json: BUSY });
      } else {
        await released;
        await route.continue().catch(() => undefined);
      }
    });
    try {
      for (const width of [1440, 1366]) {
        answered.clear();
        await page.setViewportSize({ width, height: 900 });
        await page.goto(`/companies/${DEMO}`);
        const busy = page.locator("[data-loading=busy] [data-loading-note]");
        await expect(busy.first()).toHaveText(text("ui.wait.busy").replace("{{attempt}}", "1"));
        await expect.poll(() => busy.count()).toBeGreaterThanOrEqual(4);
        const notes = page.locator("main [data-loading-note]");
        // All read at one moment: a note goes when its block's read is answered.
        const wide = await notes.evaluateAll((nodes) => nodes.filter((node) => {
          const box = node.getBoundingClientRect();
          const block = node.closest("#chart, [data-card], [data-topic]")!.getBoundingClientRect();
          const line = parseFloat(getComputedStyle(node).lineHeight);
          return !(node.scrollWidth <= node.clientWidth && box.left >= block.left
            && box.right <= block.right && box.height <= line + 6);
        }).map((node) => node.textContent));
        expect(wide, `at ${width}`).toEqual([]);
        if (width === 1440) {
          await page.screenshot({ path: path.join(output,
            `company-retrying-${width}-${info.project.name}.png`) });
        }
      }
      // The plain loading note, in a block still waiting (the candles wait behind the retry).
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.unroute(busyOnce);
      const slow = await slowReads(page, 20_000);
      try {
        await page.goto(`/companies/${DEMO}`);
        const notes = page.locator("main [data-loading-note]");
        await expect(notes.first()).toHaveText(text("ui.wait.loading"));
        for (const note of await notes.all()) {
          expect(await note.evaluate((node) => node.scrollWidth <= node.clientWidth)).toBe(true);
        }
        await page.screenshot({ path: path.join(output,
          `company-loading-1440-${info.project.name}.png`) });
      } finally {
        slow();
      }
    } finally {
      release();
    }
  });
});
