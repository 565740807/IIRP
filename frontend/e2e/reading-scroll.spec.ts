import type { Page } from "@playwright/test";
import { test, expect, sample, twoTickerInterval } from "./fixtures";

// The interval of one ticker fits one screen: two tickers add the box plot, and a lower
// window leaves room to scroll.
async function longInterval(page: Page) {
  await page.setViewportSize({ width: 1440, height: 600 });
  await twoTickerInterval(page);
}
const pages: [string, () => string, ((page: Page) => Promise<void>)?][] = [
  ["monthly", () => `/analysis/monthly?id=${sample.monthly}`],
  ["interval", () => `/analysis/interval?id=${sample.interval}`, longInterval],
  ["earnings", () => `/analysis/earnings?a=${sample.earnings}`],
  ["events", () => `/analysis/events?a=${sample.event_dates}`],
];
const end = (page: Page) => page.evaluate(() =>
  document.documentElement.scrollHeight - document.documentElement.clientHeight);
const position = (page: Page) => page.evaluate(() => Math.round(window.scrollY));
const frames = (page: Page, count: number) => page.evaluate(left => new Promise(done => {
  const step = (n: number) => (n ? requestAnimationFrame(() => step(n - 1)) : done(null));
  step(left);
}), count);
// The position once a smooth scroll has come to rest.
async function settled(page: Page) {
  let last = -1;
  await expect.poll(async () => last === (last = await position(page))).toBe(true);
  return last;
}
// Scroll a quarter of the way down, reload and wait until the page is back there.
async function reloadAt(page: Page, url: string) {
  await page.goto(url);
  await expect(page.locator("[data-result-headline]").first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  const start = Math.round(await end(page) / 4);
  expect(start).toBeGreaterThan(100);
  await page.evaluate(top => window.scrollTo({ top, behavior: "instant" }), start);
  await expect.poll(() => page.evaluate(top => Object.entries(sessionStorage).some(
    ([key, value]) => key.startsWith("iirp.scroll.") && value === String(top)), start))
    .toBe(true);
  await page.reload();
  await expect.poll(() => position(page)).toBe(start);
  return start;
}

// A reload returns to the reading position. Scrolling on from there while the rest of
// the page still loads keeps the new position; the restore does not pull it back. This
// holds for the wheel and for scrolls without an input event (dragging the scrollbar,
// find in page, a scrollIntoView), which a script scroll stands in for. Once the restore
// has ended, content loading above may still shift the position a little (scroll
// anchoring keeps what the reader sees in place); a pull back returns it to the start.
for (const [name, url, setup] of pages) {
  for (const mode of ["wheel", "script"] as const) {
    test(`${name}: after a reload a ${mode} scroll stays put while the page loads`, async ({
      page,
    }) => {
      await setup?.(page);
      const start = await reloadAt(page, url());
      const target = Math.round(await end(page) * 3 / 4);
      if (mode === "wheel") {
        await page.mouse.move(700, 500);
        await page.mouse.wheel(0, target - start);
        await expect.poll(() => position(page)).toBeGreaterThan(start + 50);
      } else {
        await page.evaluate(top => window.scrollTo({ top, behavior: "instant" }), target);
      }
      const moved = mode === "wheel" ? await settled(page) : target;
      expect(moved - start).toBeGreaterThan(200);
      await page.waitForLoadState("networkidle");
      await frames(page, 2);
      expect(Math.abs(await position(page) - moved)).toBeLessThan((moved - start) / 3);
    });
  }
}

// While the restore holds, the document can shrink below the reading position and grow
// back before the next frame, as when one answer replaces content with a shorter state
// and another fills it again. The browser clamps the position to the shorter end in
// between; that clamp is not a scroll, and the page returns to the reading position.
for (const [name, url, setup] of pages) {
  for (const change of ["hidden", "removed"] as const) {
    test(`${name}: after a reload content ${change} and put back within a frame keeps the position`,
      async ({ page }) => {
        await setup?.(page);
        const start = await reloadAt(page, url());
        await page.waitForLoadState("networkidle");
        const clamped = await page.evaluate(change => new Promise<number>(done => {
          const main = document.querySelector("main") as HTMLElement;
          const kept = document.createDocumentFragment();
          if (change === "hidden") main.style.display = "none";
          else kept.append(...main.childNodes);
          // Reading the position lays the page out, which clamps it.
          const at = Math.round(window.scrollY);
          setTimeout(() => {
            if (change === "hidden") main.style.display = "";
            else main.append(kept);
            done(at);
          }, 0);
        }), change);
        expect(clamped).toBeLessThan(start);
        await frames(page, 5);
        expect(await position(page)).toBe(start);
      });
  }
}

for (const list of ["home", "insiders"] as const) {
  test(`${list}: back from a company returns to the reading position`, async ({ page }) => {
    const { place, returnToList } = await import("./scroll-lists");
    const before = await returnToList(page, list);
    // Allow twelve CSS pixels for fractional layout and rounded scroll offsets.
    await expect.poll(async () => Math.abs(await place(page) - before)).toBeLessThanOrEqual(12);
  });
}

test("home: on a narrow page the feed scrolls with the window and comes back too", async ({ page }) => {
  const { reading, returnToList } = await import("./scroll-lists");
  await page.setViewportSize({ width: 900, height: 1000 });
  let left: Awaited<ReturnType<typeof reading>> = null;
  await returnToList(page, "home", async () => { left = await reading(page); });
  expect(await page.locator("[data-card]:has([data-feed-scroll=block]) > :last-child").count()).toBe(0);
  // The same filing at the same height, also when what stands over the list has another height.
  await expect.poll(async () => (await reading(page))?.id).toBe(left!.id);
  expect(Math.abs((await reading(page))!.top - left!.top)).toBeLessThanOrEqual(12);
});

test("insiders: in a narrow window the list comes back too", async ({ page }) => {
  const { place, returnToList } = await import("./scroll-lists");
  await page.setViewportSize({ width: 820, height: 900 });
  const before = await returnToList(page, "insiders");
  await expect.poll(async () => Math.abs(await place(page) - before)).toBeLessThanOrEqual(12);
});

for (const width of [1366, 1920]) {
  test(`home list text after returning fits at ${width}`, async ({ page }) => {
    const { returnToList } = await import("./scroll-lists");
    await page.setViewportSize({ width, height: 900 });
    await returnToList(page, "home");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await expect(page.locator("main [data-group-id]").first()).toContainText(/synthetic/i);
    await page.screenshot({ path: test.info().outputPath(`reading-${width}.png`) });
  });
}

test("home: shortening the old list during navigation keeps its reading position", async ({ page }) => {
  const { longList } = await import("./scroll-lists");
  await page.setViewportSize({ width: 900, height: 1000 });
  const { links } = await longList(page, "home");
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  let requested = false;
  await page.route(/\/assets\/Company-[\w-]+\.js$/, async route => {
    requested = true;
    await held;
    await route.continue();
  });
  // Far enough down the list that the page without it cannot be scrolled there.
  await page.locator("[data-testid=feed-list]").evaluate(node =>
    window.scrollTo({ top: node.getBoundingClientRect().top + window.scrollY + 900, behavior: "instant" }));
  await expect.poll(() => position(page)).toBeGreaterThan(900);
  const before = await settled(page);
  const visible = await links.evaluateAll(nodes => nodes.findIndex(node => {
    const box = node.getBoundingClientRect();
    return box.top >= 60 && box.bottom < innerHeight;
  }));
  expect(visible).toBeGreaterThanOrEqual(0);
  await links.nth(visible).click();
  await expect.poll(() => requested).toBe(true);
  await expect(page).toHaveURL(/\/companies\//);
  // While the destination's code waits, the previous page is still mounted. An
  // independent loading layout can shorten it; let Chromium deliver its real scroll.
  await page.locator("[data-testid=feed-list]").evaluate(node => {
    (node as HTMLElement).style.display = "none";
  });
  await expect.poll(() => position(page)).toBeLessThan(before);
  await frames(page, 3);
  release();
  await expect(page.locator("[data-testid=overview-chart] canvas").first()).toBeVisible();
  await page.goBack();
  await expect(page.locator("[data-testid=feed-list]")).toBeVisible();
  await expect.poll(async () => Math.abs(await position(page) - before)).toBeLessThanOrEqual(12);
});
