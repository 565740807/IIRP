import type { Page, Route } from "@playwright/test";
import { test, expect, sample, editConditions } from "./fixtures";

/** Follows a link within the app: the page stays loaded, as from the side panel or a search. */
const open = (page: Page, path: string) => page.evaluate((to) => {
  history.pushState({}, "", to);
  dispatchEvent(new PopStateEvent("popstate", { state: {} }));
}, path);

/** Requests to ``pattern`` wait, each until its own answer is given. */
async function held(page: Page, pattern: string, method = "POST") {
  const routes: Route[] = [];
  await page.route(pattern, (route) => {
    if (route.request().method() !== method) return route.fallback();
    routes.push(route);
  });
  return routes;
}

const saved = async (page: Page, id: string) =>
  (await page.request.get(`/api/v1/analyses/${id}`)).json();
const later = { timeout: 5_000 };

/** A study the server does not hold, answered here; during a session it is read with today too. */
const standIn = (page: Page, id: string, study: object, wait = 0) =>
  page.route((url) => [`/api/v1/analyses/${id}`, `/api/v1/analyses/${id}/today`].includes(url.pathname), async (route) => {
    await new Promise((resolve) => setTimeout(resolve, wait));
    await route.fulfill({ json: { ...study, id } });
  });

test("a study fetched again does not take the reader away from the study opened since",
  async ({ page }) => {
  const first = await saved(page, sample.monthly);
  await page.route(`**/api/v1/analyses/${sample.monthly}`, (route) =>
    route.fulfill({ json: { ...first, freshness: { ...first.freshness, expired: true } } }));
  const refresh = await held(page, `**/api/v1/analyses/${sample.monthly}/refresh*`);
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  await expect.poll(() => refresh.length, later).toBe(1);
  const other = "00000000-0000-4000-8000-000000000003";
  await standIn(page, other, first);
  await open(page, `/analysis/monthly?id=${other}`);
  await expect(page.locator("[data-summary-item=tickers]")).not.toHaveValue("");
  const next = page.waitForResponse((response) => response.url().includes("/refresh"));
  await refresh[0].fulfill({ status: 202, json: { ...first, id: "00000000-0000-4000-8000-000000000001" } });
  await next;
  await page.waitForTimeout(300);
  expect(new URL(page.url()).search).toBe(`?id=${other}`);
});

test("a study asked for on a stock page opens nothing once the reader has left it",
  async ({ page }) => {
  await page.goto("/companies/0000000123");
  const asked = await held(page, "**/api/v1/analyses");
  await page.locator("[data-stock-tab=monthly]").click();
  await expect.poll(() => asked.length, later).toBe(1);
  await open(page, "/");
  await expect(page).toHaveURL(/\/$/);
  const answer = await saved(page, sample.monthly);
  const done = page.waitForResponse((response) => response.request().method() === "POST"
    && new URL(response.url()).pathname === "/api/v1/analyses");
  await asked[0].fulfill({ status: 202, json: answer });
  await done;
  await page.waitForTimeout(300);
  expect(new URL(page.url()).pathname).toBe("/");
});

test("conditions being edited stay when the study shown is fetched again", async ({ page }) => {
  const next = "00000000-0000-4000-8000-000000000002";
  const first = await saved(page, sample.monthly);
  await page.route(`**/api/v1/analyses/${sample.monthly}`, (route) =>
    route.fulfill({ json: { ...first, freshness: { ...first.freshness, expired: true } } }));
  const refresh = await held(page, `**/api/v1/analyses/${sample.monthly}/refresh*`);
  await standIn(page, next, first, 500);
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  await expect.poll(() => refresh.length, later).toBe(1);
  const drawer = await editConditions(page);
  const tickers = drawer.locator("textarea");
  await tickers.fill("DEMO, SAMP, TEST");
  await refresh[0].fulfill({ status: 202, json: { ...first, id: next } });
  await expect(page).toHaveURL(new RegExp(`id=${next}`));
  await page.waitForTimeout(800);
  await expect(tickers).toHaveValue("DEMO, SAMP, TEST");
});

