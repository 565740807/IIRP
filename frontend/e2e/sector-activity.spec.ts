import { test, expect, type Page, sectionTab } from "./fixtures";
import { problemsByWindow } from "./layout";

const ROTATION = "/sectors?tab=rotation&month=3";

async function heat(page: Page) {
  const table = page.locator("#r-heat table");
  await expect(table.locator("tbody tr").first()).toBeVisible();
  return table;
}

test("the monthly table switches to activity and volume and keeps the choice in the link", async ({ page, text }) => {
  await page.goto(ROTATION);
  const table = await heat(page);
  const group = page.getByRole("radiogroup", { name: text("ui.rotation.heat_label") });
  // The ranking's basis is chosen here alone: no second switch above the summary.
  const basis = page.getByRole("radiogroup", { name: text("ui.rotation.rank_label") });
  await expect(basis).toHaveCount(0);
  await group.getByRole("radio", { name: text("ui.rotation.heat.activity") }).click();
  await expect(page).toHaveURL(/heat=activity/);
  await expect(page.locator("#r-heat h2")).toHaveText(text("ui.rotation.heat_title.activity"));
  // Ratios from the server, the table's middle under it, no ranks.
  await expect(table.locator("tbody button").filter({ hasText: /×$/ }).first()).toBeVisible();
  await expect(table.locator("tbody button").filter({ hasText: /^#/ })).toHaveCount(0);
  await expect(page.locator("[data-rotation-center]")).toBeVisible();
  await group.getByRole("radio", { name: text("ui.rotation.heat.volume") }).click();
  await expect(page).toHaveURL(/heat=volume/);
  await expect(page.locator("#r-heat h2")).toHaveText(text("ui.rotation.heat_title.volume"));
  // The excess is a ranked basis: it sets the ranking below and leaves the ratios.
  await group.getByRole("radio", { name: text("ui.rotation.heat.excess") }).click();
  await expect(page).toHaveURL(/rank=relative/);
  await expect(page).not.toHaveURL(/heat=/);
  await expect(page.locator("#r-heat h2")).toHaveText(text("ui.rotation.heat_title.relative"));
  await page.reload();
  await expect(group.getByRole("radio", { name: text("ui.rotation.heat.excess") })).toBeChecked();
  // An interval has no month table: its own switch, on the same basis, under the same tab.
  await page.getByRole("navigation", { name: text("ui.rotation.kind_label") }).getByRole("link", { name: text("ui.rotation.kind.interval") }).click();
  await expect(page).toHaveURL(/tab=interval/);
  await expect(sectionTab(page, "sectors_rotation")).toHaveAttribute("aria-current", "page");
  await expect(basis.getByRole("radio", { name: text("ui.rotation.rank.relative") })).toBeChecked();
});

test("a cell opens that ETF's month year by year and Escape closes it", async ({ page, text }) => {
  await page.goto(`${ROTATION}&heat=activity`);
  const table = await heat(page);
  // April's XLK cell: the month becomes the chosen one and the panel waits for its detail.
  await table.locator("tbody tr").first().locator("td").nth(3).getByRole("button").click();
  await expect(page).toHaveURL(/month=4/);
  const panel = page.getByRole("dialog");
  await expect(panel).toBeVisible();
  await expect(panel.getByRole("heading")).toContainText("XLK");
  await expect(panel.locator("canvas")).toBeVisible();
  const rows = panel.locator("tbody tr");
  await expect(rows.first()).toBeVisible();
  expect(await rows.count()).toBeGreaterThanOrEqual(10);
  // The newest year first, listed but not counted.
  await expect(rows.first()).toContainText(text("ui.rotation.not_counted"));
  await expect(rows.filter({ hasText: "×" }).first()).toBeVisible();
  await expect(panel.getByRole("link")).toHaveAttribute("href", /\/analysis\/monthly\?tickers=XLK.*m=4/);
  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();
  // The column header still only chooses the month.
  await table.locator("thead th").nth(6).getByRole("button").click();
  await expect(page).toHaveURL(/month=6/);
  await expect(panel).toBeHidden();
});

test("a failed read of the cell's month shows in the panel with a retry", async ({ page, text, expectedApiFailures }) => {
  expectedApiFailures.push({ path: "/api/v1/sectors/rotation", status: 500 });
  let failing = true;
  await page.route("**/api/v1/sectors/rotation?**", async (route) => {
    if (failing && new URL(route.request().url()).searchParams.get("month") === "4") {
      await route.fulfill({ status: 500, json: { detail: "failed" } });
    } else await route.continue();
  });
  await page.goto(`${ROTATION}&heat=activity`);
  const table = await heat(page);
  await table.locator("tbody tr").first().locator("td").nth(3).getByRole("button").click();
  const panel = page.getByRole("dialog");
  // The panel says so instead of waiting on its outline.
  await expect(panel.locator("[data-block-error]")).toBeVisible({ timeout: 15_000 });
  await expect(panel).not.toContainText(text("ui.rotation.cell_empty"));
  failing = false;
  await panel.getByRole("button", { name: text("ui.view.retry") }).click();
  await expect(panel.locator("tbody tr").first()).toBeVisible();
  await expect(panel.locator("[data-block-error]")).toHaveCount(0);
});

test("the ranking says how this year's places differ from the usual ones", async ({ page }) => {
  await page.goto("/sectors?tab=rotation");
  const list = page.locator("#r-ranking [data-list]");
  await expect(list.locator("[data-row-id]")).toHaveCount(11);
  const served = await (await page.request.get("/api/v1/sectors/rotation?level=sector&rank_by=absolute&years=10&kind=monthly")).json();
  await page.locator("#r-ranking [data-card-zoom]").click();
  const large = page.getByRole("dialog").locator("[data-list]");
  for (const row of served.detail.rows as { id: string; rank: number | null; years: { current: boolean; rank: number | null }[] }[]) {
    const now = row.years.find((year) => year.current)?.rank ?? null;
    const moved = now == null || row.rank == null ? 0 : row.rank - now;
    const cell = large.locator(`[data-row-id=${row.id}] [data-column=place]`);
    await expect(cell).toHaveText(now == null || row.rank == null ? "—" : `${now}${moved ? `${moved > 0 ? "▲" : "▼"}${Math.abs(moved)}` : ""}`);
  }
  await page.keyboard.press("Escape");
  // A chosen row is marked in both; its analysis opens from the row's end.
  const row = list.locator("[data-row-id=energy]");
  await row.click({ position: { x: 90, y: 10 } });
  await expect(row).toHaveAttribute("aria-selected", "true");
  await expect(row.locator("[data-rotation-open]")).toHaveAttribute("href", /\/analysis\/monthly\?tickers=XLE&years=10&m=\d+/);
});

for (const [name, url] of [["month", `${ROTATION}&heat=activity`], ["interval", "/sectors?tab=interval&start=11-20&end=02-05"], ["industry group", "/sectors?tab=rotation&level=group"]]) {
  test(`the ${name} rotation holds together in every window`, async ({ page }) => {
    await page.goto(url);
    await expect(page.locator("#r-box canvas")).toBeVisible();
    await expect(page.locator("#r-ranking [data-row-id]").first()).toBeVisible();
    expect(await problemsByWindow(page, "main")).toEqual({});
  });
}

test("a cell's years hold together over the page", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto(`${ROTATION}&heat=activity`);
  const table = await heat(page);
  await table.locator("tbody tr").first().locator("td").nth(2).getByRole("button").click();
  await expect(page.getByRole("dialog").locator("tbody tr").first()).toBeVisible();
  expect(await problemsByWindow(page, "[data-large-view]")).toEqual({});
});

test.describe("under a finger", () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 820, height: 1180 } });
  test("the rotation holds together", async ({ page }) => {
    await page.goto(ROTATION);
    await expect(page.locator("#r-box canvas")).toBeVisible();
    expect(await problemsByWindow(page, "main")).toEqual({});
  });
});
