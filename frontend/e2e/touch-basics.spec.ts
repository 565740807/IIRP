import { test, expect } from "./fixtures";
import { tradeRows } from "./stock-page";
import type { Locator, Page } from "@playwright/test";

// A touch screen (pointer: coarse, hover: none) against the same pages under a mouse.
const DEMO = "/companies/0000000123";
const INFO = "button[data-slot=tooltip-trigger]:has(svg.lucide-info)";
const TIP = "[data-slot=tooltip-content]";
// A tip that is open, not one fading out.
const OPEN = `${TIP}:not([data-state=closed])`;
const TABLET = { width: 1180, height: 820 };
const SPLIT = { width: 678, height: 820 };

/** The area a tap reaches: the box, grown by an absolutely placed ::after when there is one. */
function tapArea(target: Locator) {
  return target.evaluate(element => {
    const box = element.getBoundingClientRect();
    const after = getComputedStyle(element, "::after");
    if (after.content === "none" || after.position !== "absolute")
      return { width: box.width, height: box.height, grown: false };
    const px = (value: string) => parseFloat(value) || 0;
    return { width: box.width - px(after.left) - px(after.right),
      height: box.height - px(after.top) - px(after.bottom), grown: true };
  });
}

const CRUMB = "main [data-page-back]";

async function overview(page: Page) {
  await page.goto(DEMO);
  await expect(page.locator("[data-testid=overview-chart] canvas").first()).toBeVisible();
  await expect(tradeRows(page).first()).toBeVisible();
}

/**
 * A finger drag of 240px upwards from the middle of ``on`` (inside the viewport), as touch
 * events: CDP's synthesized scroll gesture does not scroll pages in this headless browser.
 */
async function swipeUp(page: Page, on: Locator) {
  const box = (await on.boundingBox())!;
  const x = Math.round(box.x + box.width / 2);
  const y = Math.round(Math.min(box.y + box.height / 2, page.viewportSize()!.height - 40));
  const client = await page.context().newCDPSession(page);
  await client.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x, y }] });
  for (let step = 1; step <= 15; step += 1) {
    await client.send("Input.dispatchTouchEvent", { type: "touchMove",
      touchPoints: [{ x, y: y - step * 16 }] });
    await page.waitForTimeout(16);
  }
  await client.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
}

/** The slider strip under a zoomable chart, as an image: its handles move with the zoom. */
async function slider(page: Page, chart: Locator) {
  const box = (await chart.boundingBox())!;
  return page.screenshot({ clip: { x: box.x, y: box.y + box.height - 28, width: box.width, height: 28 } });
}

