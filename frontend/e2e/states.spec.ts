import { test, expect, translated, sample } from "./fixtures";

const before = (template: string) => template.split("{{")[0].split(" · ")[0];

test("an empty overview tab offers a 90-day look-back", async ({ page, text }) => {
  await page.goto("/insiders?min_amount=999999999999");
  const widen = page.getByRole("button", { name: text("ui.overview.widen_period"), exact: true });
  await expect(widen.first()).toBeVisible();
  await widen.first().click();
  await expect(page).toHaveURL(/days=90/);
  await expect(widen).toHaveCount(0);
  await translated(page);
});

test("a slow overview read restarts from its still-loading card", async ({ page, text }) => {
  let reads = 0;
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route(/\/api\/v1\/insider\/overview\?/, async route => {
    if (++reads === 1) {
      await held;
      // The restarted read has already replaced this one in the page.
      await route.continue().catch(() => undefined);
    } else await route.continue();
  });
  try {
    await page.goto("/insiders");
    const card = page.getByRole("status").filter({ hasText: text("ui.view.still_loading") });
    await expect(card).toHaveCount(0);
    // Skip the 10-second wait; the overview's timer starts once its code has loaded.
    await expect.poll(async () => {
      await page.clock.fastForward(11_000);
      return card.count();
    }).toBe(1);
    const retry = card.getByRole("button", { name: text("ui.view.retry"), exact: true });
    await expect(retry).toBeEnabled();
    await retry.click();
    await expect.poll(() => reads).toBe(2);
    await expect(page.locator("main [data-row-id]").first()).toBeVisible();
    await expect(card).toHaveCount(0);
  } finally {
    release();
  }
  await translated(page);
});

test("a failed date lookup shows one error with its reason", async ({ page, text }) => {
  const controls: string[] = [];
  await page.route("**/api/v1/events/earnings-dates", route => route.fulfill({
    status: 202, json: { batch_id: "failed-dates" },
  }));
  await page.route("**/api/v1/events/earnings-dates/failed-dates", route => route.fulfill({ json: {
    batch_id: "failed-dates", status: "FAILED", events: [],
    progress: { checked: 0, total: 0, failed: 1, remaining_seconds: null,
      pending_remaining_seconds: null, waiting_retry: false, discovering: false },
    errors: ["ConnectError: synthetic source unreachable"], fetched_at: sample.clock,
  } }));
  await page.route("**/api/v1/batches/failed-dates/actions", route => {
    controls.push(route.request().postDataJSON().action);
    return route.fulfill({ json: { batch_id: "failed-dates", reused: false, batch: {} } });
  });
  await page.goto("/analysis/earnings");
  await page.getByLabel(text("ui.events.dates.symbol"), { exact: true }).fill("NFLX");
  await page.getByRole("button", { name: text("ui.events.dates.fetch"), exact: true }).click();
  const dialog = page.getByRole("dialog");
  const error = dialog.getByRole("alert").filter({ hasText: text("ui.events.dates.failed") });
  await expect(error).toBeVisible();
  await expect(error).toContainText("synthetic source unreachable");
  await expect(error).toContainText(text("ui.events.dates.failed_hint"));
  await expect(dialog).not.toContainText("ConnectError");
  // The state box above would only repeat the failure.
  await expect(page.getByTestId("earnings-date-progress")).toHaveCount(0);
  const loading = dialog.locator(`[aria-label="${text("ui.events.dates.loading")}"]`);
  await expect(loading).toHaveCount(0);
  await error.getByRole("button", { name: text("ui.view.retry"), exact: true }).click();
  await expect.poll(() => controls).toEqual(["retry_failed"]);
  await translated(page);
});

test("the company chart calls long-term prices and copies local", async ({ page, text }) => {
  let local = true;
  const expires = new Date(new Date(sample.clock).getTime() + 86_400_000).toISOString();
  await page.route(/\/api\/v1\/insider\/bars\?/, async route => {
    const response = await route.fetch();
    const json = { ...(await response.json()), local, expires_at: expires };
    await route.fulfill({ response, json });
  });
  const line = page.locator("main [data-source-line]");
  await page.goto("/companies/0000000123?tab=insider");
  await expect(page.locator("#chart canvas").first()).toBeVisible();
  await expect(line).toContainText(before(text("ui.entity.source.long")));
  // A refresh queued by another test can move the line under the pointer: hover again.
  await expect(async () => {
    await line.getByRole("button").hover();
    await expect(page.getByRole("tooltip"))
      .toContainText(before(text("ui.entity.source.copy")), { timeout: 1000 });
  }).toPass();
  local = false;
  await page.reload();
  await expect(line).toContainText(before(text("ui.entity.source.cache")));
  await expect(line).not.toContainText(before(text("ui.entity.source.long")));
  await translated(page);
});

test("a failed trade history read is said in the chart's place too", async ({ page, text }) => {
  // A cut-off body fails the read without a network error or an error status.
  await page.route(/\/api\/v1\/companies\/0000000123(?:\?|$)/, route => route.fulfill({
    contentType: "application/json", body: '{"items": [',
  }));
  await page.goto("/companies/0000000123?tab=insider");
  const retry = page.getByRole("alert")
    .getByRole("button", { name: text("ui.view.retry"), exact: true });
  await expect(retry.first()).toBeVisible();
  await expect(page.locator("#chart canvas")).toHaveCount(0);
  await expect(page.locator("#chart").getByRole("button", { name: text("ui.view.retry"), exact: true })).toBeVisible();
  await translated(page);
});
