import { test, expect, sample, translated } from "./fixtures";

// The synthetic stack has no worker: "update now" is queued for real, and the later
// states of the run (the simulated source answering) are served to the page.
const INTRADAY = sample.clock.startsWith("2026-10-09T15:");
const DEMO = "/companies/0000000123?tab=insider";

test("company chart: update now, its progress and cooldown, and the session candle", async ({ page, text }) => {
  await page.goto(DEMO);
  const chart = page.locator("main [role=img]").first();
  await expect(chart).toBeVisible();
  const button = page.locator("[data-refresh-button]").first();
  await expect(button).toHaveText(text("ui.price_refresh.button"));
  // In the session the chart ends with the provisional candle of today; after the close and at
  // the weekend the session is a saved daily bar and nothing is added.
  if (INTRADAY) {
    await expect(page.locator("[data-today-candle=intraday]")).toHaveCount(1);
    await expect(page.locator("[data-today-legend=intraday]")).toBeVisible();
  } else {
    await expect(page.locator("[data-today-legend]")).toHaveCount(0);
    await expect(page.locator("[data-today-candle]")).toHaveCount(0);
  }
  // Both languages share one frozen clock and database: the second finds the first's request
  // queued and the button already in its cooldown.
  let queued;
  if (await button.isEnabled()) {
    const posted = page.waitForResponse((response) => response.url().includes("/api/v1/prices/refresh") && response.request().method() === "POST");
    await button.click();
    queued = await (await posted).json();
  } else {
    queued = await (await page.request.get("/api/v1/prices/refresh?symbol=DEMO")).json();
    expect(queued.cooldown_until).not.toBeNull();
  }
  expect(queued.status).toBe("queued");
  await expect(page.locator("[data-refresh-state=running]")).toHaveText(text("ui.price_refresh.queued"));
  await expect(button).toBeDisabled();
  // The source answers: first the daily bars, then the quote; the chart reads its bars again.
  let step = 0;
  await page.route(/\/api\/v1\/prices\/refresh\?/, async (route) => {
    step += 1;
    const finished = new Date(new Date(sample.clock).getTime() + 4000).toISOString();
    await route.fulfill({ json: step < 2
      ? { ...queued, accepted: null, status: "running", step: "bars", done: 0, total: 2 }
      : { ...queued, accepted: null, status: "done", step: null, done: 2, total: 2, bars: "long", finished_at: finished } });
  });
  await expect(page.locator("[data-refresh-state=running]")).toContainText(text("ui.price_refresh.step.bars").split("{{")[0].trim());
  const reread = page.waitForRequest((request) => request.url().includes("/api/v1/insider/bars"));
  await expect(page.locator("[data-refresh-state=done]")).toBeVisible();
  await reread;
  // One request per stock per cooldown: the button stays disabled and says how long to wait.
  await expect(button).toBeDisabled();
  await page.mouse.move(0, 0);
  await button.locator("..").hover();
  await expect(page.locator("[data-slot=tooltip-content]").first()).toContainText(text("ui.price_refresh.cooldown").split("{{")[0].trim());
  await translated(page);
});

test("data page: update all daily prices, estimate and progress", async ({ page, text }) => {
  await page.goto("/data?tab=prices");
  const row = page.locator("#data-prices");
  await expect(row).toBeVisible();
  await expect(row.getByText(text("ui.data.long_refresh.title"), { exact: true })).toBeVisible();
  // Nothing to update leaves the button disabled; in the session the row says only the previous close can be saved.
  const state = await (await page.request.get("/api/v1/long-prices/refresh")).json();
  const shown = row.locator("[data-long-refresh-button]");
  await (state.due ? expect(shown).toBeEnabled() : expect(shown).toBeDisabled());
  await expect(row.locator("[data-session-open]")).toHaveCount(INTRADAY ? 1 : 0);
  // With series behind, the row estimates the time first and shows progress once asked.
  const idle = { ...state, status: "idle", due: 12, estimate_seconds: 30 };
  let asked = false;
  await page.route(/\/api\/v1\/long-prices\/refresh$/, async (route) => {
    if (route.request().method() === "POST") asked = true;
    await route.fulfill({ status: route.request().method() === "POST" ? 202 : 200, json: asked
      ? { ...state, status: "running", accepted: true, origin: "manual", total: 12, done: 3, estimate_seconds: 20 }
      : idle });
  });
  await page.reload();
  await expect(row.locator("[data-long-refresh-button]")).toBeEnabled();
  await expect(row).toContainText(text("ui.data.long_refresh.estimate").replace("{{count}}", "12").split("{{")[0].trim());
  await row.locator("[data-long-refresh-button]").click();
  await expect(row.locator("[data-long-refresh]")).toHaveAttribute("data-long-refresh", "running");
  await expect(row.locator("[data-long-refresh-button]")).toBeDisabled();
  await expect(row.getByRole("status")).toContainText("3/12");
  await translated(page);
});

// The chart mounts only after its detail data arrives. Cold navigation must still
// attach visibility tracking; hiding it must stop snapshot requests.
test("cold detail charts request snapshots only while on screen", async ({ page }) => {
  for (const href of [`/transactions/${sample.transaction}`]) {
    let snapshots = 0;
    await page.route("**/api/v1/prices/today", async route => {
      snapshots += 1;
      await route.continue();
    });
    await page.goto(href);
    await expect(page.locator("main canvas:visible").first()).toBeVisible();
    await expect.poll(() => snapshots, { message: `Cold chart must request its snapshot: ${href}` }).toBeGreaterThan(0);
    await page.locator("[data-refresh-now]").first().evaluate(element => element.closest("section")!.style.display = "none");
    await page.waitForTimeout(200);
    const before = snapshots;
    await page.clock.fastForward(30_000);
    expect(snapshots).toBe(before);
    await page.unroute("**/api/v1/prices/today");
  }
});
