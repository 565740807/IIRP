import { test, expect, translated, sample, output, openMenu } from "./fixtures";
import path from "node:path";

const viewed = (kind: string) => (request: { url(): string }) => {
  const url = new URL(request.url());
  const query = url.searchParams;
  return url.pathname === "/api/v1/batches" && query.get("kind") === kind
    && query.get("category") === "all" && query.get("view") === "all";
};

const title = "collection health warnings render in both languages and open their task filters";

test(title, async ({ page, text }, info) => {
  const encoded = (code: string, params = {}) => JSON.stringify({ code, params });
  await page.route("**/api/v1/system/health", route => route.fulfill({ json: {
    status: "issues", checked_at: sample.clock, groups: [
      { key: "sec_weekly_stale", severity: "warning", count: 1,
        message: encoded("health.sec_weekly_stale"), action: { kind: "tasks", value: "sec" } },
      { key: "sec_history_stalled", severity: "warning", count: 1,
        message: encoded("health.sec_history_stalled"), action: { kind: "tasks", value: "sec" } },
      { key: "daily_prices_late|2026-10-09", severity: "warning", count: 2,
        message: encoded("health.daily_prices_late", { count: 2, day: "2026-10-09" }),
        action: { kind: "tasks", value: "prices" } },
    ],
  } }));
  await page.goto("/data");
  const health = page.locator("#data-health");
  await expect(health.getByText(text("health.sec_weekly_stale"), { exact: true })).toBeVisible();
  await expect(health.getByText(text("health.sec_history_stalled"), { exact: true })).toBeVisible();
  const late = text("health.daily_prices_late").replace("{{count}}", "2")
    .replace("{{day}}", "2026-10-09");
  await expect(health.getByText(late, { exact: true })).toBeVisible();
  await translated(page);
  const shot = path.join(output, `health-${info.project.name}.png`);
  await page.screenshot({ path: shot, fullPage: false });
  const actions = health.getByRole("link", { name: text("ui.health.view_tasks"), exact: true });
  const tasks = page.locator("#data-tasks");
  for (const [index, kind, names] of [
    [0, "sec", ["stalled_history", "old_weekly"]],
    [1, "sec", ["stalled_history", "old_weekly"]],
    [2, "prices", ["late_daily"]],
  ] as const) {
    await actions.nth(index).click();
    // Finish the first navigation before listening for the reload's task response.
    for (const name of names)
      await expect(tasks.getByText(`SYNTHETIC ${name}`, { exact: true })).toBeVisible();
    const [request] = await Promise.all([page.waitForRequest(viewed(kind)), page.reload()]);
    const response = await request.response();
    expect(response).not.toBeNull();
    const body = await response!.json();
    await expect(page).toHaveURL(new RegExp(`kind=${kind}&category=all`));
    await expect(tasks.getByRole("combobox")).toHaveValue(kind);
    for (const name of names) {
      expect(body.items.map((item: { id: string }) => item.id)).toContain(sample[name]);
      await expect(tasks.getByText(`SYNTHETIC ${name}`, { exact: true })).toBeVisible();
    }
    await expect(page.locator("[data-subject=tasks]")).toHaveAttribute("aria-current", "page");
    await page.goBack();
    await expect(actions.nth(index)).toBeVisible();
  }
});

const capacityTitle = "disk headroom and backup run time warnings fit in both languages";

test(capacityTitle, async ({ page, text }, info) => {
  const encoded = (code: string, params = {}) => JSON.stringify({ code, params });
  await page.setViewportSize({ width: 899, height: 900 });
  await page.route("**/api/v1/system/health", route => route.fulfill({ json: {
    status: "issues", checked_at: sample.clock, groups: [
      { key: "disk_forecast", severity: "warning", count: 1, action: null,
        message: encoded("health.disk_forecast", { days: 12, free: 33_000_000_000, need: 24_000_000_000 }) },
      { key: "backup_slow", severity: "warning", count: 1, action: null,
        message: encoded("health.backup_slow", { minutes: 187, limit: 6 }) },
    ],
  } }));
  await page.goto("/data");
  const health = page.locator("#data-health");
  const slow = text("health.backup_slow").replace("{{minutes}}", "187").replace("{{limit}}", "6");
  await expect(health.getByText(slow, { exact: true })).toBeVisible();
  await expect(health.locator("li").first()).toContainText("12");
  await translated(page);
  // The long advice wraps inside the card at the narrowest layout; nothing spills out.
  const spills = await health.evaluate(section => {
    const edge = section.getBoundingClientRect().right + 0.5;
    return [...section.querySelectorAll("li p")]
      .filter(node => node.scrollWidth > node.clientWidth + 1 || node.getBoundingClientRect().right > edge)
      .map(node => node.textContent);
  });
  expect(spills).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: path.join(output, `health-capacity-${info.project.name}.png`), fullPage: false });
});

const standingTitle = "a standing warning, a stale source and the incident counts fit in both languages";

