import type { Page } from "@playwright/test";
import { test, expect, sample } from "./fixtures";

// The weekend clock has no session today; the intraday and after-close clocks do.
const weekend = new Date(sample.clock).getUTCDay() % 6 === 0;
const afterClose = !weekend && new Date(sample.clock).getUTCHours() >= 20;
const day = sample.clock.slice(0, 10);
const block = (status: string, state: string | null = null) => ({
  status, date: day, state, reason: null, refresh_seconds: 120,
  quoted_at: status === "included" ? `${day}T14:58:00Z` : null,
});

/** The research as the server reads it with today added (``included``) or not possible. */
async function withToday(page: Page, status: string, state: string | null) {
  const posts: string[] = [];
  await page.route(`**/api/v1/analyses/${sample.monthly}`, async (route) => {
    const view = await (await route.fetch()).json();
    await route.fulfill({ json: { ...view, today: block(status === "none" ? "none" : "excluded") } });
  });
  await page.route(`**/api/v1/analyses/${sample.monthly}/today`, async (route) => {
    posts.push(route.request().method());
    const view = await (await page.request.get(`/api/v1/analyses/${sample.monthly}`)).json();
    await route.fulfill({ json: { ...view, today: block(status, state) } });
  });
  return posts;
}

test("a research includes today by default and the switch is remembered", async ({ page, text }) => {
  test.skip(weekend, "no session today");
  const posts = await withToday(page, "included", afterClose ? "closing" : "intraday");
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const line = page.locator("[data-today-line]");
  await expect(line).toHaveAttribute("data-today-line", "included");
  await expect(line).toContainText(afterClose ? text("ui.today.closing")
    : text("ui.today.intraday").replace("{{time}}", "10:58 ET"));
  expect(posts.length).toBeGreaterThan(0);
  await page.locator("[data-today-switch]").click();
  await expect(line).toHaveAttribute("data-today-line", "off");
  await expect(line).toContainText(text("ui.today.closed_only"));
  expect(await page.evaluate(() => localStorage.getItem("iirp.research.today"))).toBe("false");
  // Remembered in this browser: read again without today, and no request adds it.
  const asked = posts.length;
  await page.reload();
  await expect(line).toHaveAttribute("data-today-line", "off");
  expect(posts.length).toBe(asked);
  await page.locator("[data-today-switch]").click();
  await expect(line).toHaveAttribute("data-today-line", "included");
});

test("once today's daily bar is saved the research reads as it is", async ({ page }) => {
  test.skip(!afterClose, "after the close only");
  const posts = await withToday(page, "included", "closing");
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  await expect(page.locator("[data-today-line]")).toHaveAttribute("data-today-line", "included");
  await page.unrouteAll({ behavior: "ignoreErrors" });
  const after = await withToday(page, "none", null);
  await page.reload();
  await expect(page.locator("#a-heat tbody tr").first()).toBeVisible();
  await expect(page.locator("[data-today-line]")).toHaveCount(0);
  expect(after).toEqual([]);
  expect(posts.length).toBeGreaterThan(0);
});

test("an open research follows its replacement once a read with today finds it superseded", async ({ page }) => {
  test.skip(!afterClose, "after the close only");
  const next = "00000000-0000-4000-8000-0000000000f1";
  const saved = await (await page.request.get(`/api/v1/analyses/${sample.monthly}`)).json();
  const fresh = { ...saved.freshness, note: "freshness.cache_note", expired: false, superseded: false };
  const counts = { read: 0, today: 0, refresh: 0, next: 0 };
  // Made in the session: the saved research is not read again after the close.
  await page.route(`**/api/v1/analyses/${sample.monthly}`, async (route) => {
    counts.read += 1;
    await route.fulfill({ json: { ...saved, freshness: fresh, today: block("excluded") } });
  });
  // The first read includes today; the next finds the session's bars saved.
  await page.route(`**/api/v1/analyses/${sample.monthly}/today`, async (route) => {
    counts.today += 1;
    await route.fulfill({ json: counts.today === 1
      ? { ...saved, freshness: fresh, today: { ...block("included", "closing"), refresh_seconds: 1 } }
      : { ...saved, freshness: { ...fresh, superseded: true }, today: block("none") } });
  });
  const replacement = { ...saved, id: next, freshness: { ...fresh, note: "" }, today: block("none") };
  await page.route(`**/api/v1/analyses/${sample.monthly}/refresh*`, async (route) => {
    counts.refresh += 1;
    expect(new URL(route.request().url()).searchParams.get("force")).toBe("false");
    await route.fulfill({ json: replacement });
  });
  await page.route(`**/api/v1/analyses/${next}`, async (route) => {
    counts.next += 1;
    await route.fulfill({ json: replacement });
  });
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  await expect(page.locator("[data-today-line]")).toHaveAttribute("data-today-line", "included");
  await expect(page).toHaveURL(new RegExp(`id=${next}`), { timeout: 10_000 });
  await expect(page.locator("#a-heat tbody tr").first()).toBeVisible();
  await expect(page.locator("[data-today-line]")).toHaveCount(0);
  // Followed once: one refresh, the old research no longer asked for today or polled.
  await page.waitForTimeout(3_000);
  expect(counts.refresh).toBe(1);
  expect(counts.today).toBe(2);
  expect(counts.read).toBeLessThanOrEqual(3);
  expect(counts.next).toBeGreaterThanOrEqual(1);
  expect(counts.next).toBeLessThanOrEqual(2);
});

