import { test, expect, type Page } from "./fixtures";
import { problemsByWindow } from "./layout";

const rows = (page: Page) => page.locator("main [data-list] [data-row-id]");
const order = (page: Page) => rows(page).evaluateAll((items) => items.map((item) => item.getAttribute("data-row-id")));
const pane = (page: Page) => page.locator("[data-preview-pane]");

test("a sector's row, tile and K-line choose what the preview shows", async ({ page, text }) => {
  const asked: string[] = [];
  page.on("request", (request) => { if (request.method() === "POST") asked.push(`${request.url()} ${request.postData()}`); });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/sectors");
  await expect(rows(page)).toHaveCount(11);
  await page.locator("[data-row-id=energy]").click({ position: { x: 400, y: 10 } });
  await expect(pane(page).locator("[data-sector-preview=XLE]")).toBeVisible();
  await expect(pane(page).getByRole("link", { name: text("ui.sectors.open").replace("{{etf}}", "XLE") }))
    .toHaveAttribute("href", "/market/XLE");
  await expect(pane(page).locator("canvas")).toBeVisible();
  // Its groups are read as saved: only opening their level asks for the group ETFs.
  await expect(pane(page).getByRole("table", { name: text("ui.sectors.column.group") }).locator("tbody tr").first()).toBeVisible();
  expect(asked.filter((request) => /XOP|"level":"group"/.test(request))).toEqual([]);
  await page.locator("[data-row-id=information_technology]").click({ position: { x: 400, y: 10 } });
  await expect(pane(page).locator("[data-sector-preview=XLK]")).toBeVisible();
  // The calendar events wait until they are asked for.
  const events = page.waitForRequest("**/api/v1/sectors/calendar-events");
  await pane(page).locator("[data-sector-events-toggle]").click();
  await events;
  await expect(pane(page).locator('a[href*="/analysis/calendar?tickers=XLK%2CSPY"]').first()).toBeVisible();
  await page.goto("/sectors?view=kline");
  const chart = page.locator("[data-sector-chart=XLV]").getByRole("button");
  await chart.click();
  await expect(chart).toHaveAttribute("aria-pressed", "true");
  await expect(pane(page).locator("[data-sector-preview=XLV]")).toBeVisible();
  await page.goto("/sectors?view=heatmap");
  const map = page.locator("[data-sector-heatmap]");
  await expect(map.locator("canvas")).toBeVisible();
  const box = (await map.boundingBox())!;
  const first = await pane(page).locator("[data-sector-preview]").getAttribute("data-sector-preview");
  await expect(async () => {
    await page.mouse.click(box.x + box.width - 30, box.y + box.height - 30);
    expect(await pane(page).locator("[data-sector-preview]").getAttribute("data-sector-preview", { timeout: 1000 })).not.toBe(first);
  }).toPass();
});

test("the order and the ETFs picked for an analysis live in the address", async ({ page, text }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/sectors");
  await expect(rows(page)).toHaveCount(11);
  await page.getByRole("columnheader", { name: text("ui.sectors.column.name") }).getByRole("button").click();
  await expect(page).toHaveURL(/sort=name\.asc/);
  await expect(rows(page).first()).toHaveAttribute("data-row-id", "communication_services");
  const analyze = page.locator("[data-sector-analyze=monthly]");
  await expect(analyze).toHaveAttribute("href", /XLK.*XLC|XLC.*XLK/);
  await page.locator("[data-row-id=energy] [data-pick]").click();
  await expect(page).toHaveURL(/selected=XLE$|selected=XLE&/);
  await page.locator("[data-row-id=financials] [data-pick]").click();
  await expect(page).toHaveURL(/selected=XLE%2CXLF/);
  await expect(analyze).toHaveAttribute("href", "/analysis/monthly?tickers=XLE%2CXLF");
  // Picking does not choose the row.
  await expect(page.locator("[data-row-id=energy]")).toHaveAttribute("aria-selected", "false");
  await page.getByRole("button", { name: text("ui.sectors.only_selected") }).click();
  await expect(rows(page)).toHaveCount(2);
  // The other level keeps them apart from its own ETFs, and all can be cleared at once.
  await page.goto("/sectors?level=group&selected=XLE,XLF");
  await expect(rows(page).first()).toBeVisible();
  await page.locator("[data-sector-picks]").click();
  await expect(page.getByRole("group", { name: text("ui.sectors.selected_elsewhere") }).locator("[data-pick=XLF]")).toBeChecked();
  await page.getByRole("button", { name: text("ui.sectors.clear"), exact: true }).click();
  await expect(page).not.toHaveURL(/selected=/);
});

