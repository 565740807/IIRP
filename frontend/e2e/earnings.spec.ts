import {
  test, expect, sample, output, translated, editConditions, modal, tasksMark,
} from "./fixtures";
import type { Locator, Page } from "@playwright/test";
import path from "node:path";

async function expectConflictTooltip(page: Page, trigger: Locator) {
  // Result headers above the table may still be loading after its rows appear.
  // Their final height must be known before choosing the hover position.
  await expect(page.locator('#e-summary [aria-busy="true"]')).toHaveCount(0);
  // A real wheel gesture takes over from reading-position restoration after reload.
  // Programmatic focus/scroll alone can be restored away and dismiss the tooltip.
  await page.mouse.wheel(0, 1);
  await trigger.scrollIntoViewIfNeeded();
  // hover waits for a stable, unobstructed target after scrolling.
  await trigger.hover();
  await expect(page.getByRole("tooltip")).toBeVisible();
  await expect(page.getByRole("tooltip")).toContainText("16:41");
}

/**
 * Moves the page's clock on by one re-read of the dates (1.5 s while they are fetched) until
 * ``check`` holds, instead of waiting for the reads in real time.
 */
async function nextReads(page: Page, check: () => Promise<void>) {
  await expect(async () => {
    await page.clock.fastForward(1500);
    await check();
  }).toPass({ intervals: [100], timeout: 10_000 });
}

// Source APIs are simulated; no provider or worker runs in this disposable stack.
test("review dates, daily changes, publication candles and lazy grid", async ({ page, text }, info) => {
  const result = await (await page.request.get(`/api/v1/events/analyses/${sample.earnings}`)).json();
  const events = result.tickers[0].result.rows.map((row: any, i: number) => ({ ...row, accession: `synthetic-${i}`, date_source: "sec_yahoo", source_url: "https://www.sec.gov/Archives/", earnings: { eps_estimate: 1.5, eps_actual: 1.6 }, eps_surprise: 6.67 }));
  await page.route("**/api/v1/events/earnings-dates", route => route.fulfill({ json: { batch_id: "synthetic-dates" }, status: 202 }));
  await page.route("**/api/v1/events/earnings-dates/synthetic-dates", route => route.fulfill({ json: { batch_id: "synthetic-dates", status: "SUCCEEDED", events, progress: { checked: 3, total: 3, failed: 0, remaining_seconds: 0, discovering: false }, errors: [], fetched_at: sample.clock } }));
  await page.route("**/api/v1/events/sets", async route => {
    if (route.request().method() !== "POST") return route.continue();
    const body = route.request().postDataJSON();
    expect(JSON.parse(body.text).events).toHaveLength(2);
    await route.fulfill({ status: 201, json: { set: { id: "synthetic", kind: "earnings", title: "SYNTHETIC", events }, analysis: { analysis_id: sample.earnings, batch_id: result.batch_id, reused: true } } });
  });
  // The result's saved set holds the confirmed dates, as the set just created would.
  await page.route(`**/api/v1/events/sets/${result.event_set_id}`, async route => {
    const set = await (await route.fetch()).json();
    await route.fulfill({ json: { ...set, events } });
  });
  await page.goto("/analysis/earnings");
  await page.getByLabel(text("ui.events.dates.symbol"), { exact: true }).fill("DEMO");
  await page.getByRole("button", { name: text("ui.events.dates.fetch"), exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(page.getByTestId("earnings-date-list")).toBeVisible();
  await expect(dialog.locator("[data-row-id]")).toHaveCount(3);
  // The time field is a 24-hour HH:MM text field whatever the browser's region: no AM/PM, invalid input is flagged and not kept.
  const clock = dialog.getByLabel(text("ui.events.dates.time"), { exact: true });
  await expect(clock.first()).toHaveValue("16:05");
  await expect(clock.nth(1)).toHaveValue("07:00");
  await clock.nth(1).fill("7:5");
  await expect(clock.nth(1)).toHaveAttribute("aria-invalid", "true");
  await clock.nth(1).blur();
  await expect(clock.nth(1)).toHaveValue("07:00");
  await expect(clock.nth(1)).toHaveAttribute("aria-invalid", "false");
  await clock.nth(1).fill("07:10");
  await expect(clock.nth(1)).toHaveAttribute("aria-invalid", "false");
  await expect(dialog).not.toContainText(/\b[AP]M\b/);
  // Editing a determined row back to unknown must not bypass the analysis gate.
  const publicationSession = dialog.getByLabel(text("ui.events.col.session"), { exact: true }).first();
  const originalSession = await publicationSession.inputValue();
  await publicationSession.selectOption("unknown");
  await expect(dialog.getByRole("button", { name: text("ui.analysis.form.run"), exact: true })).toBeDisabled();
  await page.screenshot({ path: path.join(output, `manual-unknown-${info.project.name}-1440.png`) });
  await publicationSession.selectOption(originalSession);
  await expect(dialog.getByRole("button", { name: text("ui.analysis.form.run"), exact: true })).toBeEnabled();
  const publicationDate = dialog.getByLabel(text("ui.events.col.date"), { exact: true }).first();
  const originalDate = await publicationDate.inputValue();
  await publicationDate.fill("");
  await expect(dialog.getByRole("button", { name: text("ui.analysis.form.run"), exact: true })).toBeDisabled();
  await page.screenshot({ path: path.join(output, `manual-empty-date-${info.project.name}-1440.png`) });
  await publicationDate.fill(originalDate);
  await expect(dialog.getByRole("button", { name: text("ui.analysis.form.run"), exact: true })).toBeEnabled();
  await page.screenshot({ path: path.join(output, `dates-${info.project.name}-1440.png`) });
  await dialog.getByRole("button", { name: text("ui.events.dates.remove"), exact: true }).first().click();
  await dialog.getByRole("button", { name: text("ui.analysis.form.run"), exact: true }).click();
  // The analysis is an existing frozen fixture, so the review modal can close on navigation.
  await page.keyboard.press("Escape");
  // The result folds the conditions; the drawer offers the background prompt for confirmed dates.
  await expect(page.locator("[data-summary-item=tickers]")).toHaveValue("DEMO");
  const drawer = await editConditions(page);
  await drawer.getByText(text("ui.events.dates.ai_optional"), { exact: true }).click();
  await expect(drawer.getByLabel(text("ui.events.dates.prompt_mode"), { exact: true }))
    .toHaveValue("earnings_context");
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);
  await expect(page.getByTestId("earnings-daily-table")).toBeVisible();
  await expect(page.getByTestId("earnings-daily-table").locator("thead th")).toHaveCount(13);
  await page.getByTestId("earnings-daily").scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(output, `daily-${info.project.name}-1440.png`) });
  const range = (n: number) => page.getByRole("radiogroup", { name: text("ui.events.daily.range"), exact: true })
    .locator(`[data-value="${n}"]`).click();
  await range(3);
  await expect(page).toHaveURL(/daily_n=3/);
  await expect(page.getByTestId("earnings-daily-table").locator("thead th")).toHaveCount(9);
  await range(10);
  await expect(page.getByTestId("earnings-daily-table").locator("thead th")).toHaveCount(23);
  await range(5);
  // Each change reloads the table from the server; act on the reloaded rows only.
  await expect(page.getByTestId("earnings-daily-table").locator("thead th")).toHaveCount(13);
  await page.getByTestId("earnings-daily-table").locator("tbody button").first().click();
  await expect(page.getByTestId("earnings-expanded-candle").locator("canvas")).toBeVisible();
  await page.getByTestId("earnings-expanded-candle").scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(output, `expanded-${info.project.name}-1440.png`) });
  const session = page.locator("[data-event-filters]").getByLabel(text("ui.events.filter.session_label"), { exact: true });
  await session.selectOption("before_open");
  await expect(page.getByTestId("earnings-daily-table").locator("tbody tr")).toHaveCount(1);
  await session.selectOption("");
  await expect(page.getByTestId("earnings-daily-table").locator("tbody tr")).toHaveCount(3);
  await page.getByTestId("earnings-daily").locator('[data-value="grid"]').click();
  await expect(page.getByTestId("earnings-candle-grid")).toBeVisible();
  await expect(page.getByTestId("earnings-small-candle")).toHaveCount(3);
  await page.getByTestId("earnings-candle-grid").scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(output, `grid-${info.project.name}-1440.png`) });
  for (const width of [1366, 1440, 1920]) {
    await page.setViewportSize({ width, height: 1000 });
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
  await translated(page);
});

