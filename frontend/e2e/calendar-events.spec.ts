import { test, expect, modal, sectionTab } from "./fixtures";
import { layoutProblems } from "./layout";
import type { Page } from "@playwright/test";

const groups = "[data-calendar-group]";
const BUILT_IN = ["holiday", "season", "options"];

const event = (page: Page, key: string) => page.locator(`[role=row]:has([data-calendar-event="${key}"])`);
const side = (page: Page) => page.locator("[data-preview-pane]");
const sheet = (page: Page) => page.locator("[data-preview-sheet]");

/** The built-in groups lead, in order; an installed optional feature may add its own after them. */
async function builtInFirst(page: Page) {
  for (const [index, key] of BUILT_IN.entries())
    await expect(page.locator(groups).nth(index)).toHaveAttribute("data-calendar-group", key);
}

const listed = (page: Page) => expect(page.locator("[data-calendar-event]").first()).toBeVisible();

/** The ranked values of a group's rows, top to bottom (empty for a row without a figure). */
async function ranking(page: Page, group: string) {
  return page.locator(`[role=row]:has([data-of="${group}"]) [data-sort-value]`)
    .evaluateAll(cells => cells.map(cell => cell.getAttribute("data-sort-value") ?? ""));
}

function descending(values: string[]) {
  const known = values.filter(Boolean).map(Number);
  const firstEmpty = values.indexOf("");
  return known.every((value, index) => index === 0 || known[index - 1] >= value)
    && (firstEmpty < 0 || values.slice(firstEmpty).every(value => value === ""));
}

test("calendar events rank each group and keep the ranking in the link", async ({ page, text }) => {
  const requested: string[] = [];
  page.on("request", request => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/v1/calendar-events")) requested.push(`${request.method()} ${url.pathname}`);
  });
  await page.goto("/analysis/calendar?sort=vol");
  await expect(sectionTab(page, "calendar")).toHaveAttribute("aria-current", "page");
  await builtInFirst(page);
  await expect(page.locator('[data-of="holiday"]')).toHaveCount(10);
  await expect(page.locator('[data-of="season"]')).toHaveCount(9);
  await expect(page.locator('[data-of="options"]')).toHaveCount(3);
  for (const group of ["holiday", "season", "options"])
    await expect.poll(async () => descending(await ranking(page, group))).toBe(true);
  await page.locator("[data-calendar-sort]").getByRole("radio", { name: text("ui.analysis.calendar.sort.up") }).click();
  await expect(page).toHaveURL(/sort=up/);
  await expect.poll(async () => descending(await ranking(page, "season"))).toBe(true);
  await page.locator("[data-calendar-by]").getByRole("radio", { name: "QQQ" }).click();
  await expect(page).toHaveURL(/by=QQQ/);
  await expect(page.locator("[data-calendar-groups]")).toHaveAttribute("data-codes", /^QQQ/);
  await page.reload();
  await expect(page.locator("[data-calendar-sort] [aria-checked=true]")).toHaveText(text("ui.analysis.calendar.sort.up"));
  await expect(page.locator("[data-calendar-by] [aria-checked=true]")).toHaveText("QQQ");
  await expect.poll(async () => descending(await ranking(page, "holiday"))).toBe(true);
  expect(requested.every(entry => entry.startsWith("GET "))).toBe(true);
});

test("a chosen event stands beside the list, and in full in the middle until Escape or Back", async ({ page, text }) => {
  await page.goto("/analysis/calendar");
  // The first event stands beside the list before one is chosen.
  await expect(side(page).locator("[data-calendar-preview]")).toBeVisible();
  await event(page, "christmas").click();
  await expect(page).toHaveURL(/event=christmas/);
  await expect(side(page).getByRole("heading", { name: text("ui.analysis.calendar.event.christmas") })).toBeVisible();
  await expect(side(page).locator("[data-calendar-answer]")).toContainText(/\d+\/\d+/);
  await expect(side(page).locator("[data-column-bars]")).toBeVisible();
  await expect(side(page).locator("[data-calendar-single-days]")).toBeVisible();
  // Another code there is the page's code.
  await side(page).getByRole("radio", { name: "QQQ" }).click();
  await expect(page).toHaveURL(/by=QQQ/);
  await expect(side(page).locator("[data-calendar-answer]")).toHaveAttribute("data-calendar-answer", "QQQ");
  const open = side(page).locator("[data-calendar-full]");
  await open.click();
  await expect(page).toHaveURL(/view=full/);
  const panel = modal(page);
  await expect(panel.getByRole("heading", { name: text("ui.analysis.calendar.event.christmas") })).toBeVisible();
  await expect(panel.locator("[data-calendar-card]")).toHaveCount(3);
  await expect(panel.locator("[data-calendar-single-days]").first()).toBeVisible();
  // An installed optional feature may show the windows in place of these two charts.
  if (!await panel.locator("[data-calendar-slot]").count()) {
    await expect(panel.locator("[data-calendar-path]")).toBeVisible();
    await expect(panel.locator("[data-calendar-kline]")).toBeVisible();
    // Another window of the table draws its daily bars.
    const second = panel.locator("[data-calendar-windows] [data-window]").nth(1);
    const label = await second.getAttribute("data-window");
    await second.click();
    await expect(panel.locator("[data-calendar-kline]")).toHaveAttribute("data-calendar-kline", label!);
  }
  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();
  await expect(page).not.toHaveURL(/view=/);
  await expect(open).toBeFocused();
  await open.click();
  await expect(panel).toBeVisible();
  await page.goBack();
  await expect(panel).toBeHidden();
  await expect(page).toHaveURL(/event=christmas/);
});

