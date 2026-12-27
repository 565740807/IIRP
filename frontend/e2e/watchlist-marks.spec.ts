import type { Page, Request } from "@playwright/test";
import { test, expect, sample, translated, openSettings } from "./fixtures";

const DEMO = "/companies/0000000123";
const HISTORY = /\/api\/v1\/companies\/0000000123\?/;

function list(threshold = 5) {
  return { items: [{ ticker: "DEMO", name: "Demo Corp", issuer_id: "0000000123", local: true,
    added_at: sample.clock, seen_at: null }], limit: 500, acknowledged_at: null, move_threshold: threshold };
}

/** DEMO is watched; the list and the "seen" writes are answered here, the writes recorded. */
async function watchDemo(page: Page, threshold = 5) {
  const seen: Request[] = [];
  await page.route("**/api/v1/watchlist", route => route.fulfill({ json: list(threshold) }));
  await page.route("**/api/v1/watchlist/*/seen", route => {
    seen.push(route.request());
    return route.fulfill({ json: list(threshold) });
  });
  return seen;
}

test("opening a watched stock's company page marks it seen at the time the page read its data",
  async ({ page }) => {
  const seen = await watchDemo(page);
  let readAt = "";
  await page.route(HISTORY, async route => {
    const response = await route.fetch();
    const json = await response.json();
    readAt = json.data.as_of;
    await route.fulfill({ response, json });
  });
  const written = page.waitForResponse(response => /\/api\/v1\/watchlist\/DEMO\/seen$/.test(response.url()));
  await page.goto(DEMO);
  const request = (await written).request();
  expect(request.method()).toBe("PUT");
  expect(readAt).not.toBe("");
  expect(request.postDataJSON()).toEqual({ at: readAt });
  // The same read is sent once.
  await page.waitForLoadState("networkidle");
  expect(seen.map(item => item.postDataJSON().at)).toEqual([readAt]);
});

test("a two-class company marks its watched other class seen", async ({ page }) => {
  // The synthetic issuer files DUALA and DUALB; its page reads DUAL-B, the watchlist has DUALA.
  const seen: string[] = [];
  const watched = { items: [{ ticker: "DUALA", name: null, issuer_id: "0000000140", local: true,
    added_at: sample.clock, seen_at: null }], limit: 500, acknowledged_at: null, move_threshold: 5 };
  await page.route("**/api/v1/watchlist", route => route.fulfill({ json: watched }));
  await page.route("**/api/v1/watchlist/*/seen", route => {
    seen.push(new URL(route.request().url()).pathname);
    return route.fulfill({ json: watched });
  });
  const written = page.waitForResponse(response => /\/watchlist\/[^/]+\/seen$/.test(response.url()));
  await page.goto("/companies/0000000140");
  await written;
  await page.waitForLoadState("networkidle");
  expect(seen).toEqual(["/api/v1/watchlist/DUALA/seen"]);
});

test.describe("a failed company read", () => {
  test.use({ expectedApiFailures: [{ path: "/api/v1/companies/0000000123", status: 500 }] });

  test("marks nothing seen", async ({ page }) => {
    const seen = await watchDemo(page);
    await page.route(HISTORY, route => route.fulfill({ status: 500, json: { detail: { code: "internal" } } }));
    await page.goto(DEMO);
    await expect(page.locator("[role=alert]").first()).toBeVisible({ timeout: 15_000 });
    await page.waitForLoadState("networkidle");
    expect(seen).toEqual([]);
  });
});

async function openThreshold(page: Page, text: (key: string) => string) {
  await page.goto("/");
  await openSettings(page, text, "ui.settings.tab.watchlist");
  return page.locator("[data-move-threshold]");
}

test("the big-move threshold is saved from the settings window", async ({ page, text }) => {
  await watchDemo(page);
  const saved: unknown[] = [];
  await page.route("**/api/v1/watchlist/threshold", route => {
    saved.push(route.request().postDataJSON());
    return route.fulfill({ json: list(7.5) });
  });
  const form = await openThreshold(page, text);
  const input = form.getByLabel(text("ui.watchlist.settings.threshold_label"));
  const save = form.getByRole("button", { name: text("ui.watchlist.settings.threshold_save") });
  await expect(input).toHaveValue("5");
  // Nothing to save until the value changes.
  await expect(save).toBeDisabled();
  await input.fill("7.5");
  await input.press("Enter");
  await expect(form.getByText(text("ui.watchlist.settings.threshold_saved"), { exact: true })).toBeVisible();
  expect(saved).toEqual([{ move_threshold: 7.5 }]);
  await expect(input).toHaveValue("7.5");
  await expect(save).toBeDisabled();
});

test("the threshold row reads whole in the settings window", async ({ page, text }) => {
  await watchDemo(page);
  const form = await openThreshold(page, text);
  await expect(page.getByRole("region", { name: text("ui.watchlist.settings.threshold"), exact: true })).toBeVisible();
  await expect(form).toContainText(text("ui.watchlist.settings.threshold_label"));
  for (const width of [1366, 390]) {
    await page.setViewportSize({ width, height: 900 });
    // Every part stays inside the dialog: no clipped label or input.
    expect(await form.evaluate(node => {
      const box = node.getBoundingClientRect();
      return [...node.querySelectorAll("label, input, button, p")].every(child => {
        const own = child.getBoundingClientRect();
        return own.left >= box.left - 1 && own.right <= box.right + 1 && child.scrollWidth <= child.clientWidth + 1;
      });
    })).toBe(true);
  }
  await translated(page);
});
