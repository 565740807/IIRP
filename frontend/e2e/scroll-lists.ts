import type { Page } from "@playwright/test";
import { expect } from "./fixtures";

type List = "home" | "insiders";
export async function longList(page: Page, list: List) {
  await page.route("**/api/v1/insider/feed-prices?**", route =>
    route.fulfill({ json: { items: {}, price_mismatch_ratio: "0" } }));
  await page.route("**/api/v1/feed?**", async route => {
    const response = await route.fetch();
    const feed = await response.json();
    feed.groups = Array.from({ length: 40 }, (_, index) => ({ ...feed.groups[0],
      id: `reading-${index}`, revision_id: `reading-${index}` }));
    feed.next_cursor = null;
    await route.fulfill({ response, json: feed });
  });
  await page.route("**/api/v1/insider/overview?**", async route => {
    const response = await route.fetch();
    const overview = await response.json();
    overview.large_buys.items = Array.from({ length: 40 }, (_, index) =>
      ({ ...overview.large_buys.items[0], id: `reading-${index}` }));
    await route.fulfill({ response, json: overview });
  });
  // The made-up rows have the first one's trade for their preview.
  await page.route("**/api/v1/transactions/reading-*", async route => {
    const overview = await (await page.request.get("/api/v1/insider/overview?days=30")).json();
    const id = overview.large_buys.items[0].id;
    await route.fulfill({ response: await route.fetch({ url: route.request().url().replace(/reading-\d+/, id) }) });
  });
  const url = list === "home" ? "/" : "/insiders?tab=large_buys";
  const links = page.locator(list === "home"
    ? 'main [data-testid=feed-list] a[href^="/companies/"]'
    : 'main [data-row-id] a[href^="/companies/"]');
  await page.goto(url);
  await expect(links.first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  return { url, links };
}

/** How far down the reader is. What scrolls the list: its own block (the home page's feed on a wide
 * page), the window and then the list (the insider lists), else the window. */
export const place = (page: Page) => page.evaluate(() => {
  const own = location.pathname.startsWith("/insiders") ? document.querySelector("main [data-list]")?.scrollTop ?? 0 : 0;
  return Math.round(own + (document.querySelector("[data-card]:has([data-feed-scroll=block]) > :last-child")
    ?? document.scrollingElement!).scrollTop);
});

/** The home page's first filing in view and how far down the window it stands. */
export const reading = (page: Page) => page.locator("main [data-group-id]").evaluateAll(rows => rows
  .map(row => ({ id: row.getAttribute("data-group-id"), top: Math.round(row.getBoundingClientRect().top) }))
  .find(({ top }) => top >= 60) ?? null);

export async function returnToList(page: Page, list: List, leaving?: () => Promise<void>) {
  const { url, links } = await longList(page, list);
  const scroller = (await page.evaluateHandle(() =>
    document.querySelector<HTMLElement>("[data-card]:has([data-feed-scroll=block]) > :last-child")
      ?? (location.pathname.startsWith("/insiders") ? document.querySelector<HTMLElement>("main [data-list]") : null)
      ?? document.scrollingElement as HTMLElement));
  const target = await scroller.evaluate(box => Math.min(1500,
    Math.round((box.scrollHeight - box.clientHeight) * 0.6)));
  expect(target).toBeGreaterThan(300);
  // The pointer over the rows themselves, wherever the page has them.
  await links.first().hover();
  // A list that lets the page go first takes one turn of the wheel at a time.
  const turn = list === "home" ? target : 300;
  for (let done = 0; done < target; done += turn) await page.mouse.wheel(0, turn);
  await expect.poll(() => place(page)).toBeGreaterThan(300);
  let last = -1;
  await expect.poll(async () => {
    const next = await place(page);
    const stopped = next === last;
    last = next;
    return stopped;
  }).toBe(true);
  // The link must be in view before clicking, so Playwright does not scroll to a different row. A
  // row behind the list's column heads, which stay at its top, is not in view.
  const [top, bottom] = await scroller.evaluate(box => {
    if (box === document.scrollingElement) return [60, innerHeight];
    const { top, bottom } = box.getBoundingClientRect();
    const heads = box.querySelector("[role=columnheader]")?.getBoundingClientRect().bottom ?? top;
    return [heads, Math.min(innerHeight, bottom)];
  });
  const visible = await links.evaluateAll((nodes, [from, to]) => nodes.findIndex(node => {
    const box = node.getBoundingClientRect();
    return box.top >= from && box.bottom < to;
  }), [top, bottom]);
  expect(visible).toBeGreaterThanOrEqual(0);
  const before = await place(page);
  await leaving?.();
  await links.nth(visible).click();
  await expect(page).toHaveURL(/\/companies\//);
  await expect(page.locator("[data-testid=overview-chart] canvas").first()).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(url);
  await expect(links.first()).toBeAttached();
  await page.waitForLoadState("networkidle");
  return before;
}
