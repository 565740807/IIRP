import type { Page } from "@playwright/test";
import { test, expect } from "./fixtures";

// A kept fund's page. Installed modules may add their own sections to it; the probe module adds
// nothing until a test asks it to, then a note, a layer, a section and a line.
const INSTRUMENT = "/market/QQQ";

const chartOf = (page: Page) => page.locator("#chart [role=img]");
// What stands under the chart: any module's sections, then the heat.
const below = (page: Page) => page.locator("[data-market-below]");

/** Opens the instrument's page and returns its saved sessions, oldest first. */
async function open(page: Page) {
  const read = page.waitForResponse((response) =>
    new URL(response.url()).pathname === "/api/v1/market/QQQ");
  await page.goto(INSTRUMENT);
  const json = await (await read).json();
  await expect(chartOf(page).locator("canvas").first()).toBeVisible();
  return ((json.data ?? json).bars as { date: string }[]).map((bar) => bar.date);
}

test("an instrument page has its own blocks and nothing of the probe until a test asks it", async ({ page }) => {
  await open(page);
  await expect(page.locator("[data-page-back]")).toHaveAttribute("href", "/");
  await expect(page.locator("[data-entity-head] h1")).toBeVisible();
  await expect(page.locator("#quote dl")).toBeVisible();
  await expect(below(page).locator("#heat")).toBeVisible();
  await expect(page.locator("[data-stock-tab=monthly]")).toHaveAttribute("href", /\/analysis\/monthly\?tickers=QQQ$/);
  await expect(chartOf(page)).not.toHaveAttribute("data-points", /.*/);
  await expect(page.locator("[data-e2e-market-section], [data-e2e-market-line]")).toHaveCount(0);
});

test("a module draws on an instrument page's chart and adds a note, a section and a line", async ({
  page,
}) => {
  const dates = await open(page);
  await page.evaluate((date) => sessionStorage.setItem("iirp.e2e.market", JSON.stringify({
    label: "Probe layer",
    points: [{ date, shape: "dot", tone: "neutral", label: "Probe point", key: "p1" }],
  })), dates.at(-1)!);
  await page.reload();
  await expect(chartOf(page)).toHaveAttribute("data-points", "1");
  const foot = page.locator("[data-chart-foot]");
  await expect(foot).toContainText("Probe layer");
  await expect(foot.locator("[data-e2e-market-note]")).toHaveAttribute("data-e2e-market-note", "QQQ");
  const section = page.locator("[data-e2e-market-section]");
  await expect(section).toHaveAttribute("data-e2e-market-section", "QQQ");
  await expect(section).toHaveAttribute("data-ready", "true");
  const line = page.locator("[data-e2e-market-line]");
  await expect(line).toHaveAttribute("data-e2e-market-line", "QQQ");
  await expect(line).toHaveAttribute("data-compact", "false");
  // The section stands under the chart before the heat, the line with what the value rests on.
  await expect(below(page).locator("[data-e2e-market-section]")).toHaveCount(1);
  await expect(page.locator("[data-topic=overview] [data-e2e-market-line]")).toHaveCount(1);
  expect(await page.evaluate(() => !!(document.querySelector("[data-e2e-market-section]")!
    .compareDocumentPosition(document.getElementById("heat")!) & Node.DOCUMENT_POSITION_FOLLOWING))).toBe(true);

  // A company page is not a market page: the module adds nothing there.
  await page.goto("/companies/0000000123");
  await expect(page.getByTestId("overview-chart").locator("canvas").first()).toBeVisible();
  await expect(page.locator("[data-e2e-market-section], [data-e2e-market-note]")).toHaveCount(0);
});
