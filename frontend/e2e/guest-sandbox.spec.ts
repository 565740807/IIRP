import { test, expect, sample, pauseClock, openSettings, openMenu } from "./fixtures";
import type { APIRequestContext, Page } from "@playwright/test";

// Guests known by their VPN login (``Tailscale-User-Login``, as the VPN's proxy adds it) keep a
// watchlist and colors of their own, apart from each other and from the owner, for three hours
// from their first save (scripts/e2e_server.py).
const GUEST_URL = process.env.IIRP_E2E_GUEST_URL ?? "http://127.0.0.1:18082";
const OWNER_URL = process.env.IIRP_E2E_BASE_URL ?? "http://127.0.0.1:18081";
test.use({ baseURL: GUEST_URL });

const LOGIN = "Tailscale-User-Login";
/** A company the owner does not watch (the owner's list is DEMO and SAMP). */
const COMPANY = "/companies/0000000125";
const TICKER = "TEST";

/** A login of this test's own, so tests on the same stack never share a sandbox. */
const login = (name: string) => `${name}-${test.info().testId}@example.test`;

async function as(page: Page, who: string | null) {
  await page.context().setExtraHTTPHeaders(who ? { [LOGIN]: who } : {});
}

const star = (page: Page) => page.locator(`[data-watch-star=${TICKER}]`);
const railRow = (page: Page) => page.locator(`#watchlist-rail [data-watch-row=${TICKER}]`);
const badge = (page: Page) => page.locator("header [data-guest-badge]");
const upColor = (page: Page) => page.evaluate(() =>
  getComputedStyle(document.documentElement).getPropertyValue("--up").trim());

/** The owner's list and colors, read on the owner's entry (requests without a VPN login). */
async function ownerState(owner: APIRequestContext) {
  const read = async (path: string) => (await owner.get(path)).json();
  const list = await read("/api/v1/watchlist");
  return { tickers: list.items.map((item: { ticker: string }) => item.ticker), colors: (await read("/api/v1/display")).colors };
}

/** A text with its clearing time, whatever the time. */
const clearing = (template: string) =>
  new RegExp(template.replace(/[.*+?^$()|[\]\\]/g, "\\$&").replace("{{time}}", ".+"));

test("a guest's watchlist and colors are theirs alone", async ({ page, text, playwright }) => {
  const ownerEntry = await playwright.request.newContext({ baseURL: OWNER_URL });
  const owner = await ownerState(ownerEntry);
  const first = login("a");
  await as(page, first);
  await page.goto(COMPANY);
  await expect(badge(page)).toHaveText(text("ui.guest.sandbox.badge_empty"));
  await star(page).click();
  await expect(star(page)).toHaveAttribute("aria-pressed", "true");
  await expect(railRow(page)).toBeVisible();
  // The first save starts the three hours: the top bar shows when they end.
  await expect(badge(page)).toHaveText(clearing(text("ui.guest.sandbox.badge")));
  await openSettings(page, text);
  const dialog = page.getByRole("dialog");
  // The theme, font, colors and the market strip only: no choice of the owner's other settings, no way to their page.
  await expect(dialog.getByRole("radiogroup")).toHaveCount(3);
  await expect(dialog.getByRole("link")).toHaveCount(0);
  const saved = page.waitForResponse(response => response.request().method() === "PUT"
    && response.url().endsWith("/api/v1/display"));
  await dialog.getByRole("radio", { name: new RegExp(text("ui.settings.colors.preset.colorblind")) }).click();
  expect((await saved).status()).toBe(200);
  await page.keyboard.press("Escape");
  await expect.poll(() => upColor(page)).toBe("#005ccc");

  // Another guest: none of it.
  await as(page, login("b"));
  await page.evaluate(() => localStorage.clear());
  await page.goto(COMPANY);
  await expect(star(page)).toHaveAttribute("aria-pressed", "false");
  await expect(badge(page)).toHaveText(text("ui.guest.sandbox.badge_empty"));
  await expect(page.locator("#watchlist-rail")).toBeVisible();
  // Nor the owner's list (DEMO, SAMP): B's panel is empty.
  await expect(page.locator("#watchlist-rail [data-watch-row]")).toHaveCount(0);
  await expect.poll(() => upColor(page)).not.toBe("#005ccc");

  // The owner: their own list and colors, as before.
  expect(await ownerState(ownerEntry)).toEqual(owner);
  await ownerEntry.dispose();

  // The first guest again: theirs are still there.
  await as(page, first);
  await page.goto(COMPANY);
  await expect(star(page)).toHaveAttribute("aria-pressed", "true");
  await expect(railRow(page)).toBeVisible();
  await expect.poll(() => upColor(page)).toBe("#005ccc");
});

