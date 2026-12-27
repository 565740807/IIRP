import path from "node:path";
import { test, expect, sample, output } from "./fixtures";
import type { Page } from "@playwright/test";

async function syntheticPaths(page: Page, count = 9, benchmark: string | null = null) {
  // Synthetic observations, evenly spread around zero and a month apart, exercise the display
  // limit without changing shared server fixtures.
  await page.route(`**/api/v1/events/analyses/${sample.event_dates}*`, async route => {
    const response = await route.fetch();
    const data = await response.json();
    const result = data.tickers[0].result;
    const base = result.rows[0];
    result.rows = Array.from({ length: count }, (_, i) => ({
      ...base, id: `pointer-${i}`, name: `Synthetic event ${i + 1}`,
      date: new Date(Date.UTC(2025, i, 1)).toISOString().slice(0, 10),
      path: base.path.map((p: any) => ({ ...p, value: ((i - (count - 1) / 2) * .03).toFixed(2) })),
    }));
    result.event_count = count;
    if (benchmark) data.benchmark = benchmark;
    await route.fulfill({ response, json: data });
  });
}

/** How many of the paths to draw, by the keyboard: a pointer stays where it is. */
const draw = (page: Page, count: string) =>
  page.getByTestId("event-path-controls").locator(`[data-value="${count}"]`).press("Enter");

/** The paths the address holds: it follows the chart by a moment, so ask with ``expect.poll``. */
const chosen = (page: Page) => new URL(page.url()).searchParams.getAll("path_id");

/** The height in the chart where ``press`` pins a path: the flat paths are spread over it. */
async function pinHeight(page: Page, press: (x: number, y: number) => Promise<void>) {
  const chart = page.getByTestId("event-path-chart");
  const box = (await chart.boundingBox())!;
  // The highest line may run along the top of the plot.
  for (let y = 8; y < box.height - 24; y += 8) {
    await press(box.x + box.width * .7, box.y + y);
    try {
      // Long enough for a slow answer: the next press, a few pixels on, would take the pin back.
      await expect(chart).toHaveAttribute("data-pinned-path", /^pointer-/, { timeout: 1000 });
      return y;
    } catch { /* Through blank space until a path is within tap distance. */ }
  }
  throw new Error("no path was pinned");
}