test("in a narrow window the event slides out, and Escape and Back put it away", async ({ page, text }) => {
  await page.setViewportSize({ width: 900, height: 900 });
  await page.goto("/analysis/calendar?event=january");
  // A link to an event opens it.
  await expect(sheet(page).locator("[data-calendar-barometer]")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(sheet(page)).toBeHidden();
  await expect(page).not.toHaveURL(/event=/);
  // The keys move through the list; Enter opens the chosen row and the focus comes back to it.
  const list = page.locator("[data-list]");
  await event(page, "september").click();
  await expect(page).toHaveURL(/event=september/);
  await expect(sheet(page).getByRole("heading", { name: text("ui.analysis.calendar.event.september") })).toBeVisible();
  await page.goBack();
  await expect(sheet(page)).toBeHidden();
  await expect(list).toBeFocused();
  await expect(event(page, "september")).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("ArrowUp");
  await expect(event(page, "september")).toHaveAttribute("aria-selected", "false");
  await expect(page).not.toHaveURL(/event=/);
  await page.keyboard.press("Enter");
  await expect(sheet(page)).toBeVisible();
  await expect(page).toHaveURL(/event=/);
});

test("without a chosen order the windows running or beginning next lead", async ({ page, text }) => {
  await page.goto("/analysis/calendar");
  const october = event(page, "october");
  await expect(october.locator("[data-calendar-next]")).toContainText(text("ui.analysis.calendar.running"));
  await expect(october.locator("[data-calendar-next] [data-slot=signed-value]")).toBeVisible();
  await expect(page.locator(groups)).toHaveCount(0);
  const order = await page.locator("[data-calendar-event]").evaluateAll(cells =>
    cells.map(cell => cell.getAttribute("data-calendar-event")!));
  expect(order.indexOf("october")).toBeLessThan(order.indexOf("monthly_expiry"));
  expect(order.indexOf("monthly_expiry")).toBeLessThan(order.indexOf("september"));
  await event(page, "monthly_expiry").click();
  await expect(page).toHaveURL(/event=monthly_expiry/);
  await expect(side(page).locator("[data-calendar-answer]")).toBeVisible();
  // A sector's row leads to the event for its fund, and that link opens it.
  await event(page, "january").click();
  await side(page).locator('a[href*="tickers=XLK%2CSPY"]').click();
  await expect(page.locator("[data-calendar-groups]")).toHaveAttribute("data-codes", "XLK,SPY");
  await expect(side(page).locator("[data-calendar-answer]")).toHaveAttribute("data-calendar-answer", "XLK");
});

test("codes in the link are read; a code outside the long-term store is named, not fetched", async ({ page, text }) => {
  const posts: string[] = [];
  page.on("request", request => { if (request.method() !== "GET") posts.push(request.url()); });
  await page.goto("/analysis/calendar?tickers=SPY,NOPE");
  await expect(page.locator("[data-calendar-groups]")).toHaveAttribute("data-codes", "SPY");
  await expect(page.locator('[data-calendar-note="NOPE"]')).toContainText("NOPE");
  await expect(page.locator("#calendar-tickers")).toHaveValue("SPY, NOPE");
  await page.locator("#calendar-tickers").fill("qqq");
  await page.getByRole("button", { name: text("ui.analysis.calendar.apply") }).click();
  await expect(page).toHaveURL(/tickers=QQQ/);
  await expect(page.locator("[data-calendar-groups]")).toHaveAttribute("data-codes", "QQQ");
  expect(posts.filter(url => url.includes("/api/v1/calendar-events"))).toEqual([]);
});

for (const [width, height] of [[1366, 768], [1920, 1080], [2000, 1100]]) {
  test(`calendar events text and layout at ${width}`, async ({ page, text }) => {
    await page.setViewportSize({ width, height });
    await page.goto("/analysis/calendar?sort=vol&event=winter_half");
    await expect(sectionTab(page, "calendar")).toHaveAttribute("aria-current", "page");
    await builtInFirst(page);
    await expect(page.getByText(text("ui.analysis.calendar.event.santa_rally"), { exact: true }).first()).toBeVisible();
    // All three codes, beside each other at every width.
    await expect(page.locator("[data-calendar-groups]")).toHaveAttribute("data-codes", "SPY,QQQ,^GSPC");
    await expect(event(page, "winter_half").locator("[data-calendar-code]")).toHaveCount(3);
    await expect(side(page).getByText(text("ui.analysis.calendar.window.winter_half"))).toBeVisible();
    await expect(side(page).locator("[data-calendar-answer]")).toContainText(text("ui.analysis.calendar.col.up"));
    expect(await layoutProblems(page, "main")).toEqual([]);
  });
}

test("four codes each have a column, in a narrow window too", async ({ page }) => {
  await page.goto("/analysis/calendar?tickers=SPY,QQQ,XLK,^GSPC&sort=vol");
  await builtInFirst(page);
  const codes = event(page, "christmas").locator("[data-calendar-code]");
  await expect(codes).toHaveCount(4);
  await page.locator("[data-calendar-by]").getByRole("radio", { name: "^GSPC" }).click();
  await expect(page).toHaveURL(/by=%5EGSPC/);
  await expect(page.locator("[data-calendar-groups]")).toHaveAttribute("data-codes", "^GSPC,SPY,QQQ,XLK");
  await expect.poll(async () => descending(await ranking(page, "holiday"))).toBe(true);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(codes).toHaveCount(4);
});

test("a next window more than a year away shows its year and fits its cell", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  let far = 0;
  await page.route(/\/api\/v1\/calendar-events(\?|$)/, async route => {
    const response = await route.fetch();
    const body = await response.json();
    far = Number(body.cutoff_date.slice(0, 4)) + 2;
    for (const group of body.groups) for (const event of group.events)
      if (event.key === "september")
        event.next = { ...event.next, label: String(far), start: `${far}-09-01`, end: `${far}-09-29`,
          running: false, upcoming: false, starts_in_days: 700 };
    await route.fulfill({ response, json: body });
  });
  await page.goto("/analysis/calendar");
  const next = (key: string) => event(page, key).locator("[data-calendar-next]");
  await expect(next("september")).toContainText(String(far));
  expect((await next("september").innerText()).split(String(far)).length - 1).toBe(2);
  // Within a year the span stays month and day.
  await expect(next("christmas")).not.toContainText(/\d{4}/);
  expect(await next("september").evaluate(cell => cell.scrollWidth - cell.clientWidth)).toBeLessThanOrEqual(1);
  // A narrow column breaks only after the dash: each date stays on one line (its text fragments
  // share one top).
  expect(await next("september").locator("[data-window-end]").evaluateAll(ends => ends.map(end =>
    new Set([...end.getClientRects()].map(rect => Math.round(rect.top))).size))).toEqual([1, 1]);
});