test("a guest without an identity has no watchlist, star or settings", async ({ page, text }) => {
  await as(page, null);
  await page.goto(COMPANY);
  await expect(page.locator("[data-testid=overview-chart] canvas").first()).toBeVisible();
  await expect(badge(page)).toHaveText(text("ui.guest.badge"));
  await expect(page.locator("[data-watch-star]")).toHaveCount(0);
  await expect(page.locator("#watchlist-rail, header [data-rail-toggle]")).toHaveCount(0);
  const menu = await openMenu(page);
  await expect(menu.getByRole("button", { name: text("ui.settings.open"), exact: true })).toHaveCount(0);
  await page.keyboard.press("Escape");
  await page.goto("/insiders");
  await expect(page.locator("main [data-insider-stats]")).toBeVisible();
  await expect(page.locator("[data-watch-filter]")).toHaveCount(0);
});

test("a guest's saved data is gone once its three hours have passed", async ({ page, text, playwright }) => {
  const guest = login("a");
  await as(page, guest);
  await page.goto(COMPANY);
  await star(page).click();
  await expect(railRow(page)).toBeVisible();
  await expect(badge(page)).toHaveText(clearing(text("ui.guest.sandbox.badge")));
  await pauseClock(page);
  // Three hours and a minute later, by the database's clock.
  const ownerEntry = await playwright.request.newContext({ baseURL: OWNER_URL });
  const moved = await ownerEntry.post("/api/e2e/guest-sandbox/expire",
    { data: { login: guest }, headers: { "X-IIRP-Client": "web" } });
  expect((await moved.json()).moved).toBe(1);
  await ownerEntry.dispose();
  // The open page notices within a minute, without a reload (the clock runs on from there:
  // the reads that follow wait on timers too).
  await page.clock.runFor(61_000);
  await page.clock.resume();
  await expect(railRow(page)).toHaveCount(0);
  await expect(star(page)).toHaveAttribute("aria-pressed", "false");
  await expect(badge(page)).toHaveText(text("ui.guest.sandbox.badge_empty"));
  await page.reload();
  await expect(star(page)).toHaveAttribute("aria-pressed", "false");
  await expect(railRow(page)).toHaveCount(0);
});

test("loading pages as a guest with an identity saves nothing", async ({ page }) => {
  await as(page, login("a"));
  const writes: string[] = [];
  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (request.method() !== "GET" && !/\/today$/.test(path)) writes.push(`${request.method()} ${path}`);
  });
  for (const path of ["/", "/insiders", "/sectors", COMPANY]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
  }
  expect(writes).toEqual([]);
  expect((await (await page.request.get("/api/v1/access")).json()).sandbox).toBeNull();
});

/** The access read naming a sandbox that ends ``minutes`` after the page's clock. */
async function endingIn(page: Page, minutes: number) {
  const expires = new Date(Date.parse(sample.clock) + minutes * 60_000).toISOString();
  await page.route("**/api/v1/access", route => route.fulfill({ json: {
    guest: true, identity: true, sandbox: { expires_at: expires } } }));
}

test("a guest reads that the owner has paused saving", async ({ page, text }) => {
  await as(page, login("a"));
  await page.route("**/api/v1/access", route => route.fulfill({ json: {
    guest: true, identity: true, paused: true, sandbox: null, limits: null } }));
  await page.goto("/");
  await badge(page).click();
  await expect(page.locator("[data-guest-about] [data-guest-paused]")).toHaveText(text("ui.guest.sandbox.paused"));
});

for (const width of [1366, 2000]) {
  test(`the clearing time fits the top bar at ${width}px`, async ({ page, text }) => {
    await page.setViewportSize({ width, height: width === 2000 ? 1100 : 768 });
    await as(page, login("a"));
    await endingIn(page, 150);
    await page.goto("/");
    await expect(badge(page)).toHaveText(clearing(text("ui.guest.sandbox.badge")));
    const box = (await badge(page).boundingBox())!;
    expect(box.height).toBeLessThanOrEqual(30);
    expect(box.x + box.width).toBeLessThanOrEqual(width);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await badge(page).click();
    const about = page.locator("[data-guest-about]");
    await expect(about).toContainText(text("ui.guest.sandbox.about"));
    await expect(about.locator("[data-guest-clears]")).toHaveText(clearing(text("ui.guest.sandbox.clears_at")));
    await page.screenshot({ path: test.info().outputPath(`guest-badge-${width}.png`) });
  });
}

