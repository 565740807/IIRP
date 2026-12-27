import { test, expect } from "./fixtures";
import { chartKind } from "./stock-page";

const COMPANY = "/companies/0000000123";
const DISPLAY = "**/api/v1/display";

// Each test starts as a first visit, before the notice has been shown.
test.use({ colorNotice: true });

async function colors(page: import("@playwright/test").Page, preset: string) {
  const requests: unknown[] = [];
  await page.route(DISPLAY, async route => {
    if (route.request().method() === "PUT") {
      const body = route.request().postDataJSON();
      requests.push(body);
      preset = body.colors.preset;
    }
    await route.fulfill({ json: { colors: { preset, up: preset === "custom" ? "#112233" : null,
      down: preset === "custom" ? "#445566" : null },
      market_strip: { symbols: ["^GSPC"] } } });
  });
  return requests;
}

test("the default palette notice switches once and remembers dismissal", async ({ page, text }) => {
  const writes = await colors(page, "us");
  await page.goto(COMPANY);
  const notice = page.locator("[data-color-notice]");
  await expect(notice).toBeVisible();
  await notice.getByRole("button", { name: text("ui.color_notice.switch") }).click();
  await expect(notice).toHaveCount(0);
  expect(writes).toEqual([{ colors: { preset: "colorblind", up: null, down: null } }]);
  expect(await page.evaluate(() => getComputedStyle(document.documentElement)
    .getPropertyValue("--up").trim())).toBe("#005ccc");
  await colors(page, "us");
  await page.reload();
  await expect(page.locator("[data-testid=overview-chart] canvas").first()).toBeVisible();
  await expect(notice).toHaveCount(0);
});

test("the palette notice sits above the top bar and leaves the page's controls alone",
  async ({ page }) => {
  await colors(page, "us");
  await page.goto(COMPANY);
  const notice = page.locator("[data-color-notice]");
  await expect(notice).toBeVisible();
  await expect(page.locator("main [data-color-notice], aside[data-color-notice]")).toHaveCount(0);
  const [box, header] = await Promise.all([notice.boundingBox(),
    page.locator("header[data-scroll-header]").boundingBox()]);
  expect(box!.y + box!.height).toBeLessThanOrEqual(header!.y + 0.5);
  expect(await notice.evaluate(node => node.contains(document.activeElement))).toBe(false);
  // A control in the bottom-right corner, where a floating notice would sit, takes the click.
  await page.setViewportSize({ width: 1366, height: 768 });
  const corner = await page.evaluate(() => {
    const target = document.elementFromPoint(innerWidth - 24, innerHeight - 24);
    return !!target && !target.closest("[data-color-notice]");
  });
  expect(corner).toBe(true);
});

test("dismissing the palette notice keeps the user's colors", async ({ page, text }) => {
  const writes = await colors(page, "us");
  await page.goto(COMPANY);
  await page.getByRole("button", { name: text("ui.color_notice.dismiss") }).click();
  await page.reload();
  await expect(page.locator("[data-testid=overview-chart] canvas").first()).toBeVisible();
  await expect(page.locator("[data-color-notice]")).toHaveCount(0);
  expect(writes).toEqual([]);
});

for (const preset of ["colorblind", "asia", "custom"]) {
  test(`the ${preset} palette is kept without a notice`, async ({ page }) => {
    const writes = await colors(page, preset);
    await page.goto(COMPANY);
    await expect(page.locator("[data-testid=overview-chart] canvas").first()).toBeVisible();
    await expect(page.locator("[data-color-notice]")).toHaveCount(0);
    expect(writes).toEqual([]);
    const expected = { colorblind: "#005ccc", asia: "#c5221f", custom: "#112233" }[preset];
    await expect.poll(() => page.evaluate(() => getComputedStyle(document.documentElement)
      .getPropertyValue("--up").trim())).toBe(expected);
  });
}

for (const width of [1366, 1920]) {
  test(`company candles and signed heat remain readable at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await colors(page, "colorblind");
    await page.route("**/api/v1/securities/DEMO/seasonality*", async route => {
      const data = await (await route.fetch()).json();
      Object.assign(data.years[0].cells[0], { change: "0.04", status: "complete" });
      Object.assign(data.years[0].cells[1], { change: "-0.04", status: "complete" });
      await route.fulfill({ json: data });
    });
    await page.goto(COMPANY);
    await expect(page.locator("[data-testid=overview-chart] canvas").first()).toBeVisible();
    const canvas = page.locator("[data-testid=overview-chart] canvas").first();
    const line = await canvas.screenshot();
    await chartKind(page, "candles").click();
    await expect.poll(async () => (await canvas.screenshot()).equals(line)).toBe(false);
    const cells = page.locator("[data-heat] tbody tr").first().locator("td");
    // Where the months are narrow a rise goes without its sign; its color and the hover say it.
    const tight = await page.locator("[data-heat]").getAttribute("data-heat-tight");
    await expect(cells.nth(0)).toHaveText(tight ? "4" : "+4");
    await expect(cells.nth(1)).toHaveText("−4");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.waitForLoadState("networkidle");
    await page.screenshot({ path: test.info().outputPath(`candle-heat-${width}.png`) });
  });
}

test("saved colors are confirmed before offering the default palette notice", async ({ page }) => {
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route(DISPLAY, async route => {
    await held;
    await route.fulfill({ json: { colors: { preset: "colorblind", up: null, down: null },
      market_strip: { symbols: ["^GSPC"] } } });
  });
  await page.goto(COMPANY);
  await expect(page.locator("[data-testid=overview-chart] canvas").first()).toBeVisible();
  await expect(page.locator("[data-color-notice]")).toHaveCount(0);
  release();
  await expect.poll(() => page.evaluate(() => getComputedStyle(document.documentElement)
    .getPropertyValue("--up").trim())).toBe("#005ccc");
  await expect(page.locator("[data-color-notice]")).toHaveCount(0);
});


test("a palette notice seen without an action stays dismissed after reload", async ({ page }) => {
  const writes = await colors(page, "us");
  await page.goto(COMPANY);
  await expect(page.locator("[data-color-notice]")).toBeVisible();
  await expect.poll(() => page.evaluate(() => localStorage.getItem("iirp.colors.notice-seen")))
    .toBe("1");
  await page.reload();
  await expect(page.locator("[data-testid=overview-chart] canvas").first()).toBeVisible();
  await expect(page.locator("[data-color-notice]")).toHaveCount(0);
  expect(writes).toEqual([]);
});
