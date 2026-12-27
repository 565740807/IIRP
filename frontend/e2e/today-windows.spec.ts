import type { Page } from "@playwright/test";
import { test, expect, sample } from "./fixtures";

// The weekend clock has no session today; the intraday and after-close clocks do.
const weekend = new Date(sample.clock).getUTCDay() % 6 === 0;
const afterClose = !weekend && new Date(sample.clock).getUTCHours() >= 20;
const day = sample.clock.slice(0, 10);
const state = afterClose ? "closing" : "intraday";
const block = (status: string, at: string | null = null) => ({
  status, date: day, state: at, reason: null, refresh_seconds: 120, hold_until: null,
  quoted_at: status === "included" ? `${day}T14:58:00Z` : null,
});
const events = `/analysis/events?a=${sample.event_dates}`;
const eventRead = new RegExp(`/api/v1/events/analyses/${sample.event_dates}(\\?|$)`);
const eventToday = new RegExp(`/api/v1/events/analyses/${sample.event_dates}/today(\\?|$)`);

type Row = { windows: Record<string, Record<string, unknown>>; path: Record<string, unknown>[] };
type Ticker = { result: { rows: Row[] } | null };

/** The first event with its after window and last path point ending today. */
const provisionalRow = (row: Row): Row => ({
  ...row,
  windows: { ...row.windows,
    after: { ...row.windows.after, status: "provisional", value: "0.0123" } },
  path: row.path.map((point, index) => index === row.path.length - 1
    ? { ...point, provisional: true } : point),
});

/** The event analysis as the server reads it with today (``status``). */
async function eventsWithToday(page: Page, status: string, at: string | null) {
  const posts: string[] = [];
  await page.route(eventRead, async (route) => {
    const view = await (await route.fetch()).json();
    const today = block(status === "none" ? "none" : "excluded");
    await route.fulfill({ json: { ...view, today } });
  });
  await page.route(eventToday, async (route) => {
    posts.push(route.request().method());
    const url = `/api/v1/events/analyses/${sample.event_dates}`;
    const view = await (await page.request.get(url)).json();
    const tickers = view.tickers.map((item: Ticker) => !item.result ? item : {
      ...item,
      result: { ...item.result,
        rows: item.result.rows.map((row, index) => index ? row : provisionalRow(row)) },
    });
    await route.fulfill({ json: { ...view, tickers, today: block(status, at) } });
  });
  return posts;
}

/** The rotation as read with today (``status``) through the POST, without it through the GET. */
async function rotationWithToday(page: Page, status: string, at: string | null) {
  const posts: string[] = [];
  await page.route("**/api/v1/sectors/rotation?**", async (route) => {
    const view = await (await route.fetch()).json();
    const today = block(status === "none" ? "none" : "excluded");
    await route.fulfill({ json: { ...view, today } });
  });
  await page.route("**/api/v1/sectors/rotation/today?**", async (route) => {
    posts.push(route.request().method());
    const query = new URL(route.request().url()).search;
    const view = await (await page.request.get(`/api/v1/sectors/rotation${query}`)).json();
    await route.fulfill({ json: { ...view, today: block(status, at) } });
  });
  return posts;
}

test("an event analysis includes today by default and marks the provisional window", async ({
  page, text,
}) => {
  test.skip(weekend, "no session today");
  const posts = await eventsWithToday(page, "included", state);
  await page.goto(events);
  const line = page.locator("[data-today-line]");
  await expect(line).toHaveAttribute("data-today-line", "included");
  await expect(line).toContainText(afterClose ? text("ui.today.closing")
    : text("ui.today.intraday").replace("{{time}}", "10:58 ET"));
  await expect(page.locator("#e-events [data-provisional]")).toHaveCount(1);
  expect(posts).toEqual(posts.map(() => "POST"));
  expect(posts.length).toBeGreaterThan(0);
  await page.locator("[data-today-switch]").click();
  await expect(line).toHaveAttribute("data-today-line", "off");
  await expect(page.locator("#e-events [data-provisional]")).toHaveCount(0);
  // The same choice as the research pages, remembered in this browser.
  expect(await page.evaluate(() => localStorage.getItem("iirp.research.today"))).toBe("false");
  const asked = posts.length;
  await page.reload();
  await expect(line).toHaveAttribute("data-today-line", "off");
  expect(posts.length).toBe(asked);
});