test("two choices changed in a row are asked for together, and only the last answer opens",
  async ({ page }) => {
  // A variant the server really holds, to open as the last answer.
  const made = await page.request.post(`/api/v1/events/analyses/${sample.earnings}/variant`, {
    headers: { "X-IIRP-Client": "web" }, data: { request_id: crypto.randomUUID(), n: 7 } });
  const last = (await made.json()).analysis_id;
  const variants = await held(page, `**/api/v1/events/analyses/${sample.earnings}/variant`);
  await page.goto(`/analysis/earnings?a=${sample.earnings}`);
  await expect(page.locator("[data-summary-item=tickers]")).toHaveValue("DEMO");
  const drawer = await editConditions(page);
  await drawer.locator("input[name=market-benchmark]:not(:checked)").first().check();
  await expect.poll(() => variants.length, later).toBe(1);
  await drawer.locator("input[name=sector-benchmark]:not(:checked)").first().check();
  await expect.poll(() => variants.length, later).toBe(2);
  const [one, both] = variants.map((route) => route.request().postDataJSON());
  expect(both).toMatchObject({ benchmark: one.benchmark });
  expect(both).toHaveProperty("sector_benchmark");
  await variants[1].fulfill({ status: 202, json: { analysis_id: last } });
  await expect(page).toHaveURL(new RegExp(`a=${last}`));
  await variants[0].fulfill({ status: 202, json: { analysis_id: sample.earnings } });
  await page.waitForTimeout(300);
  await expect(page).toHaveURL(new RegExp(`a=${last}`));
});

const fresh = (n: number) => `00000000-0000-4000-8000-00000000001${n}`;

test("a study started while the expired one is fetched again still opens", async ({ page }) => {
  const first = await saved(page, sample.monthly);
  await page.route(`**/api/v1/analyses/${sample.monthly}`, (route) =>
    route.fulfill({ json: { ...first, freshness: { ...first.freshness, expired: true } } }));
  for (const n of [1, 2]) await standIn(page, fresh(n), first);
  const refresh = await held(page, `**/api/v1/analyses/${sample.monthly}/refresh*`);
  const made = await held(page, "**/api/v1/analyses");
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  await expect.poll(() => refresh.length, later).toBe(1);
  const drawer = await editConditions(page);
  await drawer.locator("textarea").fill("TEST");
  await drawer.locator("button[type=submit]").click();
  await expect.poll(() => made.length, later).toBe(1);
  await refresh[0].fulfill({ status: 202, json: { ...first, id: fresh(1) } });
  await expect(page).toHaveURL(new RegExp(`id=${fresh(1)}`));
  await made[0].fulfill({ status: 202, json: { ...first, id: fresh(2) } });
  await expect(page).toHaveURL(new RegExp(`id=${fresh(2)}`), later);
});

test("choices made while the expired event analysis is fetched again go together and open",
  async ({ page }) => {
  const path = `/api/v1/events/analyses/${sample.earnings}`;
  const first = await (await page.request.get(path)).json();
  await page.route((url) => url.pathname === path, (route) =>
    route.fulfill({ json: { ...first, freshness: { ...first.freshness, expired: true } } }));
  // Analyses the server really holds: the one fetched again and the one asked for.
  const make = async (n: number) => (await (await page.request.post(`${path}/variant`, {
    headers: { "X-IIRP-Client": "web" }, data: { request_id: crypto.randomUUID(), n } })).json()).analysis_id;
  const [again, last] = [await make(8), await make(9)];
  const replaced = await (await page.request.get(`/api/v1/events/analyses/${again}`)).json();
  const refresh = await held(page, `**${path}/refresh*`);
  const variants = await held(page, "**/api/v1/events/analyses/*/variant");
  await page.goto(`/analysis/earnings?a=${sample.earnings}`);
  await expect.poll(() => refresh.length, later).toBe(1);
  const drawer = await editConditions(page);
  await drawer.locator("input[name=market-benchmark]:not(:checked)").first().check();
  await expect.poll(() => variants.length, later).toBe(1);
  await refresh[0].fulfill({ status: 202, json: replaced });
  await expect(page).toHaveURL(new RegExp(`a=${again}`));
  // The choices are the new analysis's before one of them is changed.
  await expect(drawer.locator("input[name=sector-benchmark]").first()).toBeChecked();
  await drawer.locator("input[name=sector-benchmark]:not(:checked)").first().check();
  await expect.poll(() => variants.length, later).toBe(2);
  const [one, both] = variants.map((route) => route.request().postDataJSON());
  expect(both).toMatchObject({ benchmark: one.benchmark });
  await variants[1].fulfill({ status: 202, json: { analysis_id: last } });
  await expect(page).toHaveURL(new RegExp(`a=${last}`), later);
  await variants[0].fulfill({ status: 202, json: { analysis_id: again } });
  await page.waitForTimeout(300);
  await expect(page).toHaveURL(new RegExp(`a=${last}`));
});