test(standingTitle, async ({ page, text }, info) => {
  const encoded = (code: string, params = {}) => JSON.stringify({ code, params });
  await page.setViewportSize({ width: 899, height: 900 });
  await page.route("**/api/v1/system/health", route => route.fulfill({ json: {
    status: "issues", checked_at: sample.clock, groups: [
      { key: "sec_weekly_stale", severity: "critical", count: 1, since: "2026-10-01T12:00:00Z",
        message: encoded("health.unresolved", { hours: 312, message: encoded("health.sec_weekly_stale") }),
        action: { kind: "tasks", value: "sec" } },
      { key: "source_stale|index_sp500", severity: "warning", count: 1, since: "2026-10-02T12:00:00Z",
        message: encoded("health.source_stale", { source: "index_sp500", time: "2026-10-02T12:00:00Z", hours: 168 }),
        action: null },
    ],
    counts: [
      { kind: "lock_timeouts", count: 1302, hours: 24, complete: true },
      { kind: "statement_timeouts", count: 40, hours: 24, complete: false },
      { kind: "ownership_losses", count: 2, hours: 168, complete: true },
    ],
  } }));
  await page.goto("/data");
  const health = page.locator("#data-health");
  const unresolved = text("health.unresolved").replace("{{hours}}", "312")
    .replace("{{message}}", text("health.sec_weekly_stale"));
  await expect(health.getByText(unresolved, { exact: true })).toBeVisible();
  await expect(health.getByText(/index_sp500/)).toBeVisible();
  const counts = health.locator("[data-health-counts]");
  await expect(counts.getByText(text("ui.health.counts"), { exact: true })).toBeVisible();
  const partial = text("ui.health.count.partial").replace("{{value}}", "40");
  const statements = text("ui.health.count.statement_timeouts").replace("{{hours}}", "24")
    .replace("{{value}}", partial);
  await expect(counts.getByText(statements, { exact: true })).toBeVisible();
  const losses = text("ui.health.count.ownership_losses").replace("{{days}}", "7").replace("{{value}}", "2");
  await expect(counts.getByText(losses, { exact: true })).toBeVisible();
  await translated(page);
  // Long messages and the counts wrap inside the card at the narrowest layout; nothing spills out.
  const spills = await health.evaluate(section => {
    const edge = section.getBoundingClientRect().right + 0.5;
    return [...section.querySelectorAll("li p, [data-health-counts] > span")]
      .filter(node => node.scrollWidth > node.clientWidth + 1 || node.getBoundingClientRect().right > edge)
      .map(node => node.textContent);
  });
  expect(spills).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: path.join(output, `health-standing-${info.project.name}.png`), fullPage: false });
});

test("on a later visit the system state stays put as the health check comes", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  // A first visit keeps the drawn heights.
  await page.goto("/data");
  await expect(page.locator("#data-system dl")).toBeVisible();
  await expect(page.locator("#data-health [data-health-loading]")).toHaveCount(0);
  await expect(page.locator("[data-system-loading]")).toHaveCount(0);
  const top = () => page.locator("#data-system").evaluate((node) => Math.round(node.getBoundingClientRect().top));
  const settled = await top();
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route(/\/api\/v1\/system(\/health)?$/, async (route) => {
    await held;
    await route.continue().catch(() => undefined);
  });
  await page.reload();
  await expect(page.locator("[data-health-loading]")).toBeVisible();
  await expect(page.locator("[data-system-loading]")).toBeVisible();
  expect(Math.abs(await top() - settled)).toBeLessThanOrEqual(2);
  release();
  await expect(page.locator("[data-health-loading]")).toHaveCount(0);
  await expect(page.locator("[data-system-loading]")).toHaveCount(0);
  expect(Math.abs(await top() - settled)).toBeLessThanOrEqual(2);
});

test("a problem says what to do, and a problem's own address brings it into view", async ({ page, text }) => {
  const late = "daily_prices_late|2026-10-09";
  await page.setViewportSize({ width: 1366, height: 500 });
  await page.route("**/api/v1/system/health", route => route.fulfill({ json: {
    status: "issues", checked_at: sample.clock, groups: [
      ...Array.from({ length: 8 }, (_, index) => ({ key: `backup_stale|${index}`, severity: "critical", count: 1,
        message: JSON.stringify({ code: "health.backup_none", params: {} }),
        action: { kind: "command", value: "./iirp backup" } })),
      { key: late, severity: "critical", count: 2, action: { kind: "tasks", value: "prices" },
        message: JSON.stringify({ code: "health.daily_prices_late", params: { count: 2, day: "2026-10-09" } }) },
    ],
  } }));
  await page.goto("/insiders");
  await (await openMenu(page)).locator("[data-menu-issue]").last().click();
  const problem = page.locator(`[id="data-health/${late}"]`);
  await expect(problem).toBeInViewport();
  await expect(problem).toBeFocused();
  await expect(problem).toContainText(text("ui.health.todo.tasks"));
  await expect(page.locator("#data-health li").first()).toContainText(text("ui.health.command.backup_stale"));
  await expect(page.locator("#data-health li code").first()).toHaveText("./iirp backup");
});