test("an industry group unfolds its reference ETFs and Back returns to the sectors", async ({ page, text }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/sectors");
  await page.locator("[data-sector-drill=information_technology]").click();
  await expect(page).toHaveURL(/level=group&sector=information_technology/);
  await expect(rows(page)).toHaveCount(3);
  // A group without an ETF of its own comes last and says that its data is still to come.
  await expect(rows(page).last()).toHaveAttribute("data-row-id", "technology_hardware");
  await expect(rows(page).last()).toContainText(text("ui.sectors.data_pending"));
  await page.locator("[data-group-references=semiconductors]").click();
  await expect(rows(page)).toHaveCount(4);
  const reference = page.locator('[data-row-id="semiconductors:SMH"]');
  await expect(reference).toContainText(text("ui.sectors.reference_row"));
  await reference.click({ position: { x: 400, y: 10 } });
  await expect(pane(page).locator("[data-sector-preview=SOXX]")).toBeVisible();
  await expect(pane(page)).toContainText(text("ui.sectors.coverage_rule.partial"));
  await page.goBack();
  await expect(rows(page)).toHaveCount(11);
});

test("rows slide to their new places unless less motion is asked for", async ({ page, text }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.goto("/sectors?sort=name.asc");
  await expect(rows(page)).toHaveCount(11);
  await page.evaluate(() => {
    const counted = window as unknown as { slides: number };
    counted.slides = 0;
    const animate = Element.prototype.animate;
    Element.prototype.animate = function (...given) { if (this.matches("[data-row-id]")) counted.slides += 1; return animate.apply(this, given); };
  });
  const slides = () => page.evaluate(() => (window as unknown as { slides: number }).slides);
  const name = page.getByRole("columnheader", { name: text("ui.sectors.column.name") }).getByRole("button");
  const before = await order(page);
  await name.click();
  await expect.poll(() => order(page)).toEqual([...before].reverse());
  expect(await slides()).toBeGreaterThan(5);
  await page.emulateMedia({ reducedMotion: "reduce" });
  const moved = await slides();
  await name.click();
  await expect(page).not.toHaveURL(/sort=name/);
  expect(await slides()).toBe(moved);
});

for (const [name, url] of [["table", "/sectors"], ["heatmap", "/sectors?view=heatmap"], ["K-line", "/sectors?view=kline"], ["industry group", "/sectors?level=group"]]) {
  test(`the ${name} view of the sectors holds together in every window`, async ({ page }) => {
    await page.goto(url);
    await expect(page.locator("main [data-list] [data-row-id], main [data-sector-view] canvas").first()).toBeVisible();
    expect(await problemsByWindow(page, "main")).toEqual({});
  });
}

test.describe("under a finger", () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 820, height: 1180 } });
  test("the sectors hold together, and a row opens its preview from the side", async ({ page }) => {
    await page.goto("/sectors");
    await expect(rows(page)).toHaveCount(11);
    expect(await problemsByWindow(page, "main")).toEqual({});
    await page.setViewportSize({ width: 820, height: 1180 });
    await page.locator("[data-row-id=energy]").tap({ position: { x: 300, y: 12 } });
    await expect(page.locator("[data-preview-sheet] [data-sector-preview=XLE]")).toBeVisible();
  });
});