test("the last ten minutes say when the saved data is cleared", async ({ page, text }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await as(page, login("a"));
  await endingIn(page, 5);
  await page.goto("/");
  const strip = page.locator("[data-sandbox-ending]");
  await expect(strip).toContainText(clearing(text("ui.guest.sandbox.ending")));
  // One line above the top bar, moving the page down rather than covering it.
  const [stripBox, header] = [(await strip.boundingBox())!, (await page.locator("[data-scroll-header]").boundingBox())!];
  expect(stripBox.y + stripBox.height).toBeLessThanOrEqual(header.y + 1);
  expect(stripBox.height).toBeLessThanOrEqual(40);
  await page.screenshot({ path: test.info().outputPath("guest-ending.png") });
  await strip.getByRole("button", { name: text("ui.guest.sandbox.ending_dismiss") }).click();
  await expect(strip).toHaveCount(0);
});

/**
 * A stock with nothing saved. Its page shows it to a guest who watches it, and then asks for
 * six months of prices; to anyone else it is an unknown code.
 */
const NEW_STOCK = "/market/NEWQ";
const DETAIL = "/api/v1/market/NEWQ";
const HISTORY = `${DETAIL}/history`;
const STATE = "**/api/v1/guest/requests/*";

/** Puts the new stock on this guest's own watchlist. */
async function watchNew(page: Page, who: string) {
  const added = await page.request.post("/api/v1/watchlist",
    { data: { ticker: "NEWQ" }, headers: { [LOGIN]: who, "X-IIRP-Client": "web" } });
  expect(added.status()).toBe(200);
}

test("a guest's request for a new stock's prices is theirs alone", async ({ page, text, playwright }) => {
  await as(page, login("a"));
  await watchNew(page, login("a"));
  const asked = page.waitForResponse(response => new URL(response.url()).pathname === HISTORY);
  await page.goto(NEW_STOCK);
  // The request is kept for the worker (202 naming it), not refused.
  const answer = await asked;
  expect(answer.status()).toBe(202);
  const id = answer.headers()["x-iirp-guest-request"];
  expect(id).toBeTruthy();
  // Carried out, it plans the fetch: the page says so, as the owner's page would.
  await expect(page.getByText(text("ui.market_detail.fetching"))).toBeVisible();
  await expect.poll(async () => (await (await page.request.get(`/api/v1/guest/requests/${id}`)).json()).status)
    .toBe("done");
  // Neither another guest nor the owner can read it.
  for (const [url, headers] of [[GUEST_URL, { [LOGIN]: login("b") }], [OWNER_URL, {}]] as const) {
    const other = await playwright.request.newContext({ baseURL: url, extraHTTPHeaders: headers });
    expect((await other.get(`/api/v1/guest/requests/${id}`)).status()).toBe(404);
    await other.dispose();
  }
});