test("dates arrive before verification and continue after closing or reloading", async ({ page, text }, info) => {
  const result = await (await page.request.get(`/api/v1/events/analyses/${sample.earnings}`)).json();
  const source = result.tickers[0].result.rows.map((row: any, i: number) => ({ ...row, accession: `synthetic-${i}`, date_source: "sec_yahoo", earnings: { eps_actual: 1.6, eps_estimate: 1.5 } }));
  let ready = false;
  let timingPending = true;
  let discovering = true;
  let checked = 1;
  let waitingRetry = false;
  let state = "RUNNING";
  let creates = 0;
  let controls: string[] = [];
  let summaryReads = 0;
  await page.route(/\/api\/v1\/batches\?/, async route => {
    const active = creates > 0 && state === "RUNNING";
    // The badge needs only the simulated batch. A real fetch can outlive an
    // invalidated summary request and attempt to fulfill an already cancelled route.
    await route.fulfill({ json: {
      counts: { running: active ? 1 : 0, waiting: 0, attention: 0 },
      items: active ? [{ status: "RUNNING" }] : [],
    } });
    summaryReads++;
  });
  await page.route("**/api/v1/events/earnings-dates", route => {
    creates++;
    return route.fulfill({ status: 202, json: { batch_id: "progress-dates" } });
  });
  await page.route("**/api/v1/events/earnings-dates/progress-dates", route => route.fulfill({ json: {
    batch_id: "progress-dates", status: state,
    events: ready ? source.map((row: any, i: number) => ({ ...row, timing_pending: timingPending, session: timingPending ? "unknown" : row.session, announced_at: timingPending ? null : row.announced_at, header_status: i < checked ? "verified" : "pending" })) : [],
    progress: { checked, total: 32, failed: state === "PARTIAL" ? 1 : 0, remaining_seconds: state === "RUNNING" && !waitingRetry ? 40 : null, pending_remaining_seconds: state === "RUNNING" && !waitingRetry ? 4 : null, waiting_retry: waitingRetry, discovering },
    errors: [], fetched_at: sample.clock,
  } }));
  await page.route("**/api/v1/batches/progress-dates/actions", route => {
    const action = route.request().postDataJSON().action;
    controls.push(action);
    state = action === "cancel" ? "CANCELLED" : "RUNNING";
    return route.fulfill({ json: { batch_id: "progress-dates", reused: false, batch: {} } });
  });
  await page.clock.install({ time: new Date(sample.clock) });
  await page.goto("/analysis/earnings");
  await page.getByLabel(text("ui.events.dates.symbol"), { exact: true }).fill("NFLX");
  await expect.poll(() => summaryReads).toBeGreaterThan(0);
  await page.getByRole("button", { name: text("ui.events.dates.fetch"), exact: true }).click();
  const dialog = page.getByRole("dialog");
  const list = page.getByTestId("earnings-date-list");
  await expect(page.getByTestId("earnings-date-progress")).toBeVisible();
  await expect(list).not.toBeVisible();
  await page.screenshot({ path: path.join(output, `fetching-${info.project.name}-1440.png`) });
  ready = true;
  await nextReads(page, () => expect(list).toBeVisible({ timeout: 250 }));
  const run = dialog.getByRole("button", { name: text("ui.analysis.form.run"), exact: true });
  await expect(run).toBeDisabled();
  await expect(list).toContainText(text("ui.events.dates.timing_pending"));
  await expect(dialog.getByLabel(text("ui.events.col.session"), { exact: true }).first()).toBeDisabled();
  await expect(dialog.getByLabel(text("ui.events.dates.time"), { exact: true })).toHaveCount(0);
  timingPending = false;
  await nextReads(page, () => expect(dialog.getByLabel(text("ui.events.col.session"),
    { exact: true }).first()).toBeEnabled({ timeout: 250 }));
  // Consensus rows still cannot start while archives may add unresolved rows.
  await expect(run).toBeDisabled();
  discovering = false;
  await nextReads(page, () => expect(run).toBeEnabled({ timeout: 250 }));
  await expect(list).toContainText(text("ui.events.dates.header.pending"));
  await expect(page.getByTestId("earnings-date-progress")).toContainText("1/32");
  // Creating the batch refreshes the task entry without its idle 15-second wait.
  await expect(tasksMark(page)).toHaveAttribute("data-count", "1", { timeout: 5000 });
  // Edits and removals survive later source updates; untouched fields keep updating.
  await dialog.getByLabel(text("ui.events.dates.eps_actual"), { exact: true }).first().fill("2.5");
  await page.screenshot({ path: path.join(output, `progress-${info.project.name}-1440.png`) });
  await page.keyboard.press("Escape");
  await expect(dialog).not.toBeVisible();
  checked = 2;
  await page.getByRole("button", { name: new RegExp(text("ui.events.dates.review").split("{{")[0]) }).click();
  await expect(page.getByTestId("earnings-date-progress")).toContainText("2/32");
  await expect(dialog.getByLabel(text("ui.events.dates.eps_actual"), { exact: true }).first()).toHaveValue("2.5");
  expect(creates).toBe(1);
  expect(controls).toEqual([]);
  await page.reload();
  await page.getByRole("button", { name: new RegExp(text("ui.events.dates.review").split("{{")[0]) }).click();
  await expect(page.getByTestId("earnings-date-progress")).toContainText("2/32");
  // A correction outlives the reload, as the list does.
  await expect(dialog.getByLabel(text("ui.events.dates.eps_actual"), { exact: true }).first()).toHaveValue("2.5");
  expect(creates).toBe(1);
  waitingRetry = true;
  await nextReads(page, () => expect(dialog).toContainText(text(info.project.name === "en"
    ? "events.dates.header_retry_other" : "events.dates.header_retry").replace("{{count}}", "30"),
  { timeout: 250 }));
  await expect(dialog).not.toContainText(text("events.dates.checking_progress").replace("{{checked}}", "2").replace("{{total}}", "32").replace("{{seconds}}", "40"));
  checked = 31;
  await nextReads(page, () => expect(dialog).toContainText(text(info.project.name === "en"
    ? "events.dates.header_retry_one" : "events.dates.header_retry").replace("{{count}}", "1"),
  { timeout: 250 }));
  checked = 2;
  waitingRetry = false;
  await dialog.getByRole("button", { name: text("ui.events.dates.stop"), exact: true }).click();
  await expect(page.getByTestId("earnings-date-progress")).toContainText(text("ui.events.dates.state.CANCELLED"));
  await expect(list).toBeVisible();
  expect(controls).toEqual(["cancel"]);
  await expect(page.locator('[data-tasks-mark][data-count="1"]')).toHaveCount(0, { timeout: 5000 });
  await dialog.getByRole("button", { name: text("ui.events.dates.retry_fetch"), exact: true }).click();
  await expect(dialog.getByRole("button", { name: text("ui.events.dates.stop"), exact: true }))
    .toBeVisible();
  await expect(page.getByTestId("earnings-date-progress")).toContainText("2/32");
  await expect.poll(() => controls).toEqual(["cancel", "continue_remaining"]);
  state = "PARTIAL";
  await nextReads(page, () => expect(page.getByTestId("earnings-date-progress"))
    .toContainText(text("ui.events.dates.state.PARTIAL"), { timeout: 250 }));
  await dialog.getByRole("button", { name: text("ui.events.dates.retry_fetch"), exact: true }).click();
  await expect(dialog.getByRole("button", { name: text("ui.events.dates.stop"), exact: true }))
    .toBeVisible();
  await expect(page.getByTestId("earnings-date-progress")).toContainText("2/32");
  await expect.poll(() => controls)
    .toEqual(["cancel", "continue_remaining", "retry_failed"]);
  state = "SUCCEEDED"; checked = 32;
  await nextReads(page, () => expect(page.getByTestId("earnings-date-progress"))
    .toContainText(text("ui.events.dates.state.SUCCEEDED"), { timeout: 250 }));
  await expect(list).not.toContainText(text("ui.events.dates.header.pending"));
  await page.screenshot({ path: path.join(output, `checked-${info.project.name}-1440.png`) });
  expect(creates).toBe(1);
});

