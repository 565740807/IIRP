import { test, expect, sample, output, translated } from "./fixtures";
import path from "node:path";

// Frozen synthetic analysis supplies prices; paste validation and event-set storage use the API.
test("AI date templates, pasted dates, local review and explicit 8-K check", async ({ page, text }, info) => {
  test.setTimeout(60_000);
  const result = await (await page.request.get(`/api/v1/events/analyses/${sample.earnings}`)).json();
  const events = result.tickers[0].result.rows.map((row: any) => ({
    ticker: row.ticker, date: row.date, session: row.session, name: row.name, announced_at: row.announced_at,
    fiscal_year: row.fiscal_year, fiscal_quarter: row.fiscal_quarter,
  }));
  let fetches = 0;
  // The explicit 8-K check reaches back to the earliest AI date instead of a fixed range.
  const since = events.map((event: any) => event.date).sort()[0];
  await page.route("**/api/v1/events/earnings-dates", async route => {
    fetches++;
    expect(route.request().postDataJSON()).toEqual({ symbol: "DEMO", years: 1, since });
    await route.fulfill({ status: 202, json: { batch_id: "synthetic-ai-check" } });
  });
  await page.route("**/api/v1/events/earnings-dates/synthetic-ai-check", route => route.fulfill({ json: {
    batch_id: "synthetic-ai-check", status: "SUCCEEDED", events: [], errors: [], fetched_at: sample.clock,
  } }));
  await page.route("**/api/v1/events/sets", async route => {
    if (route.request().method() !== "POST") return route.continue();
    const body = route.request().postDataJSON();
    expect(body.analyze).toBe(true);
    expect(JSON.parse(body.text).events).toEqual(events);
    const stored = await route.fetch({ postData: JSON.stringify({ ...body, analyze: false }) });
    const saved = await stored.json();
    expect(saved.set.events.every((event: any) => event.date_source === "ai")).toBe(true);
    await route.fulfill({ response: stored, json: { ...saved, analysis: {
      analysis_id: sample.earnings, batch_id: result.batch_id, reused: true,
    } } });
  });
  await page.goto("/analysis/earnings");
  await expect(page.getByText(text("ui.events.dates.default_method"), { exact: true })).toBeVisible();
  await page.screenshot({ path: path.join(output, `ai-entry-${info.project.name}-1440.png`) });
  await page.getByText(text("ui.events.dates.ai_optional"), { exact: true }).click();
  const mode = page.getByLabel(text("ui.events.dates.prompt_mode"), { exact: true });
  await expect(mode).toHaveValue("earnings");
  await mode.selectOption("earnings_context");
  await expect(page.getByRole("button", { name: text("ui.ai.prompt.copy"), exact: true })).toBeDisabled();
  await mode.selectOption("earnings");
  await page.getByRole("button", { name: text("ui.ai.prompt.view_edit"), exact: true }).click();
  await expect(page.getByRole("dialog").getByLabel(text("ui.ai.prompt.filled"))).toHaveValue(/AAPL/);
  await page.screenshot({ path: path.join(output, `ai-prompt-${info.project.name}-1440.png`) });
  await page.keyboard.press("Escape");
  // Each purpose keeps its own edits, even after changing purposes and returning.
  for (const value of ["earnings", "earnings_context"]) {
    await mode.selectOption(value);
    await page.getByRole("button", { name: text("ui.ai.prompt.view_edit"), exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: text("ui.ai.prompt.edit"), exact: true }).click();
    await page.getByRole("dialog").getByLabel(text("ui.ai.prompt.edit"), { exact: true }).fill(`${value} {{tickers}}`);
    await page.getByRole("dialog").getByRole("button", { name: text("ui.ai.prompt.save"), exact: true }).click();
    await expect(page.getByRole("dialog").getByLabel(text("ui.ai.prompt.filled"))).toHaveValue(`${value} AAPL`);
    await page.keyboard.press("Escape");
  }
  for (const value of ["earnings", "earnings_context"]) {
    await mode.selectOption(value);
    await page.getByRole("button", { name: text("ui.ai.prompt.view_edit"), exact: true }).click();
    await expect(page.getByRole("dialog").getByLabel(text("ui.ai.prompt.filled"))).toHaveValue(`${value} AAPL`);
    await page.getByRole("dialog").getByRole("button", { name: text("ui.ai.prompt.edit"), exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: text("ui.ai.prompt.reset"), exact: true }).click();
    await expect(page.getByRole("dialog").getByLabel(text("ui.ai.prompt.filled"))).not.toHaveValue(`${value} AAPL`);
    await page.keyboard.press("Escape");
  }
  await mode.selectOption("earnings");
  await page.getByText(text("ui.events.step.paste"), { exact: true }).click();
  await page.getByLabel(text("ui.events.paste.label"), { exact: true }).fill(JSON.stringify({ events }));
  await page.getByRole("button", { name: text("ui.events.paste.save_analyze"), exact: true }).click();
  const table = page.getByTestId("earnings-daily-table");
  await expect(table).toBeVisible();
  // The stored 8-K is three sessions before the first AI date, in the same session.
  await expect(table).toContainText(text("ui.events.dates.check.review_date"));
  await expect(table).toContainText(text("ui.events.dates.provider.ai"));
  // The first AI entry provides only a session: no clock may appear in its publication cell.
  await expect(table.locator("tbody tr").first().locator("td").nth(1)).not.toContainText(/\d{2}:\d{2}/);
  expect(fetches).toBe(0);
  await page.getByTestId("earnings-daily").scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(output, `ai-daily-${info.project.name}-1440.png`) });
  await page.getByTestId("earnings-daily").getByRole("button", { name: text("ui.events.dates.verify"), exact: true }).click();
  await expect.poll(() => fetches).toBe(1);
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.getByRole("dialog")).toContainText(text("ui.events.dates.verify_hint"));
  await expect(page.getByRole("dialog")).toContainText(text("ui.events.dates.verify_empty"));
  await expect(page.getByRole("dialog")).not.toContainText(text("ui.events.dates.edit_hint"));
  await page.keyboard.press("Escape");
  expect(fetches).toBe(1);
  await translated(page);
});