test("a guest without an identity asks for nothing on a new stock's page", async ({ page }) => {
  await as(page, null);
  // The page as it reads for a guest who watches the stock: its prices not fetched yet.
  const watcher = login("a");
  await watchNew(page, watcher);
  await page.route(url => url.pathname === DETAIL, async route => route.fulfill({
    response: await route.fetch({ headers: { ...route.request().headers(), [LOGIN]: watcher } }) }));
  const writes: string[] = [];
  page.on("request", request => {
    if (request.method() !== "GET") writes.push(new URL(request.url()).pathname);
  });
  await page.goto(NEW_STOCK);
  await expect(page.locator("main h1")).toContainText("NEWQ");
  await page.waitForLoadState("networkidle");
  expect(writes.filter(path => !/\/today$/.test(path))).toEqual([]);
  await expect(page.locator("[data-refresh-button]")).toHaveCount(0);
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("a guest's refused request says why", async ({ page, text }) => {
  await as(page, login("a"));
  await watchNew(page, login("a"));
  await page.route(STATE, route => route.fulfill({ json: {
    id: "refused", kind: "history", status: "refused", reply: null, created_at: sample.clock,
    finished_at: sample.clock, message: { code: "guest.daily_limit", params: { limit: 30 } } } }));
  await page.goto(NEW_STOCK);
  await expect(page.getByText(text("guest.daily_limit").replace("{{limit}}", "30"))).toBeVisible();
});

test("a guest's request on its way shows in the guest mark", async ({ page, text }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await as(page, login("a"));
  await watchNew(page, login("a"));
  // The worker has not reached any of them yet: the history request, and in market hours the
  // watchlist's request for today's quotes.
  await page.route(STATE, route => route.fulfill({ json: {
    id: "waiting", kind: "history", status: "queued", reply: null, message: null,
    created_at: sample.clock, finished_at: null } }));
  const requests = new Set<string>();
  let history = false;
  page.on("response", response => {
    const id = response.headers()["x-iirp-guest-request"];
    if (!id) return;
    requests.add(id);
    history ||= new URL(response.url()).pathname === HISTORY;
  });
  await page.goto(NEW_STOCK);
  await expect(page.getByText(text("ui.market_detail.fetching"))).toBeVisible();
  // The page may show its fetching state before the history response's event is handled.
  await expect.poll(() => history).toBe(true);
  await badge(page).click();
  const about = page.locator("[data-guest-about]");
  await expect(async () => {
    const count = requests.size;
    await expect(about.locator("[data-guest-waiting]")).toHaveText(count === 1
      ? text("ui.guest.sandbox.waiting_one")
      : text("ui.guest.sandbox.waiting_other").replace("{{count}}", String(count)), { timeout: 1_000 });
  }).toPass();
  await expect(about.locator("[data-guest-limits]")).toHaveText(text("ui.guest.sandbox.limits")
    .replace("{{new_tickers}}", "30").replace("{{sec}}", "5").replace("{{daily}}", "100")
    .replace("{{at_once}}", "3"));
  await page.screenshot({ path: test.info().outputPath("guest-waiting.png") });
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

/** Reads on the other entries: another guest, and the owner. */
async function others(playwright: { request: { newContext: (options: object) => Promise<APIRequestContext> } }) {
  return [
    await playwright.request.newContext({ baseURL: GUEST_URL, extraHTTPHeaders: { [LOGIN]: login("b") } }),
    await playwright.request.newContext({ baseURL: OWNER_URL }),
  ] as const;
}

/** The analysis a page shows: ``id`` on the seasonal pages, ``a`` on the event pages. */
const analysisId = (page: Page, name = "id") => new URL(page.url()).searchParams.get(name);

test("a guest with an identity starts an analysis of their own", async ({ page, text, playwright }) => {
  await as(page, login("a"));
  await page.goto("/");
  await expect(page.locator("[data-scroll-header] nav a[href^='/analysis/']")).toHaveCount(1);
  await page.goto("/analysis/monthly");
  await page.getByRole("textbox", { name: text("ui.analysis.form.tickers"), exact: true }).fill("DEMO");
  const asked = page.waitForResponse(response => new URL(response.url()).pathname === "/api/v1/analyses"
    && response.request().method() === "POST");
  await page.getByRole("button", { name: text("ui.analysis.form.run"), exact: true }).click();
  // Kept for the worker (202 naming the request); once carried out the page opens the analysis.
  const answer = await asked;
  expect(answer.status()).toBe(202);
  expect(answer.headers()["x-iirp-guest-request"]).toBeTruthy();
  await expect.poll(() => analysisId(page)).not.toBeNull();
  const id = analysisId(page)!;
  expect((await page.request.get(`/api/v1/analyses/${id}`)).status()).toBe(200);
  expect((await (await page.request.get("/api/v1/analyses")).json()).items
    .map((item: { id: string }) => item.id)).toEqual([id]);
  // Neither another guest nor the owner's list has it.
  const [other, owner] = await others(playwright);
  expect((await other.get(`/api/v1/analyses/${id}`)).status()).toBe(404);
  expect((await (await owner.get("/api/v1/analyses")).json()).items
    .map((item: { id: string }) => item.id)).not.toContain(id);
  await other.dispose();
  await owner.dispose();
});

test("a guest's event list and its analysis are theirs alone", async ({ page, text, playwright }) => {
  await as(page, login("a"));
  await page.goto("/analysis/events");
  // Without saved lists the paste step is open.
  await page.getByLabel(text("ui.events.paste.label"), { exact: true }).fill(JSON.stringify({ events: [
    { ticker: "DEMO", date: "2024-06-10", session: "during", name: "SYNTHETIC keynote" }] }));
  const analyzed = page.waitForResponse(response => /\/api\/v1\/events\/sets\/[^/]+\/analyses$/
    .test(new URL(response.url()).pathname));
  const run = page.getByRole("button", { name: text("ui.events.paste.save_analyze"), exact: true });
  await expect(run).toBeEnabled();
  await run.click();
  // The list is saved in the sandbox; its analysis is the guest's request.
  expect((await analyzed).status()).toBe(202);
  await expect.poll(() => analysisId(page, "a")).not.toBeNull();
  const sets = (await (await page.request.get("/api/v1/events/sets")).json()).items;
  expect(sets.map((item: { title: string }) => item.title)).toHaveLength(1);
  const [other, owner] = await others(playwright);
  expect((await (await other.get("/api/v1/events/sets")).json()).items).toEqual([]);
  expect((await other.get(`/api/v1/events/sets/${sets[0].id}`)).status()).toBe(404);
  expect((await other.get(`/api/v1/events/analyses/${analysisId(page, "a")}`)).status()).toBe(404);
  expect((await (await owner.get("/api/v1/events/sets")).json()).items
    .map((item: { id: string }) => item.id)).not.toContain(sets[0].id);
  await other.dispose();
  await owner.dispose();
});

test("a guest's earnings tab has no date import and the prompt is only to copy", async ({ page, text }) => {
  await as(page, login("a"));
  await page.goto("/analysis/earnings");
  await expect(page.getByLabel(text("ui.events.paste.label"), { exact: true })).toBeAttached();
  await expect(page.getByText(text("ui.events.dates.default_method"))).toHaveCount(0);
  await page.getByRole("button", { name: text("ui.ai.prompt.view"), exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: text("ui.ai.prompt.copy") })).toBeVisible();
  await expect(dialog.getByRole("button", { name: text("ui.ai.prompt.edit"), exact: true })).toHaveCount(0);
});

test("a guest without an identity reads an analysis but starts none", async ({ page, text }) => {
  await as(page, null);
  const writes: string[] = [];
  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (request.method() !== "GET" && !/\/today$/.test(path)) writes.push(`${request.method()} ${path}`);
  });
  await page.goto("/");
  await expect(page.locator("[data-scroll-header] nav a[href^='/analysis/']")).toHaveCount(0);
  for (const path of ["/analysis/monthly", "/analysis/events"]) {
    await page.goto(path);
    await expect(page.locator("[data-read-only-conditions]")).toHaveText(text("ui.guest.analysis_read_only"));
    await expect(page.getByRole("button", { name: text("ui.analysis.form.run"), exact: true })).toHaveCount(0);
    await page.waitForLoadState("networkidle");
  }
  expect(writes).toEqual([]);
});

for (const width of [1366, 2000]) {
  test(`the read-only analysis note fits its panel at ${width}px`, async ({ page, text }) => {
    await page.setViewportSize({ width, height: width === 2000 ? 1100 : 768 });
    await as(page, null);
    await page.goto("/analysis/monthly");
    const note = page.locator("[data-read-only-conditions]");
    await expect(note).toHaveText(text("ui.guest.analysis_read_only"));
    const [box, panel] = [(await note.boundingBox())!, (await note.locator("..").boundingBox())!];
    expect(box.x + box.width).toBeLessThanOrEqual(panel.x + panel.width + 1);
    expect(box.height).toBeLessThanOrEqual(80);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });
}

for (const width of [1366, 2000]) {
  test(`a guest's empty watchlist and earnings prompt say what holds for guests at ${width}px`, async ({ page, text }) => {
    await page.setViewportSize({ width, height: width === 2000 ? 1100 : 768 });
    await as(page, login("a"));
    await page.goto("/");
    const empty = page.locator("#watchlist-rail [data-watchlist-empty]");
    // Nothing a guest watches is kept long-term.
    await expect(empty).toContainText(text("ui.watchlist.rail.empty_prices_guest"));
    await expect(empty).not.toContainText(text("ui.watchlist.rail.empty_prices"));
    const box = (await empty.boundingBox())!;
    const rail = (await page.locator("#watchlist-rail").boundingBox())!;
    expect(box.x + box.width).toBeLessThanOrEqual(rail.x + rail.width + 1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    // Fetching earnings dates is the owner's: the prompt is a guest's way in, not an option.
    await page.goto("/analysis/earnings");
    await expect(page.getByText(text("ui.events.step.prompt"), { exact: true })).toBeVisible();
    await expect(page.getByText(text("ui.events.dates.ai_optional"), { exact: true })).toHaveCount(0);
  });
}
