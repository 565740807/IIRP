import { test, expect, translated, sample, openTasks, tasksMark } from "./fixtures";

// Task lists carry totals and the current step; per-ticker detail is read only for one batch.
test("task table and drawer show list summaries", async ({ page, text }) => {
  const summary = {
    id: "summary-task", analysis_id: null, kind: "market_history", title: "SYNTHETIC summary",
    status: "RUNNING", activity_status: "RUNNING", params: {}, created_at: sample.clock,
    updated_at: sample.clock, parent_id: null, requested_action: null, trigger: "manual",
    policy_key: null, history_count: 1, scopes_total: 4, scopes_ready: 1, jobs_done: 3,
    jobs_total: 5, stage: JSON.stringify({ code: "batch.waiting_jobs", params: {} }),
    wait_reason: null,
  };
  await page.route(/\/api\/v1\/batches\?/, (route) => route.fulfill({ json: {
    items: [summary], next_cursor: null,
    counts: { running: 1, waiting: 0, attention: 0, history: 0 },
  } }));
  const progress = (done: number, total: number) =>
    text("ui.tasks.progress").replace("{{done}}", String(done)).replace("{{total}}", String(total));
  await page.goto("/data?tab=tasks");
  const tasks = page.locator("#data-tasks");
  await expect(tasks.getByText("SYNTHETIC summary", { exact: true })).toBeVisible();
  await expect(tasks).toContainText(progress(3, 5));
  await expect(tasksMark(page)).toHaveAttribute("data-count", "1");
  await openTasks(page, text);
  const drawer = page.getByRole("dialog");
  await expect(drawer).toContainText(progress(1, 4));
  await expect(drawer).toContainText(text("batch.waiting_jobs"));
  await translated(page);
});

// Both updates start work in the background; the reader's own tasks, which the top bar counts, are
// read as soon as the request settles rather than at their next poll, a minute away.
test("updating the index lists or daily prices reads the tasks again", async ({
  page, text,
}) => {
  // Idle everywhere, so nothing on the page polls within the test's window. The updates
  // are answered here: the clock's shared data queues no work.
  await page.route(/\/api\/v1\/batches\?/, (route) => route.fulfill({ json: {
    items: [], next_cursor: null, counts: { running: 0, waiting: 0, attention: 0, history: 0 },
  } }));
  const idleLists = async () => {
    const lists = await (await page.request.get("/api/v1/index-constituents")).json();
    return { ...lists, items: lists.items.map((item: object) => ({ ...item, running: false })) };
  };
  const idlePrices = async () => {
    const state = await (await page.request.get("/api/v1/long-prices/refresh")).json();
    return { ...state, status: "idle", due: Math.max(state.due, 1) };
  };
  let posted = "";
  await page.route("**/api/v1/index-constituents", async (route) =>
    route.fulfill({ json: await idleLists() }));
  await page.route("**/api/v1/index-constituents/refresh", async (route) => {
    posted = "index";
    return route.fulfill({ status: 202, json: await idleLists() });
  });
  await page.route("**/api/v1/long-prices/refresh", async (route) => {
    if (route.request().method() !== "POST") return route.fulfill({ json: await idlePrices() });
    posted = "prices";
    return route.fulfill({ status: 202, json: await idlePrices() });
  });
  await page.goto("/data?tab=tasks");
  await expect(page.locator("#data-tasks")).toContainText(text("ui.data.empty.active"));
  const subject = (name: string) => page.locator(`[data-subject=${name}]`);
  for (const [action, name, button] of [
    ["index", "automatic", page.locator("#data-index-lists")
      .getByRole("button", { name: text("ui.index_lists.update_now"), exact: true })],
    ["prices", "prices", page.locator("[data-long-refresh-button]")],
  ] as const) {
    await subject(name).click();
    await expect(button).toBeEnabled();
    const read = page.waitForRequest((request) => {
      const url = new URL(request.url());
      return posted === action && request.method() === "GET"
        && url.pathname === "/api/v1/batches" && url.searchParams.get("view") === "personal";
    }, { timeout: 4_000 });
    await button.click();
    await read;
  }
});

