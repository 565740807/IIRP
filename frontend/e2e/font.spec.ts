import type { Page } from "@playwright/test";
import { test, expect, homeRows, openSettings } from "./fixtures";
import { layoutProblems } from "./layout";
import { address, pages } from "./pages";

type Font = "device" | "plex" | "hanken" | "serif";
const SETS = ["plex", "hanken", "serif"] as const;
const WINDOWS = [{ width: 2000, height: 1100 }, { width: 1440, height: 900 }, { width: 1180, height: 820 },
  { width: 690, height: 900 }];

/** Answers the display settings here: the other tests share this server's. */
async function display(page: Page, font: Font) {
  const saved = await (await page.request.get("/api/v1/display")).json();
  const state = { font, writes: [] as unknown[] };
  await page.route("**/api/v1/display", async (route) => {
    if (route.request().method() === "PUT") {
      const body = route.request().postDataJSON();
      state.writes.push(body);
      state.font = body.font ?? state.font;
    }
    await route.fulfill({ json: { ...saved, font: state.font } });
  });
  return state;
}

/** The font files the page asks for from now on, Inter's aside. */
function fontFiles(page: Page) {
  const files: string[] = [];
  page.on("request", (request) => {
    const name = new URL(request.url()).pathname.split("/").pop()!;
    if (/\.woff2?$/.test(name) && !name.startsWith("inter-")) files.push(name);
  });
  return files;
}

const family = (page: Page) => page.evaluate(() => getComputedStyle(document.body).fontFamily);
const ready = (page: Page) => page.evaluate(async () => { await document.fonts.ready; });

test("the device's font asks for no other files", async ({ page }) => {
  await display(page, "device");
  const files = fontFiles(page);
  await page.goto("/");
  await homeRows(page);
  await page.waitForLoadState("networkidle");
  expect(files).toEqual([]);
  expect(await family(page)).toMatch(/^"Inter Variable", "PingFang SC", "Microsoft YaHei"/);
  await expect(page.locator("html")).not.toHaveAttribute("data-font");
});

test("a chosen font shows at once, in the charts too, and the next visit starts with it", async ({ page, text }) => {
  const state = await display(page, "device");
  await page.goto("/market/QQQ");
  const chart = page.locator("[data-layout=entity] canvas").first();
  await expect(chart).toBeVisible();
  await openSettings(page, text);
  await page.waitForLoadState("networkidle");
  const before = await chart.evaluate((canvas: HTMLCanvasElement) => canvas.toDataURL());
  const files = fontFiles(page);
  await page.getByRole("radio", { name: text("ui.settings.font.plex") }).check();
  await expect(page.locator("html")).toHaveAttribute("data-font", "plex");
  await expect.poll(() => files.some((name) => name.startsWith("ibm-plex-sans-latin"))).toBe(true);
  await ready(page);
  expect(await family(page)).toMatch(/^"IBM Plex Sans Variable", "IBM Plex Sans SC"/);
  // Redrawn once more after the files came: the canvas would keep the font it had.
  await expect.poll(() => chart.evaluate((canvas: HTMLCanvasElement) => canvas.toDataURL())).not.toBe(before);
  expect(state.writes).toEqual([{ font: "plex" }]);

  // The first paint, before the application's code is there.
  let release = () => {};
  const code = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/assets/index-*.js", async (route) => { await code; await route.fallback(); });
  await page.reload({ waitUntil: "commit" });
  await expect(page.locator("html")).toHaveAttribute("data-font", "plex");
  await expect(page.locator("[data-top-menu]")).toHaveCount(0);
  release();
  await expect(chart).toBeVisible();
  await ready(page);
  await expect(page.locator("html")).toHaveAttribute("data-font", "plex");
  // Back to the device's font: nothing of the other stays.
  await openSettings(page, text);
  await page.getByRole("radio", { name: text("ui.settings.font.device") }).check();
  await expect(page.locator("html")).not.toHaveAttribute("data-font");
  expect(await family(page)).toMatch(/^"Inter Variable"/);
});

test.describe("a font that cannot be saved", () => {
  test.use({ expectedApiFailures: [{ path: "/api/v1/display", status: 500 }] });
  test("goes back to the saved one and says so", async ({ page, text }) => {
    await page.route("**/api/v1/display", (route) => route.request().method() === "PUT"
      ? route.fulfill({ status: 500, json: { detail: "Not saved" } }) : route.fallback());  // ui-text-ok: synthetic answer
    await page.goto("/data?tab=display");
    const settings = page.locator("[data-font-settings]");
    await settings.getByRole("radio", { name: text("ui.settings.font.serif") }).click();
    await expect(settings.getByRole("alert")).toHaveText("Not saved");
    await expect(settings.getByRole("radio", { name: text("ui.settings.font.device") })).toBeChecked();
    await expect(page.locator("html")).not.toHaveAttribute("data-font");
  });
});

test.describe("every page keeps its layout", () => {
  test.describe.configure({ mode: "parallel" });
  for (const link of pages) test(`in every font: ${link}`, async ({ page }) => {
    test.slow();
    const state = await display(page, "device");
    const check = expect.configure({ soft: true });
    for (const font of SETS) {
      state.font = font;
      await page.setViewportSize(WINDOWS[0]);
      await page.goto(address(link));
      await expect(page.locator("html")).toHaveAttribute("data-font", font);
      await page.waitForLoadState("networkidle");
      for (const size of WINDOWS) {
        await page.setViewportSize(size);
        await ready(page);
        await check.poll(() => layoutProblems(page), {
          timeout: 5_000, message: `${font} ${size.width}`,
        }).toEqual([]);
      }
    }
  });
});
