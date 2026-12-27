import type { Locator, Page, TestInfo } from "@playwright/test";
import {
  test, expect, homeRows, translated, sample, output, navLink, pageTitle, openData, openSettings,
  openTasks,
} from "./fixtures";
import fs from "node:fs";
import path from "node:path";

// Recovery does not depend on the market clock; it runs once per language.
test.skip(!sample.clock.includes("T15:"), "Recovery from stale code is checked once per language");

const manifest = JSON.parse(
  fs.readFileSync(new URL("../dist/.vite/manifest.json", import.meta.url), "utf8"),
) as Record<string, { file: string }>;
const MISSING = [/404 \(Not Found\)/, /Failed to fetch dynamically imported module/];

/** Keep a screenshot of the prompt for review, per language. */
async function shot(page: Page, info: TestInfo, name: string) {
  await page.screenshot({ path: path.join(output, `recovery-${name}-${info.project.name}.png`) });
}

/** The whole prompt is inside the viewport, not cut off by the header it opened from. */
async function inViewport(page: Page, prompt: Locator) {
  const box = (await prompt.boundingBox())!;
  const view = page.viewportSize()!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.y).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(view.width);
  expect(box.y + box.height).toBeLessThanOrEqual(view.height);
}

/** Count full page loads of the main document. */
function documentLoads(page: Page) {
  const loads = { count: 0 };
  page.on("request", request => {
    if (request.isNavigationRequest() && request.frame() === page.mainFrame()) loads.count++;
  });
  return loads;
}

/**
 * A chunk missing after an update: the first `times` requests answer 404. Before reloading,
 * the page asks for the chunk once more to confirm that it is gone.
 */
async function missing(page: Page, pattern: string, times = Infinity) {
  let left = times;
  await page.route(pattern, route =>
    left-- > 0 ? route.fulfill({ status: 404, body: "" }) : route.continue());
}

test("API answers name the build this page loaded, so no update notice shows", async ({ page }) => {
  const answer = page.waitForResponse(response =>
    new URL(response.url()).pathname.startsWith("/api/"));
  await page.goto("/");
  expect((await answer).headers()["x-iirp-build"]).toBe(manifest["index.html"].file);
  await homeRows(page);
  await expect(page.locator("[data-new-version]")).toHaveCount(0);
});

test("a missing page chunk reloads the page once and the page opens", async ({
  page, tolerated,
}) => {
  tolerated.push(...MISSING);
  await page.goto("/");
  await homeRows(page);
  const loads = documentLoads(page);
  // The import and the check that confirms the chunk is gone; after the reload it loads.
  await missing(page, "**/assets/Data-*.js", 2);
  await openData(page);
  await expect(page.locator("#data-system dl")).toBeVisible();
  expect(loads.count).toBe(1);
  await expect(page.locator("[data-refresh-prompt]")).toHaveCount(0);
  await translated(page);
});

for (const [part, pattern, reloads] of [["styles", "**/assets/index-*.css", 0], ["entry script", `**/${manifest["index.html"].file}`, 1]] as const) {
  test(`a page whose ${part} are dropped as it opens recovers by itself`, async ({ page, tolerated }) => {
    tolerated.push(/net::ERR_FAILED/);
    let left = 1;
    await page.route(pattern, route => left-- > 0 ? route.abort() : route.continue());
    const loads = documentLoads(page);
    await page.goto("/");
    await homeRows(page);
    // The styles' own: the bare page keeps the browser's margin.
    await expect(page.locator("body")).toHaveCSS("margin", "0px");
    expect(loads.count).toBe(1 + reloads);
    await translated(page);
  });
}

test("a chunk request that fails on the way shows the prompt without reloading", async ({
  page, text, tolerated,
}, info) => {
  tolerated.push(/Failed to fetch dynamically imported module/, /net::ERR_FAILED/);
  await page.goto("/");
  await homeRows(page);
  const loads = documentLoads(page);
  // One dropped request: the server is up and still has the chunk, so nothing was updated.
  let left = 1;
  await page.route("**/assets/Data-*.js", route =>
    left-- > 0 ? route.abort() : route.continue());
  await openData(page);
  const prompt = page.locator("main [data-refresh-prompt]");
  await expect(prompt).toContainText(text("ui.stale.failed_title"));
  await page.waitForLoadState("networkidle");
  expect(loads.count).toBe(0);
  await shot(page, info, "dropped-chunk");
  await prompt.getByRole("button", { name: text("ui.stale.refresh") }).click();
  await expect(page.locator("#data-system dl")).toBeVisible();
  expect(loads.count).toBe(1);
  await translated(page);
});

test("a chunk still missing after the reload shows the prompt instead of reloading", async ({
  page, text, tolerated,
}, info) => {
  tolerated.push(...MISSING);
  await page.goto("/");
  await homeRows(page);
  const loads = documentLoads(page);
  await missing(page, "**/assets/Data-*.js");
  await openData(page);
  const prompt = page.locator("main [data-refresh-prompt]");
  await expect(prompt).toContainText(text("ui.stale.title"));
  await page.waitForLoadState("networkidle");
  expect(loads.count).toBe(1);
  await shot(page, info, "missing-chunk");
  // The navigation stays usable and another page renders.
  await navLink(page, "/").click();
  await homeRows(page);
  await expect(prompt).toHaveCount(0);
  expect(loads.count).toBe(1);
  // Once the chunk is back, the refresh button opens the page.
  await page.unroute("**/assets/Data-*.js");
  await openData(page);
  await expect(prompt).toBeVisible();
  await prompt.getByRole("button", { name: text("ui.stale.refresh") }).click();
  await expect(page.locator("#data-system dl")).toBeVisible();
  expect(loads.count).toBe(2);
  await translated(page);
});