test("a read waiting for a newer quote keeps the last one with today", async ({ page, text }) => {
  test.skip(weekend || afterClose, "in the session only");
  const posts: number[] = [];
  await page.route(`**/api/v1/analyses/${sample.monthly}`, async (route) => {
    const view = await (await route.fetch()).json();
    await route.fulfill({ json: { ...view, today: block("excluded") } });
  });
  await page.route(`**/api/v1/analyses/${sample.monthly}/today`, async (route) => {
    posts.push(Date.now());
    const view = await (await page.request.get(`/api/v1/analyses/${sample.monthly}`)).json();
    // The first read includes today; later ones wait for a newer quote, read again in 3 s.
    const today = posts.length === 1 ? { ...block("included", "intraday"), refresh_seconds: 1 }
      : { ...block("waiting"), refresh_seconds: 3 };
    await route.fulfill({ json: { ...view, today } });
  });
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const line = page.locator("[data-today-line]");
  await expect(line).toHaveAttribute("data-today-line", "included");
  await expect.poll(() => posts.length, { timeout: 10_000 }).toBeGreaterThan(2);
  // The numbers and the quote time stay; a spinner says a newer quote is on its way.
  await expect(line).toHaveAttribute("data-today-line", "included");
  await expect(line).toContainText(text("ui.today.intraday").replace("{{time}}", "10:58 ET"));
  await expect(line.locator(".animate-spin, [class*='animate-spin']")).toHaveCount(1);
  await page.screenshot({ path: test.info().outputPath("today-held.png") });
});

test("this year's excess stays while the benchmark's quote refreshes", async ({ page }) => {
  test.skip(weekend || afterClose, "in the session only");
  const year = new Date(sample.clock).getUTCFullYear();
  const posts: boolean[] = [];
  const reference = async () => {
    const view = await (await page.request.get(`/api/v1/analyses/${sample.monthly}`)).json();
    return { ...view, params: { ...view.params, benchmark: "^GSPC" } };
  };
  await page.route(`**/api/v1/analyses/${sample.monthly}`, async (route) => {
    await route.fulfill({ json: { ...(await reference()), today: block("excluded") } });
  });
  await page.route(`**/api/v1/analyses/${sample.monthly}/today`, async (route) => {
    const view = await reference();
    // Every other read: the stock's newer quote came, the benchmark's is still on its way.
    const pending = posts.length % 2 === 1;
    posts.push(pending);
    for (const result of view.results)
      for (const period of result.data.periods)
        for (const candle of period.years.filter((item: { current?: boolean }) => item.current))
          Object.assign(candle, { end_date: day, change: "-0.0130", status: "in_progress",
            benchmark_change: pending ? null : "0.0010", excess: pending ? null : `-0.01${40 + posts.length}` });
    const today = { ...block("included", "intraday"), refresh_seconds: 1, references_pending: pending };
    await route.fulfill({ json: { ...view, today } });
  });
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const excess = page.locator(`#a-details [data-row-id="${year}"] [data-column=excess]`);
  await expect(excess).toHaveText(/^−1\.4\d%$/);
  // Every change of the row is watched: its excess never shows as missing.
  await page.evaluate((year) => {
    const state = window as unknown as { blanks: string[] };
    state.blanks = [];
    new MutationObserver(() => {
      const cell = document.querySelector(`#a-details [data-row-id="${year}"] [data-column=excess]`);
      if (!cell || !/\d/.test(cell.textContent ?? "")) state.blanks.push(cell?.textContent ?? "");
    }).observe(document.body, { subtree: true, childList: true, characterData: true });
  }, year);
  await expect.poll(() => posts.length, { timeout: 15_000 }).toBeGreaterThanOrEqual(5);
  expect(posts.filter(Boolean).length).toBeGreaterThanOrEqual(2);
  await expect(excess).toHaveText(/^−1\.\d+%$/);
  expect(await page.evaluate(() => (window as unknown as { blanks: string[] }).blanks)).toEqual([]);
  await expect(page.locator("[data-today-line]")).toHaveAttribute("data-today-line", "included");
});

