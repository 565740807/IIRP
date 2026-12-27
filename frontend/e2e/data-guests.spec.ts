import { test, expect, sample } from "./fixtures";
import type { Page } from "@playwright/test";

// The guest card of Settings & data (components/data/GuestAccess.tsx). Its answers are given here:
// pausing or clearing for real would stop the guests of the tests running beside this one
// (tests/test_guest_owner.py does both).
const at = (hours: number) => new Date(Date.parse(sample.clock) + hours * 3_600_000).toISOString();
const base = {
  enabled: true, paused: false, limits: { guests: 20, daily: 100, jobs: 10 },
  asked_today: 2, requests_today: 17, jobs: 3,
  guests: [
    { label: "3fa91c", started_at: at(-2), expires_at: at(1), requests_today: 12, open_requests: 1 },
    { label: "b07e44", started_at: at(-0.5), expires_at: at(2.5), requests_today: 5, open_requests: 0 },
  ],
};
const card = (page: Page) => page.locator("#data-guests");

async function given(page: Page) {
  const state = structuredClone(base);
  await page.route("**/api/v1/guest/overview", route => route.fulfill({ json: state }));
  await page.route("**/api/v1/guest/pause", route => {
    state.paused = route.request().postDataJSON().paused;
    return route.fulfill({ json: state });
  });
  await page.route("**/api/v1/guest/clear", route => {
    state.guests = [];
    return route.fulfill({ json: state });
  });
  return state;
}

test("the owner pauses guests' saving and clears their data", async ({ page, text }) => {
  await given(page);
  await page.goto("/data?tab=guests");
  await expect(card(page).locator("[data-guest-row]")).toHaveCount(2);
  const pause = card(page).locator("[data-guest-pause]");
  await expect(pause).toHaveAttribute("aria-checked", "false");
  await pause.click();
  await expect(pause).toHaveAttribute("aria-checked", "true");
  // Clearing asks first; declining sends nothing.
  let cleared = 0;
  page.on("request", request => { if (request.url().endsWith("/guest/clear")) cleared += 1; });
  await card(page).locator("[data-guest-clear]").click();
  await card(page).getByRole("button", { name: text("ui.guest.owner.clear_no"), exact: true }).click();
  expect(cleared).toBe(0);
  await card(page).locator("[data-guest-clear]").click();
  await card(page).locator("[data-guest-clear-confirm]").click();
  await expect(card(page)).toContainText(text("ui.guest.owner.cleared"));
  await expect(card(page)).toContainText(text("ui.guest.owner.empty"));
  await expect(card(page).locator("[data-guest-clear]")).toBeDisabled();
  expect(cleared).toBe(1);
});

test("the guest card is one line while the entry is off", async ({ page, text }) => {
  const state = await given(page);
  Object.assign(state, { enabled: false, guests: [], jobs: 0, asked_today: 0, requests_today: 0 });
  await page.goto("/data?tab=guests");
  await expect(card(page)).toContainText(text("ui.guest.owner.off"));
  await expect(card(page).getByRole("switch")).toHaveCount(0);
  await expect(card(page).locator("[data-guest-clear]")).toHaveCount(0);
});

for (const width of [1366, 2000]) {
  test(`the guest card fits its page at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 2000 ? 1100 : 768 });
    await given(page);
    await page.goto("/data?tab=guests");
    await expect(card(page).locator("[data-guest-row]")).toHaveCount(2);
    // Nothing cut off, with the confirmation open as well.
    await card(page).locator("[data-guest-clear]").click();
    expect(await card(page).evaluate(node => [node, ...node.querySelectorAll("*")]
      .filter(item => item.scrollWidth > item.clientWidth + 1 && getComputedStyle(item).overflowX !== "visible")
      .length)).toBe(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });
}
