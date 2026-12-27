import type { Page } from "@playwright/test";

const SPANS = ["1m", "3m", "6m", "1y", "5y"];

/** A span of the page's chart (1m, 3m, 6m, 1y, 5y), as the head's switch offers it. */
export const chartSpan = (page: Page, span: string) =>
  page.locator("[data-chart-controls] [data-slot=segmented]").nth(1).getByRole("radio").nth(SPANS.indexOf(span));

/** The chart as a line or candles. */
export const chartKind = (page: Page, kind: "line" | "candles") =>
  page.locator("[data-chart-controls] [data-slot=segmented]").first().getByRole("radio").nth(kind === "line" ? 0 : 1);

/** A topic beside the chart, in the switch above it: overview, insider, a feature's. */
export const topicLink = (page: Page, key: string) => page.locator(`[data-slot=topics] a[data-value="${key}"]`);

/** The list under the chart: every trade while the insiders are open, else the latest filings. */
export const tradeList = (page: Page) => page.locator("#insider [role=grid]");

/** Its rows. */
export const tradeRows = (page: Page) => page.locator("#insider [data-row-id]");