// A paused task leaves "Active" for "Needs attention"; both lists say so and lead there.
test("pausing a task says where it went, on the Data page and in the drawer", async ({
  page, text,
}) => {
  const running = {
    id: "pause-task", analysis_id: null, kind: "market_history", title: "SYNTHETIC pause",
    status: "RUNNING", activity_status: "RUNNING", params: {}, created_at: sample.clock,
    updated_at: sample.clock, parent_id: null, requested_action: null, trigger: "manual",
    policy_key: null, history_count: 1, scopes_total: 1, scopes_ready: 0, jobs_done: 0,
    jobs_total: 2, stage: null, wait_reason: null,
  };
  let paused = false;
  await page.route(/\/api\/v1\/batches\?/, (route) => {
    const attention = new URL(route.request().url()).searchParams.get("category") === "attention";
    const items = paused === attention ? [{ ...running, status: paused ? "PAUSED" : "RUNNING",
      activity_status: paused ? "PAUSED" : "RUNNING" }] : [];
    return route.fulfill({ json: { items, next_cursor: null,
      counts: { running: paused ? 0 : 1, waiting: 0, attention: paused ? 1 : 0, history: 0 } } });
  });
  await page.route("**/api/v1/batches/pause-task/actions", (route) => {
    paused = true;
    return route.fulfill({ status: 202, json: { ...running, status: "PAUSED" } });
  });
  await page.goto("/data?tab=tasks");
  const tasks = page.locator("#data-tasks");
  const pause = text("ui.tasks.action.pause");
  await tasks.getByRole("button", { name: pause, exact: true }).click();
  const notice = tasks.locator("[data-paused-notice]");
  await expect(notice).toContainText(text("ui.tasks.paused_notice"));
  await notice.getByRole("button", { name: text("ui.tasks.paused_show") }).click();
  await expect(page).toHaveURL(/category=attention/);
  await expect(notice).toHaveCount(0);
  await expect(tasks.getByText("SYNTHETIC pause", { exact: true })).toBeVisible();

  paused = false;
  await page.goto("/data?tab=tasks");
  await openTasks(page, text);
  const drawer = page.getByRole("dialog");
  await drawer.getByRole("button", { name: pause, exact: true }).click();
  const drawn = drawer.locator("[data-paused-notice]");
  await expect(drawn).toContainText(text("ui.tasks.paused_notice"));
  await drawn.getByRole("button", { name: text("ui.tasks.paused_show") }).click();
  await expect(drawer.locator('[data-value="attention"]')).toHaveAttribute("data-state", "on");
  await expect(drawn).toHaveCount(0);
  await expect(drawer.getByText("SYNTHETIC pause", { exact: true })).toBeVisible();
});

// Ticker-list titles share their start: the table gives them two lines and the whole on hover.
test("long task titles take two lines in the table and show whole on hover", async ({
  page, text,
}, info) => {
  const title = (index: number) => JSON.stringify({ code: "batch.title.insider_prices",
    params: { symbols: "API, BJRI, FE", count: 10 + index } });
  const items = [0, 1, 2].map((index) => ({
    id: `long-${index}`, analysis_id: null, kind: "market_history", title: title(index),
    status: "QUEUED", activity_status: "QUEUED", params: {}, created_at: sample.clock,
    updated_at: sample.clock, parent_id: null, requested_action: null, trigger: "automatic",
    policy_key: null, history_count: 1, scopes_total: 0, scopes_ready: 0, jobs_done: 0,
    jobs_total: 0, stage: null, wait_reason: null,
  }));
  await page.route(/\/api\/v1\/batches\?/, (route) => route.fulfill({ json: {
    items, next_cursor: null, counts: { running: 3, waiting: 0, attention: 0, history: 0 } } }));
  for (const [width, height] of [[1366, 768], [1440, 900]]) {
    await page.setViewportSize({ width, height });
    await page.goto("/data?tab=tasks");
    const cells = page.locator("#data-tasks [data-row-id] p.font-medium");
    await expect(cells).toHaveCount(3);
    // Lines are the text's distinct line boxes, whatever the computed line height says.
    const shown = await cells.evaluateAll((nodes) => nodes.map((node) => {
      const range = document.createRange();
      range.selectNodeContents(node);
      const tops = new Set([...range.getClientRects()].map((rect) => Math.round(rect.top)));
      return { title: node.getAttribute("title"), cut: node.scrollHeight > node.clientHeight + 1, lines: tops.size };
    }));
    for (const [index, cell] of shown.entries()) {
      expect(cell.title).toBe(text("batch.title.insider_prices_other")
        .replace("{{symbols}}", "API, BJRI, FE").replace("{{count}}", String(10 + index)));
      expect(cell.cut, `${width} ${cell.title}`).toBe(false);
      expect(cell.lines).toBeLessThanOrEqual(2);
    }
    await page.locator("#data-tasks").scrollIntoViewIfNeeded();
    await page.locator("#data-tasks").screenshot({
      path: info.outputPath(`task-titles-${width}.png`) });
  }
});
