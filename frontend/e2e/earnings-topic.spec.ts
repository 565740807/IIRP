import { test, expect } from "./fixtures";
import { problemsByWindow } from "./layout";

const EARNINGS = "/companies/0000000123?tab=earnings";
const PAST = { symbol: "DEMO", typical_move: "0.0412", moves: 4, items: [
  { day: "2026-08-27", at: "2026-08-27T20:05:00Z", session: "post", reaction_day: "2026-08-28", change: "-0.0412", eps_actual: 1.21, eps_estimate: 1.15, surprise: "beat", source_url: "https://www.sec.gov/Archives/x" },
  { day: "2026-05-28", at: null, session: "pre", reaction_day: "2026-05-28", change: "0.0731", eps_actual: 0.98, eps_estimate: 0.99, surprise: "inline", source_url: null },
  { day: "2026-02-26", at: null, session: null, reaction_day: null, change: null, eps_actual: null, eps_estimate: null, surprise: null, source_url: null }] };

test("the earnings topic: the next release, the past ones with their moves, one chosen reaches the chart", async ({ page, text }) => {
  await page.route("**/api/v1/market/DEMO/past-earnings", (route) => route.fulfill({ json: PAST }));
  await page.goto(EARNINGS);
  const topic = page.locator("[data-topic=earnings]");
  await expect(topic.locator("#earnings-next")).toBeVisible();
  await expect(topic.locator("#earnings-next a")).toHaveAttribute("href", "/analysis/earnings?tickers=DEMO");
  const rows = topic.locator("#earnings-past [data-row-id]");
  await expect(rows).toHaveCount(3);
  await expect(topic.locator("#earnings-past")).toContainText("4.1%");
  await expect(rows.first()).toContainText("4.1%");
  // A release without figures says neither a move nor a result.
  await expect(rows.last()).toContainText("—");
  await expect(rows.last()).not.toContainText(text("ui.entity.earnings.inline"));
  // February is before the six months shown first: the chart widens to it.
  const spans = page.locator("[data-chart-controls]");
  await expect(spans.getByRole("radio", { name: text("ui.entity.overview.span.6m") })).toBeChecked();
  await rows.last().click();
  await expect(spans.getByRole("radio", { name: text("ui.entity.overview.span.1y") })).toBeChecked();
  expect(await problemsByWindow(page, "[data-topic=earnings]")).toEqual({});
});

test("the earnings topic says when no past release is saved", async ({ page, text }) => {
  await page.route("**/api/v1/market/DEMO/past-earnings", (route) => route.fulfill({ json: { symbol: "DEMO", items: [], typical_move: null, moves: 0 } }));
  await page.goto(EARNINGS);
  await expect(page.locator("#earnings-past")).toContainText(text("ui.entity.earnings.none"));
});