test.describe("touch screen", () => {
  test.use({ viewport: TABLET, hasTouch: true });

  test("a tap opens an explanation and a tap elsewhere closes it", async ({ page }) => {
    await page.goto("/insiders");
    const info = page.locator(INFO).first();
    await info.tap();
    await page.waitForTimeout(400);
    await expect(page.locator(OPEN)).toBeVisible();
    await page.locator("main h1, main h2").first().tap();
    await expect(page.locator(OPEN)).toHaveCount(0);
    // A second tap on the trigger closes it as well.
    await info.tap();
    await page.waitForTimeout(400);
    await expect(page.locator(OPEN)).toBeVisible();
    await info.tap();
    await expect(page.locator(OPEN)).toHaveCount(0);
  });

  test("a tap on a trade's insider names the joint filers", async ({ page }) => {
    await overview(page);
    await page.locator("[data-joint]").first().tap();
    await page.waitForTimeout(400);
    await expect(page.locator(OPEN)).toContainText(",");
  });

  test("fields are 16px so the page is not zoomed into them", async ({ page }) => {
    await page.goto(DEMO);
    const search = page.locator("header input").first();
    await expect(search).toHaveCSS("font-size", "16px");
  });

  test("an explanation's mark and a crumb take a tap of at least 24 high", async ({ page }) => {
    await page.goto("/insiders");
    const info = await tapArea(page.locator(INFO).first());
    expect(info.grown).toBe(true);
    expect(info.width).toBeGreaterThanOrEqual(32);
    expect(info.height).toBeGreaterThanOrEqual(32);
    await overview(page);
    const crumb = await tapArea(page.locator(CRUMB).first());
    expect(crumb.height).toBeGreaterThanOrEqual(24);
  });

  test("a tap on a heat cell shows its title and a second tap hides it", async ({ page }) => {
    await overview(page);
    const cell = page.locator("[data-heat-cell]").nth(14);
    const title = (await cell.getAttribute("title"))!;
    await cell.tap();
    await expect(page.locator("[data-tap-title]")).toHaveText(title);
    await cell.tap();
    await expect(page.locator("[data-tap-title]")).toHaveCount(0);
  });

  test("a shown title closes with a tap elsewhere and with another page", async ({ page }) => {
    await overview(page);
    // A page after this one, to go forward to without a tap.
    await page.locator("[data-stock-tab=market]").tap();
    await expect(page).toHaveURL(/tab=market/);
    await page.goBack();
    const cell = page.locator("[data-heat-cell]").nth(14);
    await cell.tap();
    await expect(page.locator("[data-tap-title]")).toBeVisible();
    await page.locator("#heat h2").tap();
    await expect(page.locator("[data-tap-title]")).toHaveCount(0);
    await cell.tap();
    await expect(page.locator("[data-tap-title]")).toBeVisible();
    await page.goForward();
    await expect(page).toHaveURL(/tab=market/);
    await expect(page.locator("[data-tap-title]")).toHaveCount(0);
  });

  test("a tap on a link with a tip follows it without leaving the tip open", async ({ page }) => {
    await page.goto("/");
    await page.locator("[data-card=sectors] a[data-slot=tooltip-trigger]").first().tap();
    await expect(page).toHaveURL(/\/sectors/);
    await page.waitForTimeout(400);
    await expect(page.locator(OPEN)).toHaveCount(0);
  });

  test("a tap on a link in a block follows it and shows no title", async ({ page }) => {
    await overview(page);
    await page.locator("[data-stock-tab=market]").tap();
    await expect(page).toHaveURL(/tab=market/);
    await expect(page.locator("[data-tap-title]")).toHaveCount(0);
  });

  test.describe("split width", () => {
    test.use({ viewport: SPLIT, hasTouch: true });

    test("a swipe starting on the daily chart scrolls the page", async ({ page }) => {
      await overview(page);
      await swipeUp(page, page.locator("[data-testid=overview-chart] canvas").first());
      await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(100);
    });

    test("two fingers still zoom the zoomable chart", async ({ page }) => {
      await page.goto(`${DEMO}?tab=market`);
      const chart = page.locator("main canvas").first();
      await expect(chart).toBeVisible();
      await page.waitForTimeout(500);
      const before = await slider(page, chart);
      const box = (await chart.boundingBox())!;
      const client = await page.context().newCDPSession(page);
      await client.send("Input.synthesizePinchGesture", { x: Math.round(box.x + box.width / 2),
        y: Math.round(box.y + box.height / 2), scaleFactor: 2.5, gestureSourceType: "touch" });
      await expect.poll(async () => (await slider(page, chart)).equals(before)).toBe(false);
    });
  });

  test.describe("short split window", () => {
    // Short enough that the market tab scrolls under its chart.
    test.use({ viewport: { width: 678, height: 560 }, hasTouch: true });

    test("a swipe starting on the zoomable chart scrolls the page", async ({ page }) => {
      await page.goto(`${DEMO}?tab=market`);
      const chart = page.locator("main canvas").first();
      await expect(chart).toBeVisible();
      await page.waitForTimeout(500);
      await swipeUp(page, chart);
      await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(100);
    });
  });
});

test.describe("mouse", () => {
  test.use({ viewport: TABLET, hasTouch: false });

  test("an explanation opens on hover and a click does not keep it open", async ({ page }) => {
    await page.goto("/insiders");
    const info = page.locator(INFO).first();
    await info.hover();
    await expect(page.locator(OPEN)).toBeVisible();
    await info.click();
    await expect(page.locator(OPEN)).toHaveCount(0);
  });

  test("fields and small targets keep their desktop size", async ({ page }) => {
    await overview(page);
    await expect(page.locator("header input").first()).toHaveCSS("font-size", "14px");
    const crumb = await tapArea(page.locator(CRUMB).first());
    expect(crumb.height).toBeLessThan(24);
    await page.locator("[data-heat-cell]").nth(14).click();
    await expect(page.locator("[data-tap-title]")).toHaveCount(0);
  });

  test("the zoomable chart zooms with the wheel and pans with a drag", async ({ page }) => {
    await page.goto(`${DEMO}?tab=market`);
    const chart = page.locator("main canvas").first();
    await expect(chart).toBeVisible();
    await page.waitForTimeout(500);
    const box = (await chart.boundingBox())!;
    const start = await slider(page, chart);
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(0, -600);
    await expect.poll(async () => (await slider(page, chart)).equals(start)).toBe(false);
    const zoomed = await slider(page, chart);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2 + 150, box.y + box.height / 2, { steps: 8 });
    await page.mouse.up();
    await expect.poll(async () => (await slider(page, chart)).equals(zoomed)).toBe(false);
    // The page stays where it was: the drag moved the chart.
    expect(await page.evaluate(() => window.scrollY)).toBe(0);
  });
});

for (const view of [TABLET, SPLIT]) {
  test.describe(`touch layout ${view.width}`, () => {
    test.use({ viewport: view, hasTouch: true });

    test(`the overview fits ${view.width} wide with one-line block heads`, async ({ page }) => {
      await overview(page);
      expect(await page.evaluate(() => document.scrollingElement!.scrollWidth)).toBeLessThanOrEqual(view.width);
      const header = await page.locator("header").first().boundingBox();
      expect(header!.height).toBeLessThanOrEqual(64);
      const heads = page.locator("main [data-card] > header h2");
      expect(await heads.count()).toBeGreaterThan(4);
      for (const head of await heads.all())
        expect((await head.boundingBox())!.height).toBeLessThanOrEqual(26);
    });
  });
}
