import path from "node:path";
import type { Locator, Page } from "@playwright/test";
import { test, expect, output } from "./fixtures";

const DEMO = "/companies/0000000123";
// The track under the candles: its height and gap, the plot's side margins (PriceChart).
const TRACK = 30;
const TRACK_GAP = 4;
const GRID_LEFT = 8;
const GRID_RIGHT = 56;
// The rows of the shapes in the track, from its bottom (0) to its top (1).
const ROW = { square: 0.8, diamond: 0.5, dot: 0.2 };
const LONG = "Synthetic headline that runs on well past the width of any hover box on the chart, "
  + "so it has to be cut short with an ellipsis instead of widening the box";

type Point = { date: string; shape: keyof typeof ROW; tone: string; label: string; key: string };

const chartOf = (page: Page) => page.getByTestId("overview-chart").locator("[role=img]");

/** The overview's saved sessions (oldest first), read as the page loads. */
async function sessions(page: Page) {
  const bars = page.waitForResponse(/\/api\/v1\/insider\/bars\?/);
  await page.goto(DEMO);
  const json = await (await bars).json();
  const dates: string[] = (json.data ?? json).bars.map((bar: { date: string }) => bar.date);
  await expect(chartOf(page).locator("canvas").first()).toBeVisible();
  return dates;
}

/** The first session's points, one on the last, and two that are not drawn. */
function pointsOf(dates: string[]): Point[] {
  const [first, last] = [dates[0], dates.at(-1)!];
  let saturday = new Date(`${first}T12:00:00Z`);
  while (saturday.getUTCDay() !== 6) saturday = new Date(saturday.getTime() + 86_400_000);
  return [
    { date: first, shape: "dot", tone: "neutral", label: "Media gamma", key: "c1" },
    { date: first, shape: "square", tone: "ok", label: "Filing alpha", key: "a1" },
    { date: first, shape: "diamond", tone: "warn", label: LONG, key: "b1" },
    { date: first, shape: "dot", tone: "neutral", label: "Media delta", key: "c2" },
    { date: last, shape: "dot", tone: "ok", label: "Late one", key: "d1" },
    // A day off the sessions stays where the feature put it: nowhere on the chart.
    { date: saturday.toISOString().slice(0, 10), shape: "square", tone: "ok", label: "Weekend", key: "w" },
    { date: "2000-01-03", shape: "dot", tone: "neutral", label: "Long before", key: "x" },
  ];
}

async function withPoints(page: Page, points: Point[]) {
  await page.evaluate((value) => sessionStorage.setItem("iirp.e2e.points", JSON.stringify(value)),
    points);
  await page.reload();
  await expect(chartOf(page)).toHaveAttribute("data-points", /\d+/);
  // The overview's other reads land after the chart first draws; one that lands under a hover
  // redraws the chart and the hover is gone. Hover once the page has read everything.
  await page.waitForLoadState("networkidle");
  await expect(page.locator("main [aria-busy=true], main [data-slot=skeleton]")).toHaveCount(0);
}

const plotBottom = async (chart: Locator) => Number(await chart.getAttribute("data-plot-bottom"));

/** The candles' distance from the chart's bottom edge before any track: with the trade band or not. */
async function baseBottom(chart: Locator) {
  const mode = await chart.getAttribute("data-mark-mode");
  return mode && mode !== "trade" ? 24 + 36 : 24;
}

/** Moves over the first session's mark of a shape until the day's hover shows; returns it. */
async function hoverFirst(page: Page, chart: Locator, sessionsShown: number, shape: keyof typeof ROW) {
  const box = (await chart.boundingBox())!;
  const track = (await plotBottom(chart)) - TRACK - TRACK_GAP;
  const y = box.y + box.height - track - ROW[shape] * TRACK;
  const x = box.x + GRID_LEFT + (box.width - GRID_LEFT - GRID_RIGHT) / sessionsShown / 2;
  const tip = chart.locator("> div").filter({ hasText: "Media gamma" });
  for (let dx = -4; dx <= 10; dx += 1) {
    await page.mouse.move(x + dx, y);
    if (await tip.isVisible()) return { tip, at: { x: x + dx, y } };
  }
  throw new Error(`no ${shape} mark under the first session`);
}