test("the calendar page offers to restore the codes and ranking last chosen there", async ({ page, text }) => {
  await page.goto("/analysis/calendar");
  await listed(page);
  const restore = page.locator("[data-restore-conditions]");
  await expect(restore).toHaveCount(0);
  await page.locator("#calendar-tickers").fill("qqq, spy");
  await page.getByRole("button", { name: text("ui.analysis.calendar.apply") }).click();
  await page.locator("[data-calendar-sort]").getByRole("radio", { name: text("ui.analysis.calendar.sort.up") }).click();
  await expect(page).toHaveURL(/sort=up/);
  // The choice in force is the saved one: nothing to restore.
  await expect(restore).toHaveCount(0);
  // Opening the page again shows the defaults, with the last choice one click away.
  await page.goto("/analysis/calendar");
  await listed(page);
  await expect(page.locator("[data-calendar-groups]")).toHaveAttribute("data-codes", /^SPY/);
  await expect(restore).toHaveAttribute("title", text("ui.analysis.restore_last_title").replace("{{tickers}}", "QQQ, SPY"));
  await restore.click();
  await expect(page).toHaveURL(/tickers=QQQ%2CSPY|tickers=QQQ,SPY/);
  await expect(page).toHaveURL(/sort=up/);
  await expect(page.locator("#calendar-tickers")).toHaveValue("QQQ, SPY");
  await expect(restore).toHaveCount(0);
  // A link naming other codes still opens them, and offers the last choice too.
  await page.goto("/analysis/calendar?tickers=SPY");
  await expect(page.locator("[data-calendar-groups]")).toHaveAttribute("data-codes", "SPY");
  await expect(restore).toBeVisible();
});

test("the restore button keeps the calendar header on one screen width", async ({ page, text }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.addInitScript(() => localStorage.setItem("iirp.analysis.conditions.calendar",
    JSON.stringify({ tickers: ["QQQ", "XLK"], sort: "up", by: null })));
  await page.goto("/analysis/calendar");
  await listed(page);
  await expect(page.getByRole("button", { name: text("ui.analysis.restore_last") })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
});