for (const outcome of ["PARTIAL", "CANCELLED", "header_clock_missing"]) {
  test(`resolve or remove a pending row after ${outcome}`, async ({ page, text }, info) => {
    const counted = (key: string, count: number) => text(info.project.name === "en" ? `${key}_${count === 1 ? "one" : "other"}` : key).replace("{{count}}", String(count));
    const result = await (await page.request.get(`/api/v1/events/analyses/${sample.earnings}`)).json();
    const base = result.tickers[0].result.rows[0];
    const running = outcome === "header_clock_missing";
    const events = [
      { ...base, accession: "unresolved", date_source: "sec", session: "unknown", announced_at: null,
        timing_pending: true, date_pending: true, header_status: running ? "review" : "failed", fiscal_year: null, fiscal_quarter: null },
      { ...base, accession: "resolved", date_source: "sec", header_status: "verified", fiscal_year: null, fiscal_quarter: null },
    ];
    await page.route("**/api/v1/events/earnings-dates", route => route.fulfill({ status: 202, json: { batch_id: "manual-dates" } }));
    await page.route("**/api/v1/events/earnings-dates/manual-dates", route => route.fulfill({ json: {
      batch_id: "manual-dates", status: running ? "RUNNING" : outcome, events,
      progress: { checked: 1, total: 2, failed: running ? 0 : 1, remaining_seconds: running ? 5 : null,
        pending_remaining_seconds: running ? 1 : null, discovering: false, discovery_incomplete: outcome === "PARTIAL" }, errors: [], fetched_at: sample.clock,
    } }));
    await page.goto("/analysis/earnings");
    await page.getByRole("button", { name: text("ui.events.dates.fetch"), exact: true }).click();
    const dialog = page.getByRole("dialog");
    const run = dialog.getByRole("button", { name: text("ui.analysis.form.run"), exact: true });
    await expect(run).toBeDisabled();
    const session = dialog.getByLabel(text("ui.events.col.session"), { exact: true }).first();
    const date = dialog.getByLabel(text("ui.events.col.date"), { exact: true }).first();
    await expect(session).toBeEnabled();
    await expect(date).toBeEnabled();
    if (!running) {
      await expect(dialog).toContainText(counted("ui.events.dates.unresolved_stopped", 1));
      await expect(dialog).not.toContainText(counted("ui.events.dates.unresolved", 1).replace("{{seconds}}", "0"));
    }
    await date.fill(base.date);
    await session.selectOption("after_close");
    await expect(run).toBeEnabled();
    if (outcome === "PARTIAL") await expect(dialog).toContainText(text("ui.events.dates.discovery_partial"));
    await expect(dialog).toContainText(counted("ui.events.dates.missing_fiscal", 2));
    await expect.poll(() => dialog.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
    await page.screenshot({ path: path.join(output, `${outcome}-manual-${info.project.name}-1440.png`) });
    // A subsequent source poll must preserve the manual decision.
    if (running) {
      await page.waitForResponse("**/api/v1/events/earnings-dates/manual-dates");
      await expect(session).toHaveValue("after_close");
      await expect(run).toBeEnabled();
    }
    await session.selectOption("unknown");
    await expect(run).toBeDisabled();
    await dialog.getByRole("button", { name: text("ui.events.dates.remove"), exact: true }).first().click();
    await expect(dialog.locator("[data-row-id]")).toHaveCount(1);
    await expect(run).toBeEnabled();
    await expect(dialog).toContainText(counted("ui.events.dates.missing_fiscal", 1));
    await page.screenshot({ path: path.join(output, `${outcome}-deleted-${info.project.name}-1440.png`) });
    // An incomplete manual fiscal period still permits analysis and is omitted.
    await dialog.getByLabel(text("ui.events.dates.fiscal_year"), { exact: true }).fill("2024");
    let submitted = false;
    await page.route("**/api/v1/events/sets", async route => {
      if (route.request().method() !== "POST") return route.continue();
      const saved = JSON.parse(route.request().postDataJSON().text).events;
      expect(saved).toHaveLength(1);
      expect(saved[0].fiscal_year).toBeUndefined();
      expect(saved[0].fiscal_quarter).toBeUndefined();
      submitted = true;
      await route.fulfill({ status: 201, json: { set: { id: "manual", kind: "earnings", title: "SYNTHETIC", events: saved }, analysis: { analysis_id: sample.earnings, batch_id: result.batch_id, reused: true } } });
    });
    await expect(run).toBeEnabled();
    await run.click();
    await expect.poll(() => submitted).toBe(true);
  });
}

test.describe("uncertain duplicate quarter", () => {
  // The restored row reaches the real server, which rejects a second release in one quarter.
  test.use({ expectedApiFailures: [{ path: "/api/v1/events/sets", status: 422 }] });

  test("is left out, can be restored and is checked again", async ({ page, text }, info) => {
    const result = await (await page.request.get(`/api/v1/events/analyses/${sample.earnings}`))
      .json();
    const ticker = result.tickers[0].result.rows[0].ticker;
    const row = (date: string, quarter: number, extra: object = {}) => ({
      ticker, date, session: "after_close", announced_at: `${date}T16:05:00-04:00`,
      name: "8-K 2.02", fiscal_year: 2025, fiscal_quarter: quarter, date_source: "sec_yahoo",
      header_status: "verified", source_url: "https://www.sec.gov/Archives/",
      accession: `dup-${date}`, source_keys: [`dup-${date}`],
      earnings: { eps_estimate: 1.5, eps_actual: 1.6 }, eps_surprise: 6.67, ...extra,
    });
    // The shape of a segment recast filed under Item 2.02 days before the quarterly release.
    const recast = { date_source: "sec", earnings: null, eps_surprise: null, uncertain: true,
      dropped_duplicate: true };
    const events = [row("2025-07-24", 2), row("2025-04-24", 1), row("2025-04-17", 1, recast),
      row("2025-01-30", 4, { fiscal_year: 2024 })];
    const submitted: any[][] = [];
    await page.route("**/api/v1/events/earnings-dates",
      route => route.fulfill({ status: 202, json: { batch_id: "dup-dates" } }));
    await page.route("**/api/v1/events/earnings-dates/dup-dates", route => route.fulfill({ json: {
      batch_id: "dup-dates", status: "SUCCEEDED", events, errors: [], fetched_at: sample.clock,
      progress: { checked: 4, total: 4, failed: 0, discovering: false, remaining_seconds: null,
        pending_remaining_seconds: null },
    } }));
    await page.route("**/api/v1/events/sets", async route => {
      if (route.request().method() !== "POST") return route.continue();
      submitted.push(JSON.parse(route.request().postDataJSON().text).events);
      if (submitted.length === 1) return route.continue();
      await route.fulfill({ status: 201, json: {
        set: { id: "synthetic", kind: "earnings", title: "SYNTHETIC", events },
        analysis: { analysis_id: sample.earnings, batch_id: result.batch_id, reused: true },
      } });
    });
    await page.goto("/analysis/earnings");
    await page.getByRole("button", { name: text("ui.events.dates.fetch"), exact: true }).click();
    const dialog = page.getByRole("dialog");
    const notice = dialog.getByTestId("earnings-date-dropped");
    const run = dialog.getByRole("button", { name: text("ui.analysis.form.run"), exact: true });
    await expect(dialog.locator("[data-row-id]")).toHaveCount(3);
    const dropped = `ui.events.dates.dropped${info.project.name === "en" ? "_one" : ""}`;
    await expect(notice).toContainText(text(dropped).replace("{{count}}", "1"));
    await expect(run).toBeEnabled();
    const shot = (name: string) =>
      path.join(output, `duplicate-${name}-${info.project.name}-1440.png`);
    await page.screenshot({ path: shot("dropped") });
    const restore = text("ui.events.dates.restore");
    await notice.getByRole("button", { name: restore, exact: true }).click();
    await expect(notice).toHaveCount(0);
    const rows = dialog.locator("[data-row-id]");
    await expect(rows).toHaveCount(4);
    await expect(rows.nth(2)).toContainText(text("ui.events.preview.uncertain"));
    await run.click();
    // The issue names the column the reader sees, followed by the JSON key.
    const issue = dialog.getByRole("alert").filter({ hasText: "FY2025 Q1" });
    await expect(issue).toContainText(text("events.input.field_label")
      .replace("{{label}}", text("ui.events.dates.fiscal")).replace("{{key}}", "fiscal_quarter"));
    await rows.nth(2).scrollIntoViewIfNeeded();
    await page.screenshot({ path: shot("restored") });
    expect(submitted[0].map((event: any) => event.date))
      .toEqual(["2025-07-24", "2025-04-24", "2025-04-17", "2025-01-30"]);
    // A new visit starts without the uncertain row again, and the list goes straight to analysis.
    await page.reload();
    const review = new RegExp(text("ui.events.dates.review").split("{{")[0]);
    await page.getByRole("button", { name: review }).click();
    await expect(notice).toBeVisible();
    await expect(dialog.locator("[data-row-id]")).toHaveCount(3);
    await run.click();
    await expect.poll(() => submitted.length).toBe(2);
    expect(submitted[1].map((event: any) => event.date))
      .toEqual(["2025-07-24", "2025-04-24", "2025-01-30"]);
    expect(submitted[1].every((event: any) => !("dropped_duplicate" in event))).toBe(true);
    await translated(page);
  });
});

test("Yahoo row keeps its identity through date and session edits and removal", async ({ page, text }) => {
  const result = await (await page.request.get(`/api/v1/events/analyses/${sample.earnings}`)).json();
  const base = result.tickers[0].result.rows[0];
  const events = [{ ...base, accession: null, date_source: "yahoo" }, { ...base, accession: "sec-other", date_source: "sec" }];
  await page.route("**/api/v1/events/earnings-dates", route => route.fulfill({ status: 202, json: { batch_id: "yahoo-edit" } }));
  await page.route("**/api/v1/events/earnings-dates/yahoo-edit", route => route.fulfill({ json: {
    batch_id: "yahoo-edit", status: "SUCCEEDED", events, progress: { checked: 1, total: 1, failed: 0,
      discovering: false, remaining_seconds: null, pending_remaining_seconds: null }, errors: [], fetched_at: sample.clock,
  } }));
  await page.goto("/analysis/earnings");
  await page.getByRole("button", { name: text("ui.events.dates.fetch"), exact: true }).click();
  const dialog = page.getByRole("dialog");
  const row = dialog.locator("[data-row-id]").first();
  const changedDate = base.date === "2024-01-02" ? "2024-01-03" : "2024-01-02";
  await row.getByLabel(text("ui.events.col.date"), { exact: true }).fill(changedDate);
  await expect(row.getByLabel(text("ui.events.col.date"), { exact: true })).toHaveValue(changedDate);
  await row.getByLabel(text("ui.events.col.session"), { exact: true }).selectOption("before_open");
  await expect(row.getByLabel(text("ui.events.col.session"), { exact: true })).toHaveValue("before_open");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: new RegExp(text("ui.events.dates.review").split("{{")[0]) }).click();
  await expect(row.getByLabel(text("ui.events.col.date"), { exact: true })).toHaveValue(changedDate);
  await expect(row.getByLabel(text("ui.events.col.session"), { exact: true })).toHaveValue("before_open");
  await row.getByRole("button", { name: text("ui.events.dates.remove"), exact: true }).click();
  await expect(dialog.locator("[data-row-id]")).toHaveCount(1);
});