test("on a day without a session nothing is added and nothing is asked for", async ({ page }) => {
  test.skip(!weekend, "the weekend clock only");
  const posts: string[] = [];
  page.on("request", (request) => {
    if (new URL(request.url()).pathname.endsWith("/today") && request.method() === "POST") posts.push(request.url());
  });
  const view = await (await page.request.get(`/api/v1/analyses/${sample.monthly}`)).json();
  expect(view.today.status).toBe("none");
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  await expect(page.locator("#a-heat tbody tr").first()).toBeVisible();
  await expect(page.locator("[data-today-line]")).toHaveCount(0);
  expect(posts).toEqual([]);
});

for (const [width, height] of [[1440, 900], [1366, 768]]) {
  test(`the today line stays on one line beside the price source at ${width}`, async ({ page }) => {
    test.skip(weekend, "no session today");
    await page.setViewportSize({ width, height });
    await withToday(page, "included", afterClose ? "closing" : "intraday");
    await page.goto(`/analysis/monthly?id=${sample.monthly}`);
    const line = page.locator("[data-today-line]");
    await expect(line).toHaveAttribute("data-today-line", "included");
    const box = (await line.boundingBox())!;
    expect(box.height).toBeLessThanOrEqual(32);
    // The whole sentence shows: not cut, not wrapped, and the page does not scroll sideways.
    expect(await line.locator("span").first().evaluate((node) => node.scrollWidth <= node.clientWidth)).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: test.info().outputPath(`today-line-${width}.png`) });
    await page.locator("[data-today-switch]").click();
    await expect(line).toHaveAttribute("data-today-line", "off");
    expect((await line.boundingBox())!.height).toBeLessThanOrEqual(32);
  });

  test(`the overview's month card marks today at ${width}`, async ({ page }) => {
    test.skip(weekend, "no session today");
    await page.setViewportSize({ width, height });
    await page.route("**/api/v1/securities/DEMO/seasonality", async (route) => {
      const data = await (await route.fetch()).json();
      await route.fulfill({ json: { ...data, today: block("included", afterClose ? "closing" : "intraday") } });
    });
    await page.goto("/companies/0000000123");
    const line = page.locator("[data-today-line]");
    await expect(line).toHaveAttribute("data-today-line", "included");
    expect(await line.locator("span").first().evaluate((node) => node.scrollWidth <= node.clientWidth)).toBe(true);
    // One line, as high as the head's other buttons.
    expect((await line.boundingBox())!.height).toBeLessThanOrEqual(34);
    await expect(page.locator("[data-month-next]")).toBeVisible();
    await page.locator("#month").screenshot({ path: test.info().outputPath(`today-month-card-${width}.png`) });
  });
}

test("this year's tile names the month that runs, whole", async ({ page, text }) => {
  const year = new Date(sample.clock).getUTCFullYear();
  await page.route(`**/api/v1/analyses/${sample.monthly}`, async (route) => {
    const view = await (await route.fetch()).json();
    for (const result of view.results)
      for (const period of result.data.periods)
        for (const candle of period.years.filter((item: { current?: boolean }) => item.current))
          Object.assign(candle, { status: "in_progress", change: "-0.0130",
            start_date: `${year}-01-02`, end_date: day });
    await route.fulfill({ json: { ...view, today: block("none") } });
  });
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const label = page.locator('[data-stat-tile="current"] > span').first();
  // "So far" within this year's month: the label names the year and the month, not the year to date.
  const pattern = text("ui.analysis.tile.current_progress_month")
    .replace("{{year}}", String(year)).replace("{{number}}", "\\d{1,2}").replace("{{month}}", "\\S+");
  await expect(label).toHaveText(new RegExp(`^${pattern}$`));
  expect(await label.evaluate((node) => node.scrollWidth <= node.clientWidth)).toBe(true);
  await page.screenshot({ path: test.info().outputPath("current-tile.png") });
});
