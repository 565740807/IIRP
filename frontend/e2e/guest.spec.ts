import { test, expect, homeRows, translated, sectionTab, sectionTabs, openMenu } from "./fixtures";
import type { Page } from "@playwright/test";

// The read-only guest entry: a second web process on the same test database, connected as the
// guest role (scripts/e2e_server.py).
test.use({ baseURL: process.env.IIRP_E2E_GUEST_URL ?? "http://127.0.0.1:18082" });

/** The POSTs that only read (the server marks them for guests): today's provisional bars. */
const READ_POSTS = [
  /^\/api\/v1\/prices\/today$/,
  /^\/api\/v1\/sectors\/rotation\/today$/,
  /^\/api\/v1\/analyses\/[^/]+\/today$/,
  /^\/api\/v1\/events\/analyses\/[^/]+\/today$/,
];
const OWNER_PAGES = ["/data", "/data/supplement", "/data/diagnostics"];

/** Each guest page and what shows once its first screen has loaded. */
const PAGES: [string, (page: Page) => Promise<void>][] = [
  ["/", homeRows],
  ["/insiders/latest", page => expect(page.locator("main [data-row-id]").first()).toBeVisible()],
  ["/insiders", page => expect(page.locator("main [data-insider-stats]")).toBeVisible()],
  ["/sectors", page => expect(page.locator("main [data-list] [data-row-id]").first()).toBeVisible()],
  ["/data", page => expect(page.locator("[data-guest-unavailable]")).toBeVisible()],
];

test("the guest top bar offers only the pages open to guests", async ({ page, text }) => {
  await page.goto("/");
  await homeRows(page);
  const header = page.locator("[data-scroll-header]");
  const links = header.locator("nav a");
  await expect(links.first()).toBeVisible();
  // Of the application's own sections, three; installed features add those with pages open to
  // guests (in their order, some perhaps under "More").
  const hrefs = await links.evaluateAll(items => items.map(item => item.getAttribute("href")));
  expect(hrefs.filter(href => ["/", "/insiders/latest", "/sectors", "/analysis/monthly", "/data"].includes(href!)))
    .toEqual(["/", "/sectors", "/insiders/latest"]);
  await expect(header.locator("[data-rail-toggle], [data-tasks-mark], [data-top-menu][data-mark]")).toHaveCount(0);
  await expect(page.locator("#watchlist-rail, [data-color-notice]")).toHaveCount(0);
  await expect(header.getByRole("radio", { name: "中文" })).toBeVisible();
  // The menu has the data's status and nothing of the owner's; its button only reads the status.
  const menu = await openMenu(page);
  await expect(menu.getByRole("button")).toHaveText([text("ui.refresh.status")]);
  await expect(menu.getByRole("link")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(header.locator("[data-guest-badge]")).toHaveText(text("ui.guest.badge"));
});

test("a section's tabs lead a guest to its pages; a linked analysis shows its own", async ({ page }) => {
  await page.goto("/sectors");
  const sectors = ["sectors_performance", "sectors_rotation", "sectors_calendar"];
  await expect(sectionTab(page, "sectors_performance")).toBeVisible();
  // A feature may add a view of its own among them.
  expect((await sectionTabs(page)).filter(key => sectors.includes(key!))).toEqual(sectors);
  await sectionTab(page, "sectors_rotation").click();
  await expect(page).toHaveURL(/\/sectors\?tab=rotation$/);
  await expect(sectionTab(page, "sectors_rotation")).toHaveAttribute("aria-current", "page");
  await page.goto("/analysis/calendar");
  await expect(sectionTab(page, "calendar")).toHaveAttribute("aria-current", "page");
  await expect(page.locator("[data-scroll-header] nav a[href^='/analysis/']")).toHaveCount(0);
  // The entry of a page that is not theirs keeps no head of a section.
  await page.goto("/data");
  await expect(page.locator("[data-section-head]")).toHaveCount(0);
});

test("pages the guest entry does not offer say so instead of loading", async ({ page, text }) => {
  const asked: string[] = [];
  page.on("request", request => asked.push(new URL(request.url()).pathname));
  for (const path of OWNER_PAGES) {
    await page.goto(path);
    const unavailable = page.locator("[data-guest-unavailable]");
    await expect(unavailable.getByRole("heading", { name: text("ui.guest.unavailable.title") })).toBeVisible();
    await expect(page.locator("[data-scroll-header] nav a[aria-current=page]")).toHaveCount(0);
  }
  // The owner's pages never start their reads.
  expect(asked.filter(path => /^\/api\/v1\/(system|batches|jobs|supplements|diagnostics|sec-contact)/.test(path)))
    .toEqual([]);
  await page.locator("[data-guest-unavailable]").getByRole("link", { name: text("ui.not_found.home") }).click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/");
  await homeRows(page);
});

test("loading the guest pages sends no writes", async ({ page }) => {
  const writes: string[] = [];
  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (request.method() !== "GET" && !READ_POSTS.some(pattern => pattern.test(path)))
      writes.push(`${request.method()} ${path}`);
  });
  for (const [path, loaded] of PAGES) {
    await page.goto(path);
    await loaded(page);
    // The owner's shell asks for fresh data as soon as a page opens; give such asks a moment.
    await page.waitForLoadState("networkidle");
  }
  await page.locator("header [data-guest-badge]").click();
  expect(writes).toEqual([]);
});