test("stopping discovery explains missing pages and later headers flag a manual conflict", async ({ page, text }) => {
  const result = await (await page.request.get(`/api/v1/events/analyses/${sample.earnings}`)).json();
  const base = result.tickers[0].result.rows[0];
  let state = "RUNNING";
  let resumed = false;
  await page.route("**/api/v1/events/earnings-dates", route => route.fulfill({ status: 202, json: { batch_id: "stop-discovery" } }));
  await page.route("**/api/v1/events/earnings-dates/stop-discovery", route => route.fulfill({ json: {
    batch_id: "stop-discovery", status: state, events: [{ ...base, accession: "manual-conflict", date_source: "sec",
      fiscal_year: null, fiscal_quarter: null, timing_pending: !resumed, session: resumed ? "before_open" : "unknown",
      announced_at: resumed ? `${base.date}T09:04:00-04:00` : null,
      header_status: resumed ? "verified" : state === "CANCELLED" ? "unchecked" : "pending" }],
    progress: { checked: resumed ? 1 : 0, total: 1, failed: 0, discovering: state === "RUNNING" && !resumed,
      discovery_incomplete: state === "CANCELLED", remaining_seconds: null, pending_remaining_seconds: null }, errors: [], fetched_at: sample.clock,
  } }));
  await page.route("**/api/v1/batches/stop-discovery/actions", route => {
    const cancel = route.request().postDataJSON().action === "cancel";
    state = cancel ? "CANCELLED" : "SUCCEEDED";
    resumed = !cancel;
    return route.fulfill({ json: { batch_id: "stop-discovery", reused: false, batch: {} } });
  });
  await page.goto("/analysis/earnings");
  await page.getByRole("button", { name: text("ui.events.dates.fetch"), exact: true }).click();
  const dialog = page.getByRole("dialog");
  const run = dialog.getByRole("button", { name: text("ui.analysis.form.run"), exact: true });
  await expect(dialog.locator('[role="status"]').filter({ hasText: /fiscal|财季/ })).toHaveCount(0);
  await expect(run).toBeDisabled();
  await dialog.getByRole("button", { name: text("ui.events.dates.stop"), exact: true }).click();
  await expect(dialog).toContainText(text("ui.events.dates.discovery_stopped"));
  await expect(dialog).toContainText(text("ui.events.dates.header.unchecked"));
  await expect(dialog).not.toContainText(text("ui.events.dates.header.pending"));
  const session = dialog.getByLabel(text("ui.events.col.session"), { exact: true });
  await session.selectOption("after_close");
  await expect(run).toBeEnabled();
  await dialog.getByRole("button", { name: text("ui.events.dates.retry_fetch"), exact: true }).click();
  await expect(session).toHaveValue("after_close");
  await expect(dialog).toContainText(text("ui.events.dates.header.review"));
  await expect(dialog).toContainText("09:04");
  await expect(dialog).toContainText(text("ui.events.dates.manual_conflict").replace("{{session}}", text("ui.events.session.before_open")).replace("{{time}}", "09:04"));
  await expect(run).toBeEnabled();
});

