import type { Page } from "@playwright/test";
import { test, expect, sample } from "./fixtures";

const url = () => `/analysis/earnings?a=${sample.earnings}`;
const note = { date: "2026-01-05", category: "macro", major: true, title: "Synthetic background",
  summary: "Synthetic summary", source: "Example", url: "https://example.com/a" };

/** The same analysis with one report compared with its estimate and one item of background. */
async function withReports(page: Page) {
  await page.route(`**/api/v1/events/analyses/${sample.earnings}*`, async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    const { rows } = data.tickers[0].result;
    rows[0].earnings = { ...rows[0].earnings, eps_actual: 1.25, eps_estimate: 1.2, guidance: "raised" };
    rows[0].expectations = { ...rows[0].expectations, eps_surprise: "0.0417", surprise_group: "beat" };
    rows[0].context = [note];
    await route.fulfill({ response, json: data });
  });
}

test("a line of the list shows its event beside it and its box changes only the paths", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(url());
  const rows = page.locator("#e-events [data-row-id]");
  await expect(rows).toHaveCount(3);
  // The latest event comes first and stands beside the list until another is chosen.
  const pane = page.locator("[data-preview-pane]");
  const first = (await rows.nth(0).getAttribute("data-row-id"))!;
  const second = (await rows.nth(1).getAttribute("data-row-id"))!;
  await expect(pane.locator("[data-event-detail]")).toHaveAttribute("data-event-detail", first);
  await rows.nth(1).locator('[data-column="reaction"]').click();
  await expect(pane.locator("[data-event-detail]")).toHaveAttribute("data-event-detail", second);
  await expect(pane.locator("canvas").first()).toBeVisible();
  const address = () => new URL(page.url()).searchParams;
  expect(address().get("path_active")).toBe(second);
  expect(address().getAll("path_id")).toEqual([]);
  // The box follows the address, so it is not yet checked right after the click.
  await rows.nth(0).getByRole("checkbox").click();
  await expect(rows.nth(0).getByRole("checkbox")).toBeChecked();
  await expect.poll(() => address().getAll("path_id")).toEqual([first]);
  // The arrow keys go on from the line chosen.
  await rows.nth(1).locator('[data-column="reaction"]').click();
  await expect(rows.nth(1)).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("ArrowDown");
  await expect(rows.nth(2)).toHaveAttribute("aria-selected", "true");
});

test("reports against expectations and the timeline are other views of the same list", async ({ page, text }) => {
  await withReports(page);
  await page.goto(url());
  const card = page.locator("#e-events");
  await card.locator('[data-value="expectations"]').click();
  const beat = card.locator("[data-row-id]").filter({ hasText: text("ui.events.group.surprise.beat") });
  await expect(beat).toHaveCount(1);
  await expect(beat).toContainText("1.25");
  await expect(card).toContainText(text("ui.events.ai_unverified"));
  await card.locator('[data-value="timeline"]').click();
  const line = card.locator("[data-event-timeline]");
  await expect(line.locator("> li")).toHaveCount(4);
  await expect(line.getByText(note.title)).toHaveCount(1);
  await expect(line.getByRole("link", { name: note.source })).toHaveAttribute("target", "_blank");
});

test("without room beside the list an event slides out and Escape goes back to its line", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 1100 });
  await page.goto(url());
  const row = page.locator("#e-events [data-row-id]").nth(1);
  await row.locator('[data-column="reaction"]').click();
  const sheet = page.locator("[data-preview-sheet]");
  await expect(sheet.locator("[data-event-detail]")).toHaveAttribute("data-event-detail", (await row.getAttribute("data-row-id"))!);
  await page.keyboard.press("Escape");
  await expect(sheet).toHaveCount(0);
  await expect(page.locator("#e-events [data-list]")).toBeFocused();
  await expect(row).toHaveAttribute("aria-selected", "true");
});
