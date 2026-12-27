import type { Page } from "@playwright/test";
import { test, expect, sample } from "./fixtures";
import { layoutProblems } from "./layout";

// The weekend clock has no session today; the intraday and after-close clocks do.
const weekend = new Date(sample.clock).getUTCDay() % 6 === 0;
const afterClose = !weekend && new Date(sample.clock).getUTCHours() >= 20;
const day = sample.clock.slice(0, 10);
const block = (status: string) => ({
  status, date: day, reason: null, refresh_seconds: 120, hold_until: null,
  state: status === "included" ? (afterClose ? "closing" : "intraday") : null,
  quoted_at: status === "included" ? `${day}T14:58:00Z` : null,
});
const person = "/people/0000000456?rows=all";

type Item = { after?: Record<string, unknown> | null };

/**
 * The windows as the server reads them with today: the first trade's after window ends today
 * (``every``: every trade's).
 */
async function windowsWithToday(page: Page, every = false) {
  let waiting = 0;
  const reads = Object.assign([] as string[], {
    /** Waits until no read is being answered: rows that come into view, also for a screenshot, are
     * read too, and a read left at the end of a test is answered after its route is gone. */
    answered: async () => {
      let quiet = 0;
      await expect.poll(() => {
        quiet = waiting ? 0 : quiet + 1;
        return quiet;
      }, { intervals: [100] }).toBeGreaterThan(5);
    },
  });
  await page.route("**/api/v1/insider/windows?**", async (route) => {
    waiting += 1;
    try {
      const url = new URL(route.request().url());
      reads.push(url.searchParams.get("today") ?? "default");
      const data = await (await route.fetch()).json();
      if (url.searchParams.get("today") === "false") {
        await route.fulfill({ json: { ...data, today: block("excluded") } });
        return;
      }
      const items = data.items.map((item: Item, index: number) => index && !every ? item : {
        ...item, after: { ...(item.after ?? {}), status: "provisional", value: "-0.1234" } });
      const today = block("included");
      await route.fulfill({ json: { ...data, items, quote_symbols: ["DEMO"], today } });
    } finally { waiting -= 1; }
  });
  return reads;
}

test("a trade window ending today shows its provisional value and the switch beside n", async ({
  page,
}) => {
  test.skip(weekend, "no session today");
  const reads = await windowsWithToday(page);
  await page.goto(person);
  const chip = page.locator("[data-today-line]");
  await expect(chip).toHaveAttribute("data-today-line", "included");
  await expect(page.locator("main [data-list] [data-provisional]").first()).toBeVisible();
  await chip.click();
  await expect(chip).toHaveAttribute("data-today-line", "off");
  await expect(page.locator("main [data-list] [data-provisional]")).toHaveCount(0);
  expect(reads).toContain("false");
  // The same choice as the research pages, remembered in this browser.
  expect(await page.evaluate(() => localStorage.getItem("iirp.research.today"))).toBe("false");
  await page.reload();
  await expect(chip).toHaveAttribute("data-today-line", "off");
});

test("a transaction marks a window ending today", async ({ page }) => {
  test.skip(weekend, "no session today");
  await page.route(`**/api/v1/transactions/${sample.transaction}?**`, async (route) => {
    const data = await (await route.fetch()).json();
    const context = data.data.price_context;
    const trade = context.transaction
      && { ...context.transaction, after_n: "0.0123", after_status: "provisional" };
    await route.fulfill({ json: { ...data, data: { ...data.data,
      price_context: { ...context, transaction: trade, today: block("included") } } } });
  });
  await page.goto(`/transactions/${sample.transaction}`);
  await expect(page.locator("[data-today-line]")).toHaveAttribute("data-today-line", "included");
  await expect(page.locator("[data-provisional]").first()).toBeVisible();
});

test("on a day without a session there is no switch and no provisional value", async ({ page }) => {
  test.skip(!weekend, "the weekend clock only");
  const windows = page.waitForResponse((response) =>
    response.url().includes("/api/v1/insider/windows"));
  await page.goto(person);
  const data = await (await windows).json();
  expect(data.today.status).toBe("none");
  expect(data.quote_symbols).toEqual([]);
  await expect(page.locator("main [data-list] [data-row-id]").first()).toBeVisible();
  await expect(page.locator("[data-today-line]")).toHaveCount(0);
  await expect(page.locator("[data-provisional]")).toHaveCount(0);
});

for (const [width, height] of [[1440, 900], [1366, 768]]) {
  test(`the provisional mark and the switch fit at ${width}`, async ({ page }) => {
    test.skip(weekend, "no session today");
    await page.setViewportSize({ width, height });
    await windowsWithToday(page);
    await page.goto(person);
    const chip = page.locator("[data-today-line]");
    await expect(chip).toHaveAttribute("data-today-line", "included");
    const label = chip.locator("span").first();
    expect(await label.evaluate((node) => node.scrollWidth <= node.clientWidth)).toBe(true);
    // A control of the head: on one line and exactly as high as the choice of n beside it.
    const [own, beside] = [(await chip.boundingBox())!,
      (await page.locator("main [data-n-picker]").first().boundingBox())!];
    expect(own.height).toBe(beside.height);
    expect(Math.abs(own.y - beside.y)).toBeLessThanOrEqual(1);
    const tag = page.locator("main [data-list] [data-provisional]").first();
    await expect(tag).toBeVisible();
    // The value and its mark stay on one line in the cell.
    const cell = tag.locator("xpath=..");
    expect((await cell.boundingBox())!.height).toBeLessThanOrEqual(24);
    const fits = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
    expect(fits).toBe(true);
    await page.screenshot({ path: test.info().outputPath(`today-trades-${width}.png`) });
  });
}

for (const [width, height] of [[1440, 900], [1366, 768]]) {
  test(`the home feed's provisional mark fits its column at ${width}`, async ({ page }) => {
    test.skip(weekend, "no session today");
    await page.setViewportSize({ width, height });
    const reads = await windowsWithToday(page, true);
    // This narrow the list leaves the changes out until the reader asks for them.
    await page.addInitScript(() => localStorage.setItem("iirp.columns.home.feed", JSON.stringify({ before: true, after: true })));
    await page.goto("/");
    const marks = page.locator("[data-testid=feed-list] [data-provisional]");
    await expect(marks.first()).toBeVisible();
    // Every value is whole and clear of its neighbours.
    expect(await layoutProblems(page, "[data-testid=feed-list]")).toEqual([]);
    const fits = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
    expect(fits).toBe(true);
    const shot = test.info().outputPath(`today-home-feed-${width}.png`);
    await page.locator("[data-testid=feed-list]").screenshot({ path: shot });
    await reads.answered();
  });
}
