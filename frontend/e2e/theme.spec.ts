import fs from "node:fs";
import type { Page } from "@playwright/test";
import { test, expect, openMenu, openSettings, sample } from "./fixtures";

type Theme = "light" | "dark" | "system";

/** Answers the display settings here: the other tests share this server's. */
async function display(page: Page, theme: Theme) {
  const saved = await (await page.request.get("/api/v1/display")).json();
  const state = { theme, writes: [] as unknown[] };
  await page.route("**/api/v1/display", async (route) => {
    if (route.request().method() === "PUT") {
      const body = route.request().postDataJSON();
      state.writes.push(body);
      state.theme = body.theme ?? state.theme;
    }
    await route.fulfill({ json: { ...saved, theme: state.theme } });
  });
  return state;
}

const isDark = (page: Page) => page.evaluate(() => document.documentElement.classList.contains("dark"));
/** The page's ground; none while a new page has no body yet. */
const ground = (page: Page) => page.evaluate(() => document.body && getComputedStyle(document.body).backgroundColor);
const DARK = "rgb(15, 16, 18)";
const LIGHT = "rgb(255, 255, 255)";
const choice = (page: Page, name: string) => page.getByRole("radio", { name, exact: true });

test("the menu switches the theme at once, reads nothing again, and the next visit starts with it", async ({ page, text }) => {
  const state = await display(page, "light");
  await page.goto("/market/QQQ");
  const chart = page.locator("[data-layout=entity] canvas").first();
  await expect(chart).toBeVisible();
  await page.waitForLoadState("networkidle");
  expect(await ground(page)).toBe(LIGHT);
  const menu = await openMenu(page);
  await page.waitForLoadState("networkidle");
  const before = await chart.evaluate((canvas: HTMLCanvasElement) => canvas.toDataURL());
  const reads: string[] = [];
  // The status of the running work, the live quotes and the watched stocks are read by the clock.
  page.on("request", (request) => {
    const { pathname } = new URL(request.url());
    if (pathname.startsWith("/api/") && !/\/(freshness|system|batches|my-tasks|live|quotes|refresh|jobs|status|events|marks|watchlist)\b/.test(pathname))
      reads.push(`${request.method()} ${pathname}`);
  });
  await menu.getByRole("radio", { name: text("ui.settings.theme.dark"), exact: true }).click();
  await expect.poll(() => ground(page)).toBe(DARK);
  await expect.poll(() => chart.evaluate((canvas: HTMLCanvasElement) => canvas.toDataURL())).not.toBe(before);
  await expect(page.locator("meta[name=theme-color]")).toHaveAttribute("content", "#0f1012");
  await page.waitForTimeout(500);
  expect(reads).toEqual(["PUT /api/v1/display"]);
  expect(state.writes).toEqual([{ theme: "dark" }]);

  // The first paint, before the application's code is there.
  let release = () => {};
  const code = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/assets/index-*.js", async (route) => { await code; await route.fallback(); });
  await page.reload({ waitUntil: "commit" });
  await expect.poll(() => ground(page)).toBe(DARK);
  await expect(page.locator("[data-top-menu]")).toHaveCount(0);
  release();
  await expect(chart).toBeVisible();
  expect(await isDark(page)).toBe(true);
});

test("the theme can follow the system", async ({ page, text }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await display(page, "light");
  await page.goto("/insiders");
  await openSettings(page, text);
  const settings = page.locator("#theme-settings");
  expect(await isDark(page)).toBe(false);
  await settings.getByRole("radio", { name: text("ui.settings.theme.system"), exact: true }).click();
  await expect.poll(() => isDark(page)).toBe(true);
  await page.emulateMedia({ colorScheme: "light" });
  await expect.poll(() => isDark(page)).toBe(false);
  await page.emulateMedia({ colorScheme: "dark" });
  await expect.poll(() => isDark(page)).toBe(true);
  await expect(choice(page, text("ui.settings.theme.system"))).toBeChecked();
});

test("a theme saved elsewhere replaces the one this browser remembers", async ({ page }) => {
  await display(page, "light");
  await page.addInitScript(() => localStorage.setItem("iirp.theme", "dark"));
  await page.goto("/insiders");
  await expect.poll(() => ground(page)).toBe(LIGHT);
});

test.describe("a theme that cannot be saved", () => {
  test.use({ expectedApiFailures: [{ path: "/api/v1/display", status: 500 }] });
  test("goes back to the saved one and says so", async ({ page, text }) => {
    await page.route("**/api/v1/display", (route) => route.request().method() === "PUT"
      ? route.fulfill({ status: 500, json: { detail: "Not saved" } }) : route.fallback());  // ui-text-ok: synthetic answer
    await page.goto("/data?tab=display");
    const settings = page.locator("#theme-settings");
    await settings.getByRole("radio", { name: text("ui.settings.theme.dark"), exact: true }).click();
    await expect(settings.getByRole("alert")).toHaveText("Not saved");
    await expect(settings.getByRole("radio", { name: text("ui.settings.theme.light"), exact: true })).toBeChecked();
    expect(await isDark(page)).toBe(false);
  });
});

test("a chart saved from a dark page is a light picture, and the page stays dark", async ({ page, text }) => {
  await display(page, "dark");
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const save = page.getByRole("button", { name: text("ui.analysis.save_png") }).first();
  await expect(save).toBeVisible();
  await page.waitForLoadState("networkidle");
  const [download] = await Promise.all([page.waitForEvent("download"), save.click()]);
  const picture = `data:image/png;base64,${fs.readFileSync(await download.path()).toString("base64")}`;
  const corner = await page.evaluate(async (source) => {
    const image = new Image();
    image.src = source;
    await image.decode();
    const pen = Object.assign(document.createElement("canvas"), { width: 1, height: 1 }).getContext("2d")!;
    pen.drawImage(image, 0, 0);
    return Array.from(pen.getImageData(0, 0, 1, 1).data.slice(0, 3));
  }, picture);
  for (const part of corner) expect(part).toBeGreaterThan(240);
  expect(await isDark(page)).toBe(true);
  expect(await ground(page)).toBe(DARK);
});