test("a page that fails to render keeps the shell usable", async ({
  page, text, tolerated,
}, info) => {
  // An answer in a shape this page's code does not expect, from the build it loaded:
  // a fault in this part of the page, not an update.
  await page.route("**/api/v1/system/health", route =>
    route.fulfill({ json: { status: "warning", checked_at: sample.clock } }));
  tolerated.push(/groups|length|RecoveryBoundary|error boundary/i);
  await page.goto("/data");
  const prompt = page.locator("main [data-refresh-prompt]");
  await expect(prompt).toContainText(text("ui.stale.failed_title"));
  await expect(prompt).not.toContainText(text("ui.stale.title"));
  await expect(prompt.getByRole("button", { name: text("ui.stale.refresh") })).toBeVisible();
  await expect(pageTitle(page)).toBeVisible();
  await shot(page, info, "render-error");
  await navLink(page, "/").click();
  await homeRows(page);
  await expect(prompt).toHaveCount(0);
  await translated(page);
});

test("a page that fails on an answer from a newer build says the page was updated", async ({
  page, text, tolerated,
}, info) => {
  // Every answer comes from a newer build; one of them has a shape this code does not expect.
  await page.route("**/api/**", async route => {
    try {
      const response = await route.fetch();
      const headers = { ...response.headers(), "x-iirp-build": "assets/index-newer.js" };
      await route.fulfill({ response, headers });
    } catch {
      // The test ended with the answer still in flight.
    }
  });
  await page.route("**/api/v1/system/health", route => route.fulfill({
    json: { status: "warning", checked_at: sample.clock },
    headers: { "x-iirp-build": "assets/index-newer.js" },
  }));
  tolerated.push(/groups|length|RecoveryBoundary|error boundary/i);
  await page.goto("/data");
  const prompt = page.locator("main [data-refresh-prompt]");
  await expect(prompt).toContainText(text("ui.stale.title"));
  await expect(page.locator("[data-new-version]")).toBeVisible();
  await shot(page, info, "render-error-newer");
  await translated(page);
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("settings whose code is missing reloads once, then offers refresh and close", async ({
  page, text, tolerated,
}, info) => {
  tolerated.push(...MISSING);
  await page.goto("/");
  await homeRows(page);
  const loads = documentLoads(page);
  await missing(page, "**/assets/SettingsSheet-*.js");
  await openSettings(page, text);
  await expect.poll(() => loads.count).toBe(1);
  await homeRows(page);
  await openSettings(page, text);
  const prompt = page.locator("[data-refresh-prompt]");
  await expect(prompt).toContainText(text("ui.stale.title"));
  await page.waitForLoadState("networkidle");
  expect(loads.count).toBe(1);
  await inViewport(page, prompt);
  const refresh = prompt.getByRole("button", { name: text("ui.stale.refresh") });
  await expect(refresh).toBeFocused();
  await shot(page, info, "settings");
  await page.keyboard.press("Escape");
  await expect(prompt).toHaveCount(0);
  await openSettings(page, text);
  await expect(prompt).toBeVisible();
  await prompt.getByRole("button", { name: text("ui.stale.close") }).click();
  await expect(prompt).toHaveCount(0);
  await homeRows(page);
  expect(loads.count).toBe(1);
  await translated(page);
});

test("the task drawer's prompt stays inside the viewport and closes with Escape", async ({
  page, text, tolerated,
}, info) => {
  tolerated.push(...MISSING);
  await page.goto("/");
  await homeRows(page);
  const loads = documentLoads(page);
  await missing(page, "**/assets/Tasks-*.js");
  await openTasks(page, text);
  await expect.poll(() => loads.count).toBe(1);
  await homeRows(page);
  await openTasks(page, text);
  const prompt = page.locator("[data-refresh-prompt]");
  await expect(prompt).toContainText(text("ui.stale.title"));
  await inViewport(page, prompt);
  await expect(prompt.getByRole("button", { name: text("ui.stale.refresh") })).toBeFocused();
  await shot(page, info, "tasks");
  await page.keyboard.press("Escape");
  await expect(prompt).toHaveCount(0);
  await homeRows(page);
  expect(loads.count).toBe(1);
  await translated(page);
});

test("a newer server build offers a refresh without interrupting the page", async ({
  page, text,
}, info) => {
  // Answers as a server running a newer build would send them, until the refresh starts.
  // An answer naming the tab's own build again (a rollback) would hide the notice.
  let newer = true;
  await page.route("**/api/**", async route => {
    if (!newer) return route.fallback();
    const response = await route.fetch();
    const headers = { ...response.headers(), "x-iirp-build": "assets/index-newer.js" };
    // The refresh cancels answers still in flight.
    await route.fulfill({ response, headers }).catch(() => {});
  });
  await page.goto("/");
  await homeRows(page);
  const notice = page.locator("[data-new-version]");
  await expect(notice).toContainText(text("ui.stale.new_version"));
  await shot(page, info, "new-version");
  page.on("request", request => {
    if (request.isNavigationRequest() && request.frame() === page.mainFrame()) newer = false;
  });
  const loads = documentLoads(page);
  await notice.getByRole("button", { name: text("ui.stale.refresh") }).click();
  await homeRows(page);
  expect(loads.count).toBe(1);
  await expect(notice).toHaveCount(0);
  await translated(page);
});