test("without points there is no track and the candles keep their room", async ({ page }) => {
  await sessions(page);
  const chart = chartOf(page);
  await expect(chart).toHaveAttribute("data-plot-bottom", /\d+/);
  await expect(chart).not.toHaveAttribute("data-points", /.*/);
  await expect(page.locator("[data-point-list]")).toHaveCount(0);
  expect(await plotBottom(chart)).toBe(await baseBottom(chart));
});

test("points sit in a track under the candles, one mark per day and shape, the day on hover and click",
  async ({ page, text }) => {
    const dates = await sessions(page);
    const chart = chartOf(page);
    // The lines around the chart are in place: a late one takes some of its height.
    await page.waitForLoadState("networkidle");
    const height = (await chart.boundingBox())!.height;
    await withPoints(page, pointsOf(dates));
    // Square, diamond and one dot on the first session, a dot on the last; nothing for the others.
    await expect(chart).toHaveAttribute("data-points", "4");
    await expect(page.locator("[data-point-list] li")).toHaveCount(2);
    await expect(page.getByRole("list", { name: text("ui.chart.points.track") })).toBeAttached();
    // The track takes its room from the candles; the chart keeps its height.
    expect(await plotBottom(chart)).toBe(await baseBottom(chart) + TRACK + TRACK_GAP);
    expect((await chart.boundingBox())!.height).toBe(height);

    const shown = Number(await chart.getAttribute("data-bars")) || dates.length;
    const { tip, at } = await hoverFirst(page, chart, shown, "square");
    const lines = tip.locator("span[style*='display:block']");
    await expect(lines).toHaveCount(4);
    await expect(lines.nth(0)).toHaveText("■ Filing alpha");
    await expect(lines.nth(1)).toContainText("◆ Synthetic headline");
    await expect(lines.nth(2)).toHaveText("● Media gamma");
    await expect(lines.nth(3)).toHaveText("● Media delta");
    await expect(tip).not.toContainText("Weekend");
    await page.mouse.click(at.x, at.y);
    await expect.poll(() => page.locator("body").getAttribute("data-e2e-point"))
      .toBe(JSON.stringify({ date: dates[0], keys: ["a1", "b1", "c1", "c2"] }));
  });

for (const [width, height] of [[1440, 900], [1366, 768]]) {
  test(`the track and its hover fit the chart at ${width}`, async ({ page, text }, info) => {
    await page.setViewportSize({ width, height });
    const dates = await sessions(page);
    await withPoints(page, pointsOf(dates));
    const chart = chartOf(page);
    expect(await plotBottom(chart)).toBe(await baseBottom(chart) + TRACK + TRACK_GAP);
    const shown = Number(await chart.getAttribute("data-bars")) || dates.length;
    // The text can be between two places as it is measured: point at the mark again then.
    await expect(async () => {
      await page.mouse.move(0, 0);
      const { tip } = await hoverFirst(page, chart, shown, "diamond");
      await expect(tip).toContainText(text("ui.chart.points.heading").replace("{{day}}", "").trim(), { timeout: 1_000 });
      const fits = await tip.evaluate(async (node) => {
        const frame = () => new Promise<DOMRect>(resolve =>
          requestAnimationFrame(() => resolve(node.getBoundingClientRect())));
        let previous = await frame();
        let box = await frame();
        while (node.isConnected && (box.x !== previous.x || box.y !== previous.y
          || box.width !== previous.width || box.height !== previous.height)) {
          previous = box;
          box = await frame();
        }
        if (!node.isConnected) return null;
        const outer = document.querySelector("#chart")!.getBoundingClientRect();
        const lines = [...node.querySelectorAll<HTMLElement>("span[style*='display:block']")];
        return { outer: outer.toJSON(), box: [box.left, box.top, box.right, box.bottom],
          clipped: lines.some((line) => line.getBoundingClientRect().right > box.right + 1) };
      });
      if (!fits) throw new Error("Tooltip detached");
      const { outer } = fits;
      expect(fits.clipped).toBe(false);
      expect(fits.box[0]).toBeGreaterThanOrEqual(outer.x - 1);
      expect(fits.box[2]).toBeLessThanOrEqual(outer.x + outer.width + 1);
      expect(fits.box[3]).toBeLessThanOrEqual(outer.y + outer.height + 1);
    }).toPass({ timeout: 15_000 });
    await page.screenshot({ path: path.join(output, `chart-points-${info.project.name}-${width}.png`) });
  });
}