test("an event analysis without a window reaching today has no today line", async ({ page }) => {
  // The real server: the synthetic event's windows end weeks before today.
  const posts: string[] = [];
  page.on("request", (request) => {
    if (eventToday.test(request.url())) posts.push(request.url());
  });
  const url = `/api/v1/events/analyses/${sample.event_dates}`;
  const view = await (await page.request.get(url)).json();
  expect(view.today.status).toBe("none");
  await page.goto(events);
  await expect(page.locator("#e-events")).toBeVisible();
  await expect(page.locator("[data-today-line]")).toHaveCount(0);
  expect(posts).toEqual([]);
});

test("once today's daily bar is saved the event analysis reads as it is", async ({ page }) => {
  test.skip(!afterClose, "after the close only");
  const after = await eventsWithToday(page, "none", null);
  await page.goto(events);
  await expect(page.locator("#e-events")).toBeVisible();
  await expect(page.locator("[data-today-line]")).toHaveCount(0);
  await expect(page.locator("[data-provisional]")).toHaveCount(0);
  expect(after).toEqual([]);
});

test("the rotation includes today by default and the switch is shared", async ({ page, text }) => {
  test.skip(weekend, "no session today");
  const posts = await rotationWithToday(page, "included", state);
  await page.goto("/sectors?tab=rotation");
  const line = page.locator("#r-summary [data-today-line]");
  await expect(line).toHaveAttribute("data-today-line", "included");
  await expect(line).toContainText(afterClose ? text("ui.today.closing")
    : text("ui.today.intraday").replace("{{time}}", "10:58 ET"));
  expect(posts.length).toBeGreaterThan(0);
  await page.locator("#r-summary [data-today-switch]").click();
  await expect(line).toHaveAttribute("data-today-line", "off");
  // Turned off here, the event analysis reads completed sessions only too.
  await eventsWithToday(page, "included", state);
  await page.goto(events);
  await expect(page.locator("[data-today-line]")).toHaveAttribute("data-today-line", "off");
});

test("on a day without a session the rotation adds nothing and asks for nothing", async ({
  page,
}) => {
  test.skip(!weekend, "the weekend clock only");
  const posts: string[] = [];
  page.on("request", (request) => {
    if (new URL(request.url()).pathname.endsWith("/rotation/today")) posts.push(request.url());
  });
  await page.goto("/sectors?tab=rotation");
  await expect(page.locator("#r-summary")).toBeVisible();
  await expect(page.locator("[data-today-line]")).toHaveCount(0);
  expect(posts).toEqual([]);
});

for (const [width, height] of [[1440, 900], [1366, 768]]) {
  test(`the today line fits the event and rotation pages at ${width}`, async ({ page }) => {
    test.skip(weekend, "no session today");
    await page.setViewportSize({ width, height });
    await eventsWithToday(page, "included", state);
    await rotationWithToday(page, "included", state);
    for (const [path, name] of [[events, "events"], ["/sectors?tab=rotation", "rotation"]]) {
      await page.goto(path);
      const line = page.locator("[data-today-line]").first();
      await expect(line).toHaveAttribute("data-today-line", "included");
      // The whole sentence shows on one line: not cut, not wrapped, and
      // the page does not scroll sideways.
      expect((await line.boundingBox())!.height).toBeLessThanOrEqual(40);
      const sentence = line.locator("span").first();
      expect((await sentence.boundingBox())!.height).toBeLessThanOrEqual(20);
      expect(await sentence.evaluate((node) => node.scrollWidth <= node.clientWidth)).toBe(true);
      const fits = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
      expect(fits).toBe(true);
      await page.screenshot({ path: test.info().outputPath(`today-${name}-${width}.png`) });
    }
    const tag = page.locator("#e-events [data-provisional]");
    await page.goto(events);
      await expect(tag).toHaveCount(1);
    const tagHeight = await tag.evaluate((node) => node.getBoundingClientRect().height);
    expect(tagHeight).toBeLessThanOrEqual(20);
    const shot = test.info().outputPath(`today-events-table-${width}.png`);
    await page.locator("#e-events").screenshot({ path: shot });
  });
}