test("event paths identify the pointer, pin and filter the URL-backed table selection", async ({ page, text }) => {
  await syntheticPaths(page);
  await page.goto(`/analysis/events?a=${sample.event_dates}`);
  const chart = page.getByTestId("event-path-chart");
  const controls = page.getByTestId("event-path-controls");
  await expect(chart).toHaveAttribute("data-path-count", "4");
  // Each legend item names one line; hovering it highlights that path, and references can be hidden.
  const legend = page.locator("#e-path [data-chart-legend]");
  // A block that comes later moves the chart from under the pointer, which is then no longer over the line.
  await page.waitForLoadState("networkidle");
  await expect(async () => {
    await legend.getByRole("button", { name: /Synthetic event 9\b/ }).hover();
    await expect(chart).toHaveAttribute("data-active-path", "pointer-8", { timeout: 1_000 });
  }).toPass({ timeout: 20_000 });
  const band = legend.getByRole("button", { name: text("ui.chart.middle_half") });
  await band.click();
  await expect(band).toHaveAttribute("aria-pressed", "false");
  await band.click();
  await chart.scrollIntoViewIfNeeded();
  const box = (await chart.boundingBox())!;
  await page.mouse.move(box.x + box.width * .7, box.y + 45);
  await expect(chart).toContainText(/Synthetic event/);
  await expect(chart).toHaveAttribute("data-active-path", /^pointer-/);
  const hitY = await pinHeight(page, (x, y) => page.mouse.click(x, y));
  const pinned = await chart.getAttribute("data-pinned-path");
  await page.mouse.click(box.x + box.width * .7, box.y + hitY);
  await expect(chart).toHaveAttribute("data-pinned-path", "");
  await expect.poll(() => chosen(page)).not.toContain(pinned);
  await expect(legend.getByRole("button", { name: /Synthetic event/, pressed: true }))
    .toHaveCount(0);
  await page.mouse.click(box.x + box.width * .7, box.y + hitY);
  await expect(chart).toHaveAttribute("data-pinned-path", pinned!);
  await page.mouse.move(box.x + 5, box.y + 5);
  await expect(chart).toHaveAttribute("data-active-path", await chart.getAttribute("data-pinned-path") ?? "");
  await page.mouse.click(box.x + 3, box.y + 5);
  await expect(chart).toHaveAttribute("data-pinned-path", "");
  await draw(page, "all");
  await expect(chart).toHaveAttribute("data-path-count", "9");
  const details = page.locator("#e-events");
  // The second line: the path pinned above, the first one's, is still chosen.
  const row = details.locator("[data-row-id]").nth(1);
  const checkbox = row.getByRole("checkbox");
  await expect(checkbox).not.toBeChecked();
  await checkbox.click();
  await expect(checkbox).toBeChecked();
  await expect(row).toHaveAttribute("aria-selected", "true");
  await expect(chart).toHaveAttribute("data-pinned-path", /^pointer-/);
  const selectedCount = new URL(page.url()).searchParams.getAll("path_id").length;
  await controls.locator('input[type="checkbox"]').click();
  await expect(controls.locator('input[type="checkbox"]')).toBeChecked();
  await expect(chart).toHaveAttribute("data-path-count", String(selectedCount));
  await checkbox.click();
  await expect(checkbox).not.toBeChecked();
  await expect(chart).toHaveAttribute("data-path-count", String(selectedCount - 1));
  await checkbox.click();
  await expect(checkbox).toBeChecked();
  await expect(chart).toHaveAttribute("data-path-count", String(selectedCount));
  await page.reload();
  await expect(chart).toHaveAttribute("data-path-count", String(selectedCount));
  await controls.getByRole("button", { name: text("ui.events.paths.clear") }).click();
  await expect(chart).toHaveAttribute("data-path-count", "9");
  for (const width of [1366, 1440, 1920]) {
    await page.setViewportSize({ width, height: 1000 });
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
  await page.setViewportSize({ width: 800, height: 1000 });
  const controlsBox = (await controls.boundingBox())!;
  expect(controlsBox.x).toBeGreaterThanOrEqual(0);
  expect(controlsBox.x + controlsBox.width).toBeLessThanOrEqual(800);
});

test("a redraw keeps the line under a resting pointer highlighted", async ({ page, text }) => {
  await syntheticPaths(page);
  await page.goto(`/analysis/events?a=${sample.event_dates}`);
  const chart = page.getByTestId("event-path-chart");
  await expect(chart).toHaveAttribute("data-path-count", "4");
  await chart.scrollIntoViewIfNeeded();
  const box = (await chart.boundingBox())!;
  await page.mouse.move(box.x + box.width * .7, box.y + 45);
  await expect(chart).toHaveAttribute("data-active-path", /^pointer-/);
  const active = (await chart.getAttribute("data-active-path"))!;
  const dimmed = await chart.getAttribute("data-dimmed-paths");
  // The keyboard redraws the chart while the pointer stays where it is.
  const band = page.locator("#e-path [data-chart-legend]")
    .getByRole("button", { name: text("ui.chart.middle_half") });
  for (const pressed of ["false", "true"]) {
    await band.press("Space");
    await expect(band).toHaveAttribute("aria-pressed", pressed);
    await expect(chart).toContainText(`Synthetic event ${Number(active.slice(8)) + 1}`);
    await expect(chart).toHaveAttribute("data-active-path", active);
    await expect(chart).toHaveAttribute("data-dimmed-paths", dimmed!);
  }
});

test("the figures beside the answer stay on one row with whole labels", async ({ page }, info) => {
  // The longer benchmark name and a four-letter sector give the widest set of figures.
  await page.route(`**/api/v1/events/analyses/${sample.event_dates}*`, async route => {
    const response = await route.fetch();
    const data = await response.json();
    const result = data.tickers[0].result;
    data.benchmark = "^NDX";
    result.sector = { ...result.sector, symbol: "SOXX", source: "custom", fallback: false };
    result.sector_comparison_included = true;
    Object.assign(result.summary.reaction, {
      beat: 2, paired_n: 3, median_excess: "0.0123",
      sector_beat: 1, sector_paired_n: 3, sector_median_excess: "-0.0045",
    });
    await route.fulfill({ response, json: data });
  });
  await page.goto(`/analysis/events?a=${sample.event_dates}`);
  // Figures that result extensions add wrap as a group of their own and are not counted here.
  const tiles = page.locator("[data-stat-tiles] > [data-stat-tile]");
  await expect(tiles).toHaveCount(4);
  for (const width of [1366, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await expect.poll(() => tiles.evaluateAll(nodes => {
      const tops = new Set(nodes.map(node => Math.round(node.getBoundingClientRect().top)));
      const whole = (node: Element) => node.scrollWidth <= node.clientWidth;
      return tops.size === 1 && nodes.every(node => whole(node) && whole(node.firstElementChild!));
    })).toBe(true);
    await page.screenshot({
      path: path.join(output, `event-tiles-${info.project.name}-${width}.png`),
    });
  }
});

test("the legend lists every path and a second click takes a path out of the selection",
  async ({ page, text }) => {
    await syntheticPaths(page, 14, "^GSPC");
    await page.goto(`/analysis/events?a=${sample.event_dates}`);
    const chart = page.getByTestId("event-path-chart");
    const controls = page.getByTestId("event-path-controls");
    await draw(page, "all");
    await expect(chart).toHaveAttribute("data-path-count", "14");
    // The newest twelve are named first; one item lists the two earlier paths.
    const legend = page.locator("#e-path [data-chart-legend]");
    const paths = legend.getByRole("button", { name: /Synthetic event/ });
    await expect(paths).toHaveCount(12);
    await expect(paths.first()).toContainText("Synthetic event 14");
    const more = legend.getByRole("button",
      { name: text("ui.chart.more_paths").replace("{{count}}", "2") });
    await expect(more).toHaveAttribute("aria-expanded", "false");
    await more.click();
    await expect(paths).toHaveCount(14);
    const fewer = legend.getByRole("button", { name: text("ui.chart.fewer_paths") });
    await expect(fewer).toHaveAttribute("aria-expanded", "true");
    // The pressed item, the pinned line, the URL and the "selected only" count agree.
    const only = controls.locator("label");
    const item = legend.getByRole("button", { name: /Synthetic event 14\b/ });
    await item.click();
    await expect(item).toHaveAttribute("aria-pressed", "true");
    await expect(chart).toHaveAttribute("data-pinned-path", "pointer-13");
    await expect(only).toContainText(text("ui.events.paths.only").replace("{{count}}", "1"));
    await expect.poll(() => chosen(page)).toEqual(["pointer-13"]);
    await item.click();
    await expect(item).toHaveAttribute("aria-pressed", "false");
    await expect(chart).toHaveAttribute("data-pinned-path", "");
    await expect(only).toContainText(text("ui.events.paths.only").replace("{{count}}", "0"));
    await expect.poll(() => chosen(page)).toEqual([]);
    expect(new URL(page.url()).searchParams.getAll("path_hide")).toEqual([]);
    await expect(chart).toHaveAttribute("data-path-count", "14");
    // Each chart's benchmark switch belongs to that chart only.
    const name = text("ui.analysis.benchmark.GSPC");
    const pathBenchmark = legend.getByRole("button", { name });
    const candleBenchmark = page.locator("#e-candles [data-chart-legend]")
      .getByRole("button", { name });
    await pathBenchmark.click();
    await expect(pathBenchmark).toHaveAttribute("aria-pressed", "false");
    await expect(candleBenchmark).toHaveAttribute("aria-pressed", "true");
  });

test("several chosen paths stay readable and disappearing legend entries release their hover",
  async ({ page, text }, testInfo) => {
    await syntheticPaths(page, 14);
    await page.goto(`/analysis/events?a=${sample.event_dates}`);
    const chart = page.getByTestId("event-path-chart");
    const controls = page.getByTestId("event-path-controls");
    const legend = page.locator("#e-path [data-chart-legend]");
    const paths = legend.getByRole("button", { name: /Synthetic event/ });
    const dimmed = async () => JSON.parse(await chart.getAttribute("data-dimmed-paths") ?? "[]");
    await draw(page, "all");
    for (const number of [14, 13, 12]) {
      await legend.getByRole("button", { name: new RegExp(`Synthetic event ${number}\\b`) })
        .click();
    }
    await expect(legend.getByRole("button", { name: /Synthetic event/, pressed: true }))
      .toHaveCount(3);
    // Readability follows the same styles applied to the canvas, including pointer updates.
    await expect.poll(dimmed).toHaveLength(11);
    for (const id of ["pointer-13", "pointer-12", "pointer-11"])
      expect(await dimmed()).not.toContain(id);
    await legend.getByRole("button", { name: /Synthetic event 11\b/ }).hover();
    await expect(chart).toHaveAttribute("data-active-path", "pointer-10");
    for (const id of ["pointer-13", "pointer-12", "pointer-11"])
      expect(await dimmed()).not.toContain(id);
    await controls.locator('input[type="checkbox"]').click();
    await expect(controls.locator('input[type="checkbox"]')).toBeChecked();
    await expect(chart).toHaveAttribute("data-path-count", "3");
    await expect.poll(dimmed).toEqual([]);
    await chart.screenshot({ path: testInfo.outputPath("selected-paths.png") });
    // The hovered button disappears on removal without requiring a mousemove.
    const last = legend.getByRole("button", { name: /Synthetic event 12\b/ });
    await last.hover();
    await last.press("Space");
    await expect(last).toHaveCount(0);
    await expect(chart).toHaveAttribute("data-active-path", "");
    await expect(chart).toHaveAttribute("data-path-count", "2");
    await expect.poll(dimmed).toEqual([]);
    await controls.getByRole("button", { name: text("ui.events.paths.clear") }).click();
    const more = legend.getByRole("button",
      { name: text("ui.chart.more_paths").replace("{{count}}", "2") });
    await more.click();
    await expect(paths).toHaveCount(14);
    await legend.getByRole("button", { name: /Synthetic event 1\b/ }).hover();
    await expect(chart).toHaveAttribute("data-active-path", "pointer-0");
    // Choosing the count by the keyboard leaves the pointer over the disappearing item.
    await draw(page, "4");
    await expect(paths).toHaveCount(4);
    await expect(legend.getByRole("button", { name: text("ui.chart.fewer_paths") }))
      .toHaveCount(0);
    await expect(chart).toHaveAttribute("data-active-path", "");
    await expect.poll(dimmed).toEqual([]);
    await draw(page, "all");
    await legend.getByRole("button", { name: /Synthetic event 1\b/ }).hover();
    await legend.getByRole("button", { name: text("ui.chart.fewer_paths") }).press("Space");
    await expect(paths).toHaveCount(12);
    await expect(chart).toHaveAttribute("data-active-path", "");
    await expect.poll(dimmed).toEqual([]);
  });

test("legend clicks that arrive before the page updates keep every choice", async ({ page }) => {
  await syntheticPaths(page, 14);
  await page.goto(`/analysis/events?a=${sample.event_dates}`);
  const chart = page.getByTestId("event-path-chart");
  const legend = page.locator("#e-path [data-chart-legend]");
  const pressed = legend.getByRole("button", { name: /Synthetic event/, pressed: true });
  await expect(legend.getByRole("button", { name: /Synthetic event 11\b/ })).toBeVisible();
  // Clicks dispatched in one task all land before React renders the first one.
  const clickAll = (numbers: number[]) => legend.evaluate((node, numbers) => {
    const buttons = [...node.querySelectorAll("button")];
    for (const number of numbers)
      buttons.find(button => new RegExp(`Synthetic event ${number}\\b`)
        .test(button.textContent ?? ""))!.click();
  }, numbers);
  await clickAll([14, 13, 12]);
  await expect(pressed).toHaveCount(3);
  await expect.poll(() => chosen(page))
    .toEqual(["pointer-13", "pointer-12", "pointer-11"]);
  await expect(chart).toHaveAttribute("data-pinned-path", "pointer-11");
  // A removal followed at once by an addition keeps both changes.
  await clickAll([13, 11]);
  await expect(pressed).toHaveCount(3);
  await expect.poll(() => chosen(page))
    .toEqual(["pointer-13", "pointer-11", "pointer-10"]);
  await expect(chart).toHaveAttribute("data-pinned-path", "pointer-10");
});

for (const onlySelected of [false, true]) {
  test(`a selected line is pinned before removal (selected only: ${onlySelected})`,
    async ({ page, text }, testInfo) => {
      await syntheticPaths(page);
      await page.goto(`/analysis/events?a=${sample.event_dates}`);
      const chart = page.getByTestId("event-path-chart");
      const controls = page.getByTestId("event-path-controls");
      const legend = page.locator("#e-path [data-chart-legend]");
      const item = legend.getByRole("button", { name: /Synthetic event 9\b/ });
      await item.click();
      await legend.getByRole("button", { name: /Synthetic event 8\b/ }).click();
      await expect(chart).toHaveAttribute("data-pinned-path", "pointer-7");
      if (onlySelected) await controls.locator('input[type="checkbox"]').click();
      await expect(chart).toHaveAttribute("data-path-count", onlySelected ? "2" : "4");
      await chart.scrollIntoViewIfNeeded();
      const box = (await chart.boundingBox())!;
      await page.mouse.click(box.x + 3, box.y + 5);
      await expect(chart).toHaveAttribute("data-pinned-path", "");
      await expect.poll(() => chosen(page))
        .toEqual(["pointer-8", "pointer-7"]);
      // Find the first selected line on the real canvas after clearing the pin.
      let hitY = 0;
      for (let y = 8; y < box.height - 24; y += 8) {
        await page.mouse.move(box.x + box.width * .7, box.y + y);
        if (await chart.getAttribute("data-active-path") !== "pointer-8") continue;
        await page.mouse.click(box.x + box.width * .7, box.y + y);
        try {
          await expect(chart).toHaveAttribute("data-pinned-path", "pointer-8", { timeout: 250 });
          hitY = y;
          break;
        } catch { /* Continue until this line is within click distance. */ }
      }
      await expect(chart).toHaveAttribute("data-pinned-path", "pointer-8");
      await expect.poll(() => chosen(page))
        .toEqual(["pointer-8", "pointer-7"]);
      await expect(item).toHaveAttribute("aria-pressed", "true");
      await expect(chart).toHaveAttribute("data-path-count", onlySelected ? "2" : "4");
      await page.locator("#e-path").screenshot({
        path: testInfo.outputPath("pinned-selected-path.png"),
      });
      const pinnedBox = (await chart.boundingBox())!;
      await page.mouse.click(pinnedBox.x + pinnedBox.width * .7, pinnedBox.y + hitY);
      await expect(chart).toHaveAttribute("data-pinned-path", "");
      await expect.poll(() => chosen(page)).toEqual(["pointer-7"]);
      if (onlySelected) await expect(item).toHaveCount(0);
      else await expect(item).toHaveAttribute("aria-pressed", "false");
      await expect(chart).toHaveAttribute("data-path-count", onlySelected ? "1" : "4");
      const hint = page.getByText(text("ui.events.paths.hint"), { exact: true });
      for (const width of [800, 1366, 1440, 1920]) {
        await page.setViewportSize({ width, height: 1000 });
        await expect.poll(() => hint.evaluate(element =>
          element.getBoundingClientRect().height /
            parseFloat(getComputedStyle(element).lineHeight)))
          .toBeLessThanOrEqual(2);
      }
    });
}

test.describe("touch interaction", () => {
  test.use({ hasTouch: true });
  test("a tap identifies and pins a path until a blank tap clears it", async ({ page }) => {
    await syntheticPaths(page);
    await page.goto(`/analysis/events?a=${sample.event_dates}`);
    const chart = page.getByTestId("event-path-chart");
    await expect(chart).toHaveAttribute("data-path-count", "4");
    // What stands above the chart comes with the page's later reads and moves it down: the taps
    // below are at places of the page, so they are measured once it stands.
    await page.waitForLoadState("networkidle");
    await chart.scrollIntoViewIfNeeded();
    const box = (await chart.boundingBox())!;
    const hitY = await pinHeight(page, (x, y) => page.touchscreen.tap(x, y));
    await expect(chart).toContainText(/Synthetic event/);
    const pinned = await chart.getAttribute("data-pinned-path");
    await page.touchscreen.tap(box.x + box.width * .7, box.y + hitY);
    await expect(chart).toHaveAttribute("data-pinned-path", "");
    await expect.poll(() => chosen(page)).not.toContain(pinned);
    await page.touchscreen.tap(box.x + box.width * .7, box.y + hitY);
    await expect(chart).toHaveAttribute("data-pinned-path", pinned!);
    await page.touchscreen.tap(box.x + 3, box.y + 5);
    await expect(chart).toHaveAttribute("data-pinned-path", "");
  });
});