for (const remove of [false, true]) {
  test(`Yahoo to SEC merge preserves ${remove ? "stopped removal" : "date EPS fiscal and session edits"}`, async ({ page, text }, info) => {
    const result = await (await page.request.get(`/api/v1/events/analyses/${sample.earnings}`)).json();
    const base = result.tickers[0].result.rows[0];
    const yahooKey = `${base.ticker}:yahoo:${base.date}`;
    let merged = false;
    let state = "RUNNING";
    let polls = 0;
    const respond = (route: any) => {
      polls++;
      return route.fulfill({ json: { batch_id: merged ? "provider-child" : "provider", status: state,
        events: [{ ...base, accession: merged ? "provider-sec" : null, source_keys: merged ? ["provider-sec", yahooKey] : [yahooKey],
          date_source: merged ? "sec_yahoo" : "yahoo", timing_pending: !merged, announced_at: merged ? `${base.date}T16:41:00-04:00` : null,
          header_status: merged ? "verified" : null, session: merged ? "after_close" : "unknown" }],
        progress: { checked: merged ? 1 : 0, total: merged ? 1 : 0, failed: 0, discovering: !merged && state === "RUNNING",
          discovery_incomplete: state === "CANCELLED", remaining_seconds: null }, errors: [], fetched_at: sample.clock } });
    };
    await page.route("**/api/v1/events/earnings-dates", route => route.fulfill({ status: 202, json: { batch_id: "provider" } }));
    await page.route("**/api/v1/events/earnings-dates/provider", respond);
    await page.route("**/api/v1/events/earnings-dates/provider-child", respond);
    await page.route("**/api/v1/batches/provider/actions", route => {
      const cancel = route.request().postDataJSON().action === "cancel";
      state = cancel ? "CANCELLED" : "RUNNING";
      merged = !cancel;
      return route.fulfill({ json: { batch_id: cancel ? "provider" : "provider-child", reused: false, batch: {} } });
    });
    await page.goto("/analysis/earnings");
    await page.getByRole("button", { name: text("ui.events.dates.fetch"), exact: true }).click();
    const dialog = page.getByRole("dialog");
    const date = dialog.getByLabel(text("ui.events.col.date"), { exact: true });
    const changed = base.date === "2024-01-02" ? "2024-01-03" : "2024-01-02";
    if (remove) {
      await dialog.getByRole("button", { name: text("ui.events.dates.stop"), exact: true }).click();
      await expect(dialog).toContainText(text("ui.events.dates.discovery_stopped"));
      await dialog.getByRole("button", { name: text("ui.events.dates.remove"), exact: true }).click();
      await expect(dialog.locator("[data-row-id]")).toHaveCount(0);
      await dialog.getByRole("button", { name: text("ui.events.dates.retry_fetch"), exact: true }).click();
    } else {
      await date.fill(changed);
      await dialog.getByLabel(text("ui.events.dates.eps_actual"), { exact: true }).fill("123.45");
      await dialog.getByLabel(text("ui.events.dates.fiscal_year"), { exact: true }).fill("2023");
      await dialog.getByLabel(text("ui.events.dates.quarter"), { exact: true }).selectOption("4");
      await dialog.getByRole("button", { name: text("ui.events.dates.stop"), exact: true }).click();
      await expect(dialog).toContainText(text("ui.events.dates.discovery_stopped"));
      await dialog.getByLabel(text("ui.events.col.session"), { exact: true }).selectOption("before_open");
      await dialog.getByRole("button", { name: text("ui.events.dates.retry_fetch"), exact: true }).click();
    }
    await expect.poll(() => merged).toBe(true);
    const firstPoll = polls;
    await expect.poll(() => polls).toBeGreaterThan(firstPoll);
    const assertDraft = async () => {
      if (remove) await expect(dialog.locator("[data-row-id]")).toHaveCount(0);
      else {
        await expect(date).toHaveValue(changed);
        await expect(dialog.getByLabel(text("ui.events.dates.eps_actual"), { exact: true })).toHaveValue("123.45");
        await expect(dialog.getByLabel(text("ui.events.dates.fiscal_year"), { exact: true })).toHaveValue("2023");
        await expect(dialog.getByLabel(text("ui.events.dates.quarter"), { exact: true })).toHaveValue("4");
        await expect(dialog.getByLabel(text("ui.events.col.session"), { exact: true })).toHaveValue("before_open");
        await expect(dialog).toContainText("16:41");
      }
    };
    await assertDraft();
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: new RegExp(text("ui.events.dates.review").split("{{")[0]) }).click();
    await assertDraft();
    await page.screenshot({ path: path.join(output, `provider-${remove ? "removal" : "edits"}-${info.project.name}.png`) });
  });
}

