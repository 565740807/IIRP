import { test, expect, sample } from "./fixtures";
import { layoutProblems } from "./layout";

// The bars of the home page's sector card.
const strip = '[data-sector-index]';

test("sector strip defaults keep existing requests and selection persists across pages", async ({ page, text }) => {
  const requested: string[] = [];
  const quoteBatches: string[][] = [];
  page.on("request", request => {
    requested.push(new URL(request.url()).pathname);
    if (request.method() === "POST" && new URL(request.url()).pathname === "/api/v1/insider/quotes")
      quoteBatches.push(request.postDataJSON().symbols);
  });
  await page.goto("/");
  await expect(page.locator(strip)).toHaveAttribute("data-sector-index", "sp500");
  await expect(page.locator(`${strip} a`)).toHaveCount(11);
  expect(requested).not.toContain("/api/v1/sectors/ndx100");
  await expect.poll(() => quoteBatches.length).toBeGreaterThan(0);
  expect(quoteBatches.flat()).not.toContain("IDXD");
  await page.getByRole("radio", { name: text("ui.overview.index.nasdaq100") }).first().click();
  await expect(page.locator(strip)).toHaveAttribute("data-sector-index", "ndx100");
  await expect(page.locator(`${strip} a`)).toHaveCount(11);
  await expect.poll(() => quoteBatches.flat().includes("IDXD")).toBe(true);
  expect(quoteBatches.every(batch => batch.length <= 200)).toBe(true);
  const response = await (await page.request.get("/api/v1/sectors/ndx100")).json();
  expect(response.items.find((item: any) => item.member_count > 0).today.mode)
    .toBe(sample.clock.includes("T15:") ? "intraday" : "close");
  await page.reload();
  await expect(page.locator(strip)).toHaveAttribute("data-sector-index", "ndx100");
  await page.goto("/sectors");
  await page.goto("/");
  await expect(page.locator(strip)).toHaveAttribute("data-sector-index", "ndx100");
  await page.getByRole("radio", { name: text("ui.overview.index.sp500") }).first().click();
  await expect(page.locator(strip)).toHaveAttribute("data-sector-index", "sp500");
});

test("Nasdaq tooltip reports coverage contributors and update time", async ({ page, text }) => {
  await page.goto("/");
  await page.getByRole("radio", { name: text("ui.overview.index.nasdaq100") }).first().click();
  const row = page.locator(`${strip} [data-bar-row=information_technology]`);
  await expect(row).toContainText("%");
  const tile = row.locator("a");
  await tile.hover();
  const details = page.locator('[role="tooltip"] [data-ndx-details]');
  await expect(details).toContainText(text("ui.sectors.ndx_estimate"));
  await expect(details).toContainText("IDXD");
  await expect(details).toContainText("1 members · 1 with prices");
  await expect(details).toContainText("1 missing share counts · 1 equal-weight fallbacks");
  await expect(details).toContainText(/Updated/);
  await expect(tile).toHaveAttribute("href", "/sectors");
});

for (const width of [1366, 1920]) {
  test(`sector index text and layout at ${width}`, async ({ page, text }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/");
    const toggle = page.getByRole("radio", { name: text("ui.overview.index.nasdaq100") }).first();
    await expect(toggle).toBeVisible();
    await toggle.click();
    await expect(page.locator(`${strip} a`)).toHaveCount(11);
    await expect(page.getByText(text("ui.sectors.ndx_estimate"), { exact: true }).first()).toBeVisible();
    const bounds = await page.locator(strip).boundingBox();
    expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(width);
    expect(bounds!.y + bounds!.height).toBeLessThan(900);
    expect(await layoutProblems(page, "#sectors")).toEqual([]);
    await page.screenshot({ path: info.outputPath(`ndx-${width}.png`) });
    const tile = page.locator(`${strip} a`).filter({ hasText: text("ui.sectors.short.information_technology") });
    await tile.hover();
    await expect(page.locator('[role="tooltip"] [data-ndx-details]')).toContainText(text("ui.sectors.ndx_estimate"));
    const popup = page.locator('[data-slot="tooltip-content"]');
    const popupBox = await popup.boundingBox();
    const detailBox = await popup.locator("[data-ndx-details]").first().boundingBox();
    // The estimate's facts start below the title in the same column, not in a narrow side column.
    expect(detailBox!.x - popupBox!.x).toBeLessThan(24);
    expect(await popup.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true);
    await page.screenshot({ path: info.outputPath(`ndx-tooltip-${width}.png`) });
  });
}
