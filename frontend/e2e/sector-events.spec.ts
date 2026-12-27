import { test, expect, sectionTab } from "./fixtures";
import { problemsByWindow } from "./layout";

const TAB = "/sectors?tab=calendar";

test("the calendar events tab shows each event by sector and opens a cell's event", async ({ page, text }) => {
  await page.goto("/sectors");
  await sectionTab(page, "sectors_calendar").click();
  await expect(page).toHaveURL(/tab=calendar/);
  const table = page.locator("#sector-events table");
  await expect(table.locator("tbody tr").first()).toBeVisible();
  // A table per group of events: eleven sector columns after the event column, a row per event.
  await expect(table.first().locator("thead th")).toHaveCount(12);
  const january = table.locator("tbody tr").filter({
    has: page.getByText(text("ui.analysis.calendar.event.january"), { exact: true }),
  });
  await expect(january).toHaveCount(1);
  const link = january.getByRole("link").first();
  await expect(link).toHaveAttribute("href", "/analysis/calendar?tickers=XLK%2CSPY&event=january");
  // The figures and counts are the server's, on the cell's tip.
  await expect(link).toHaveAttribute("title", /SPY/);
  await link.click();
  await expect(page).toHaveURL(/\/analysis\/calendar\?tickers=XLK%2CSPY&event=january/);
});

test("the calendar events tab describes the sectors even from the industry group level", async ({ page, text }) => {
  await page.goto("/sectors?tab=rotation&level=group");
  await expect(page.getByText(text("ui.sectors.group_scope"))).toBeVisible();
  await sectionTab(page, "sectors_calendar").click();
  await expect(page.locator("#sector-events tbody tr").first()).toBeVisible();
  await expect(page.getByText(text("ui.sectors.scope"))).toBeVisible();
  await expect(page.getByText(text("ui.sectors.group_scope"))).toHaveCount(0);
});

test("the calendar events by sector hold together in every window", async ({ page, text }) => {
  await page.goto(TAB);
  await expect(page.locator("#sector-events tbody a").first()).toBeVisible();
  await expect(page.getByText(text("ui.sector_events.not_advice"))).toBeVisible();
  expect(await problemsByWindow(page, "main")).toEqual({});
});
