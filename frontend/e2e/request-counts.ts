import path from "node:path";
import { expect, output, sample, translated } from "./fixtures";
import type { Page, TestInfo } from "@playwright/test";

type Errors = { status_4xx?: number; status_5xx?: number; timeouts?: number; failures?: number };

const easternToday = () => new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" })
  .format(new Date(sample.clock));

/** Fourteen Eastern days of counts for ``sources``; ``errors`` is keyed by "source|age". */
export function requestCounts(sources: string[], errors: Record<string, Errors>) {
  const today = Date.parse(`${easternToday()}T00:00:00Z`);
  const days = Array.from({ length: 14 }, (_, age) =>
    new Date(today - age * 86_400_000).toISOString().slice(0, 10));
  const items = sources.flatMap((source, rank) => days.flatMap((day, age) => {
    // Some sources are quiet on some days: their cells show a dash.
    if (rank > 1 && age % (rank + 1) === 1) return [];
    const failed = {
      status_4xx: 0, status_5xx: 0, timeouts: 0, failures: 0, ...errors[`${source}|${age}`],
    };
    const requests = (rank === 0 ? 41_000 : 900 * (rank + 1)) + age * 37;
    const bad = failed.status_4xx + failed.status_5xx + failed.timeouts + failed.failures;
    const status_2xx = requests - bad;
    return [{ source, day, requests, bytes: requests * 48_000, status_2xx, ...failed }];
  }));
  return { days, items };
}

/** Opens the section with the mocked counts and checks it at both desktop widths. */
export async function checkRequestCounts(
  page: Page, info: TestInfo, text: (key: string) => string, sources: string[],
  errors: Record<string, Errors>, name: string,
) {
  const body = requestCounts(sources, errors);
  await page.route("**/api/v1/system/requests", route => route.fulfill({ json: body }));
  await page.goto("/data?tab=requests");
  const section = page.locator("#data-requests");
  const today = body.items.filter(item => item.day === body.days[0]);
  const total = (field: "requests" | "status_4xx" | "status_5xx" | "timeouts" | "failures") =>
    today.reduce((sum, item) => sum + item[field], 0);
  const failed = total("status_4xx") + total("status_5xx") + total("timeouts") + total("failures");
  await expect(section.getByText(text("ui.data.requests.today")
    .replace("{{requests}}", new Intl.NumberFormat("en-US").format(total("requests")))
    .replace("{{errors}}", String(failed)), { exact: true })).toBeVisible();
  const table = section.getByTestId("source-requests");
  await expect(table).toBeVisible();
  await expect(table.locator("thead th")).toHaveCount(sources.length + 1);
  await expect(table.locator("tbody tr")).toHaveCount(14);
  const flagged = Object.entries(errors).filter(([key]) => sources.includes(key.split("|")[0]));
  await expect(table.locator("tbody .text-warn")).toHaveCount(flagged.length);
  // The page orders the columns itself; find each source's column by its label.
  const headers = await table.locator("thead th").allTextContents();
  for (const [key, split] of flagged) {
    const [source, age] = key.split("|");
    const column = headers.indexOf(text(`ui.data.requests.source.${source}`));
    expect(column).toBeGreaterThan(0);
    const cell = table.locator("tbody tr").nth(Number(age)).locator("th, td").nth(column);
    const tip = `4xx ${split.status_4xx ?? 0} · 5xx ${split.status_5xx ?? 0}`;
    await expect(cell).toHaveAttribute("title", new RegExp(tip));
  }
  await translated(page);
  for (const [width, height] of [[1366, 768], [1440, 900]]) {
    await page.setViewportSize({ width, height });
    await section.evaluate(element => element.scrollIntoView({ block: "start" }));
    // Neither the page nor the table scrolls sideways at desktop widths.
    const pageFits = () => document.documentElement.scrollWidth <= window.innerWidth;
    expect(await page.evaluate(pageFits)).toBe(true);
    const box = table.locator("..");
    expect(await box.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
    await page.screenshot({ path: path.join(output, `${name}-${width}-${info.project.name}.png`) });
  }
}