test("manual session conflicts survive repeated clearing, saving and new result display", async ({ page, text }, info) => {
  const result = await (await page.request.get(`/api/v1/events/analyses/${sample.earnings}`)).json();
  const base = result.tickers[0].result.rows[0];
  const original = { ticker: base.ticker, date: base.date, name: base.name, fiscal_year: base.fiscal_year, fiscal_quarter: base.fiscal_quarter, session: "after_close", accession: "conflict-original", date_source: "sec_yahoo", uncertain: false,
    note: null, header_status: "verified", announced_at: `${base.date}T16:41:00-04:00` };
  let saved: any;
  let sent: any;
  await page.route("**/api/v1/events/earnings-dates", route => route.fulfill({ status: 202, json: { batch_id: "persist-conflict" } }));
  await page.route("**/api/v1/events/earnings-dates/persist-conflict", route => route.fulfill({ json: {
    batch_id: "persist-conflict", status: "SUCCEEDED", events: [original], progress: { checked: 1, total: 1, failed: 0, discovering: false }, errors: [], fetched_at: sample.clock,
  } }));
  await page.route("**/api/v1/events/sets", async route => {
    if (route.request().method() !== "POST") return route.continue();
    const body = route.request().postDataJSON();
    sent = JSON.parse(body.text).events[0];
    expect(sent).not.toHaveProperty("source_timing");
    expect(sent.session).toBe("before_open");
    expect(sent.uncertain).toBe(true);
    expect(JSON.parse(sent.note).params.time).toBe("16:41");
    const checked = await (await page.request.post("/api/v1/events/validate", { headers: { "X-IIRP-Client": "web" }, data: { kind: "earnings", text: body.text } })).json();
    expect(checked.valid).toBe(true);
    expect(checked.warnings.some((issue: any) => issue.field === "uncertain")).toBe(true);
    expect(checked.events[0].note).toBe(sent.note);
    // Persist through the real set API. Analysis display uses the existing synthetic price result;
    // the backend integration test exercises actual calculation with the same saved fields.
    const response = await route.fetch({ postData: { ...body, analyze: false, title: `SYNTHETIC conflict ${info.project.name}` } });
    saved = (await response.json()).set;
    await route.fulfill({ status: 201, json: { set: saved, analysis: { analysis_id: sample.earnings, batch_id: result.batch_id, reused: true } } });
  });
  // Keep the synthetic price result's identity for contributions reading its frozen data.
  await page.route("**/api/v1/events/analyses/*", route => route.fulfill({ json: { ...result, event_set_id: saved?.id,
    tickers: result.tickers.map((ticker: any) => ({ ...ticker, result: { ...ticker.result,
      rows: ticker.result.rows.map((row: any, i: number) => i === 0 && saved ? { ...row, ...saved.events[0], context: saved.events[0].context ?? row.context } : row) } })) } }));
  // A re-analysis keeps this synthetic result's identity, so its new id never loads here and
  // the conditions open only for a loaded result: return to the synthetic result first, then
  // pick the saved set in the drawer when that result has not selected it.
  const savedEvents = async () => {
    if (new URL(page.url()).searchParams.get("a") !== sample.earnings)
      await page.goto(`/analysis/earnings?a=${sample.earnings}`);
    const drawer = await editConditions(page);
    const item = drawer.locator("[data-event-set]").filter({ hasText: saved.title }).getByRole("button").first();
    if (await item.getAttribute("aria-expanded") !== "true") await item.click();
    await page.getByRole("button", { name: text("ui.events.saved.events"), exact: true }).click();
  };
  await page.goto("/analysis/earnings");
  await page.getByRole("button", { name: text("ui.events.dates.fetch"), exact: true }).click();
  const dialog = modal(page);
  const session = dialog.getByLabel(text("ui.events.col.session"), { exact: true });
  await session.selectOption("before_open");
  await expect(dialog).toContainText("16:41");
  await session.selectOption("after_close");
  await expect(dialog).not.toContainText("16:41");
  await session.selectOption("before_open");
  await dialog.getByRole("button", { name: text("ui.analysis.form.run"), exact: true }).click();
  await expect(dialog).not.toBeVisible();
  const daily = page.getByTestId("earnings-daily-table");
  const conflictInfo = daily.locator("span.text-doubt")
    .filter({ hasText: text("ui.events.preview.uncertain") })
    .getByRole("button", { name: text("ui.view.more_info"), exact: true });
  await expect(daily).toContainText(text("ui.events.preview.uncertain"));
  await expectConflictTooltip(page, conflictInfo);
  await page.screenshot({ path: path.join(output, `persisted-conflict-result-${info.project.name}.png`) });
  const reopened = await (await page.request.get(`/api/v1/events/sets/${saved.id}`)).json();
  expect(reopened.events[0].note).toBe(sent.note);
  await savedEvents();
  await expect(dialog).toContainText("16:41");
  await expect(dialog.getByLabel(text("ui.events.col.session"), { exact: true })).toHaveValue("before_open");
  await page.screenshot({ path: path.join(output, `persisted-conflict-${info.project.name}.png`) });
  await dialog.getByLabel(text("ui.events.col.session"), { exact: true }).selectOption("after_close");
  await expect(dialog).not.toContainText("16:41");
  await dialog.getByRole("button", { name: text("ui.events.preview.save"), exact: true }).click();
  await expect(dialog).not.toBeVisible();
  // Saving re-analyzes the set; opening that analysis closes the drawer.
  await expect(page.locator("[data-conditions-drawer]")).toHaveCount(0);
  const restored = await (await page.request.get(`/api/v1/events/sets/${saved.id}`)).json();
  expect(restored.events[0].session).toBe("after_close");
  expect(restored.events[0].uncertain).not.toBe(true);
  expect(restored.events[0].note).toBeNull();
  expect(restored.events[0].source_timing.session).toBe("after_close");
  // The visible note was removed and saved; the permanent local header is still the basis.
  await savedEvents();
  await dialog.getByLabel(text("ui.events.col.session"), { exact: true }).selectOption("before_open");
  await expect(dialog).toContainText("16:41");
  await expect(dialog).toContainText(text("ui.events.session.after_close"));
  await dialog.getByRole("button", { name: text("ui.events.preview.save"), exact: true }).click();
  await expect(dialog).not.toBeVisible();
  // Saving re-analyzes the set; opening that analysis closes the drawer.
  await expect(page.locator("[data-conditions-drawer]")).toHaveCount(0);
  const reintroduced = await (await page.request.get(`/api/v1/events/sets/${saved.id}`)).json();
  expect(reintroduced.events[0].session).toBe("before_open");
  expect(reintroduced.events[0].uncertain).toBe(true);
  expect(JSON.parse(reintroduced.events[0].note).params.time).toBe("16:41");
  const checkedAgain = await (await page.request.post("/api/v1/events/validate", { headers: { "X-IIRP-Client": "web" }, data: {
    kind: "earnings", text: JSON.stringify({ events: [{ ...sent, note: null, uncertain: false }] }),
  } })).json();
  expect(checkedAgain.warnings.some((issue: any) => issue.field === "uncertain")).toBe(true);
  saved = reintroduced;
  await savedEvents();
  await expect(dialog).toContainText("16:41");
  await page.screenshot({ path: path.join(output, `reintroduced-conflict-${info.project.name}.png`) });
  await page.keyboard.press("Escape");
  // Create a real analysis request. With no worker in this offline stack, render
  // the saved fields on the existing synthetic price result; integration tests
  // cover the new calculation and preservation of the older frozen result.
  const newAnalysis = await (await page.request.post(`/api/v1/events/sets/${saved.id}/analyses`, {
    headers: { "X-IIRP-Client": "web" }, data: { request_id: crypto.randomUUID(), benchmark: null, sector_benchmark: null, n: 3 },
  })).json();
  expect(newAnalysis.analysis_id).toBeTruthy();
  await page.goto(`/analysis/earnings?a=${sample.earnings}`);
  await expect(daily).toContainText(text("ui.events.preview.uncertain"));
  await expectConflictTooltip(page, conflictInfo);
  await savedEvents();
  await dialog.getByLabel(text("ui.events.col.session"), { exact: true }).selectOption("after_close");
  await expect(dialog).not.toContainText("16:41");
  await dialog.getByRole("button", { name: text("ui.events.preview.save"), exact: true }).click();
  await expect(dialog).not.toBeVisible();
  // Saving re-analyzes the set; opening that analysis closes the drawer.
  await expect(page.locator("[data-conditions-drawer]")).toHaveCount(0);
  const clearedAgain = await (await page.request.get(`/api/v1/events/sets/${saved.id}`)).json();
  expect(clearedAgain.events[0].uncertain).not.toBe(true);
  expect(clearedAgain.events[0].note).toBeNull();
});