test("the guest entry refuses writes and the owner's reads with a message code", async ({ page }) => {
  const headers = { "X-IIRP-Client": "web" };
  // A guest without a VPN identity saves nothing: not even into a sandbox of their own.
  for (const [method, path, data, code] of [
    ["PUT", "/api/v1/display", { colors: { preset: "colorblind" } }, "guest.identity_required"],
    ["POST", "/api/v1/watchlist", { ticker: "DEMO" }, "guest.identity_required"],
    ["POST", "/api/v1/freshness/ensure", { reason: "manual" }, "guest.read_only"],
  ] as const) {
    const response = await page.request.fetch(path, { method, headers, data });
    expect(response.status(), `${method} ${path}`).toBe(403);
    expect((await response.json()).detail.code).toBe(code);
  }
  for (const path of ["/api/v1/system", "/api/v1/sec-contact"]) {
    const response = await page.request.get(path);
    expect(response.status(), path).toBe(403);
    expect((await response.json()).detail.code).toBe("guest.owner_only");
  }
  // Their watchlist is empty, never the owner's.
  const watchlist = await page.request.get("/api/v1/watchlist");
  expect(watchlist.status()).toBe(200);
  expect((await watchlist.json()).items).toEqual([]);
  expect((await (await page.request.get("/api/v1/access")).json()).guest).toBe(true);
});

for (const [width, height] of [[1366, 768], [2000, 1100]]) {
  test(`the guest mark explains itself and fits the top bar at ${width}px`, async ({ page, text }) => {
    await page.setViewportSize({ width, height });
    await page.goto("/");
    await homeRows(page);
    const badge = page.locator("header [data-guest-badge]");
    await expect(badge).toHaveText(text("ui.guest.badge"));
    // One line, inside the bar, and the page never scrolls sideways.
    const box = (await badge.boundingBox())!;
    expect(box.height).toBeLessThanOrEqual(30);
    expect(box.x + box.width).toBeLessThanOrEqual(width);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await badge.click();
    const about = page.locator("[data-guest-about]");
    await expect(about).toContainText(text("ui.guest.about_title"));
    await expect(about).toContainText(text("ui.guest.about"));
    const panel = (await about.boundingBox())!;
    expect(panel.x).toBeGreaterThanOrEqual(0);
    expect(panel.x + panel.width).toBeLessThanOrEqual(width);
    await translated(page);
  });

  test(`an unavailable page reads in full on one screen at ${width}px`, async ({ page, text }) => {
    await page.setViewportSize({ width, height });
    await page.goto("/data");
    const unavailable = page.locator("[data-guest-unavailable]");
    const title = unavailable.getByRole("heading", { name: text("ui.guest.unavailable.title") });
    await expect(title).toBeVisible();
    await expect(unavailable).toContainText(text("ui.guest.unavailable.description"));
    await expect(unavailable.getByRole("link", { name: text("ui.not_found.home") })).toBeVisible();
    // The title stays on one line; the whole notice is above the fold.
    const line = await title.evaluate(element => parseFloat(getComputedStyle(element).lineHeight));
    expect((await title.boundingBox())!.height).toBeLessThan(line * 1.5);
    expect((await unavailable.boundingBox())!.y + (await unavailable.boundingBox())!.height).toBeLessThanOrEqual(height);
    await translated(page);
  });
}