for (const uncertain of [false, true]) {
  test(`a 1000-character note survives repeated conflicts once (original uncertain ${uncertain})`, async ({ page, text }, info) => {
    const note = ('原文"盘后"核对 \\ quote "x"；'.repeat(50)).slice(0, 999) + "止";
    const result = await (await page.request.get(`/api/v1/events/analyses/${sample.earnings}`)).json();
    const base = result.tickers[0].result.rows[0];
    const original = { ticker: base.ticker, date: base.date, name: base.name, fiscal_year: base.fiscal_year, fiscal_quarter: base.fiscal_quarter,
      session: "after_close", accession: "conflict-original", date_source: "sec_yahoo", uncertain, note };
    const created = await page.request.post("/api/v1/events/sets", { headers: { "X-IIRP-Client": "web" }, data: {
      kind: "earnings", text: JSON.stringify({ events: [original] }), title: `SYNTHETIC long note ${info.project.name} ${uncertain}`, analyze: false } });
    expect(created.status()).toBe(201);
    const id = (await created.json()).set.id;
    const current = async () => (await (await page.request.get(`/api/v1/events/sets/${id}`)).json()).events[0];
    // Display the saved fields on the synthetic price result; no worker runs offline.
    await page.route("**/api/v1/events/analyses/*", async route => {
      const event = await current();
      await route.fulfill({ json: { ...result, event_set_id: id, tickers: result.tickers.map((ticker: any) => ({ ...ticker, result: { ...ticker.result,
        rows: ticker.result.rows.map((row: any, i: number) => i === 0 ? { ...row, ...event, context: row.context } : row) } })) } });
    });
    const dialog = modal(page);
    const choose = async (session: string) => {
      await page.goto(`/analysis/earnings?a=${sample.earnings}`);
      await editConditions(page);
      await page.getByRole("button", { name: text("ui.events.saved.events"), exact: true }).click();
      await dialog.getByLabel(text("ui.events.col.session"), { exact: true }).selectOption(session);
      await dialog.getByRole("button", { name: text("ui.events.preview.save"), exact: true }).click();
      await expect(dialog).not.toBeVisible();
      const event = await current();
      expect(event.session).toBe(session);
      // The returned event, sent back as the page sends events, validates: only the user's own
      // note counts toward the limit.
      const returned = Object.fromEntries(Object.entries(event).filter(([key, value]) =>
        !["source_timing", "source_keys", "reaction_date", "date_check", "header_status", "timing_pending", "date_pending"].includes(key)
        && value != null && value !== ""));
      const checked = await (await page.request.post("/api/v1/events/validate", { headers: { "X-IIRP-Client": "web" },
        data: { kind: "earnings", text: JSON.stringify({ events: [returned] }) } })).json();
      expect(checked.valid).toBe(true);
      expect(checked.events[0].note).toBe(event.note);
      if (session === "after_close") {
        expect(event.note).toBe(note);
        expect(event.uncertain ?? false).toBe(uncertain);
      } else {
        const { params } = JSON.parse(event.note);
        expect(event.uncertain).toBe(true);
        expect(params).not.toHaveProperty("note");
        expect(params.original_note.params.note).toBe(note);
        expect(params.original_uncertain).toBe(uncertain);
        expect(event.note.split("quote").length).toBe(note.split("quote").length);
      }
    };
    await choose("before_open");
    await choose("after_close");
    await choose("before_open");
    // Reopen the set: the notice shows the original time and the full note once.
    await page.goto(`/analysis/earnings?a=${sample.earnings}`);
    await editConditions(page);
    await page.getByRole("button", { name: text("ui.events.saved.events"), exact: true }).click();
    await expect(dialog).toContainText("16:41");
    await expect(dialog).toContainText(` · ${note.slice(0, 40)}`);
    await page.keyboard.press("Escape");
    const analysis = await page.request.post(`/api/v1/events/sets/${id}/analyses`, {
      headers: { "X-IIRP-Client": "web" }, data: { request_id: crypto.randomUUID(), benchmark: null, sector_benchmark: null, n: 3 } });
    expect((await analysis.json()).analysis_id).toBeTruthy();
    await choose("after_close");
  });
}
