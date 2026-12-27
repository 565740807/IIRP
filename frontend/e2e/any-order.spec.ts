import type { BrowserContext, Page } from "@playwright/test";
import { test as base, expect } from "./fixtures";
import { address, pages, switches } from "./pages";

/**
 * Every page with its reads failing, and every page opened from its like with the answers late.
 * The addresses are in pages.json (pages.ts).
 */
const FAILED = "This read failed on purpose";
const test = base.extend({ tolerated: async ({}, use) => { await use([/\b422\b/]); } });
test.describe.configure({ mode: "parallel" });

const isRead = (url: URL) => url.pathname.startsWith("/api/");
const settled = (page: Page) => page.waitForLoadState("networkidle");

/** What the page draws while it waits: placeholders and turning marks, each named by its place. */
const waiting = (page: Page) => page.evaluate(() => {
  const shown = (element: Element) => {
    const box = element.getBoundingClientRect();
    return box.width > 0 && box.height > 0 && getComputedStyle(element).visibility !== "hidden";
  };
  const place = (element: Element) => {
    const names: string[] = [];
    for (let at: Element | null = element; at && names.length < 3; at = at.parentElement) {
      const name = [...at.attributes].find((item) => item.name === "id" || /^data-(?!slot|state)/.test(item.name));
      if (name) names.push(name.name === "id" ? `#${name.value}` : name.name);
    }
    return names.join(" < ");
  };
  return [...document.querySelectorAll(
    "main :is([data-slot=skeleton], .skeleton, [data-loading], [class*='animate-spin'])")].filter(shown).map(place);
});

/** Opens the address, the reads that ``fails`` names failing, once no more is asked. */
async function read(context: BrowserContext, link: string, fails: (read: string) => boolean = () => false) {
  const page = await context.newPage();
  const asked = new Set<string>();
  await page.route(isRead, (route) => {
    const name = new URL(route.request().url()).pathname;
    if (route.request().method() !== "GET") return route.fallback();
    asked.add(name);
    return fails(name) ? route.fulfill({ status: 422, json: { detail: FAILED } }) : route.fallback();
  });
  await page.goto(address(link));
  // A read asked again and again while it fails never settles.
  await settled(page);
  return { page, asked };
}

for (const link of pages) test(`nothing waits forever or silently on ${link}`, async ({ context, page: _guard }) => {
  // A failed read is asked once more after a second; here at once.
  await context.addInitScript(() => {
    const later = window.setTimeout.bind(window);
    window.setTimeout = ((run: TimerHandler, wait?: number, ...rest: unknown[]) =>
      later(run, wait === 1000 ? 0 : wait, ...rest)) as typeof window.setTimeout;
  });
  const { page, asked } = await read(context, link);
  const usual = await waiting(page);
  const known = [...asked].sort();
  // All of them, also those asked only after another; then every other one.
  await Promise.all([["all", () => true], ["one half", (name: string) => known.indexOf(name) % 2 === 1],
    ["the other half", (name: string) => known.indexOf(name) % 2 === 0]].map(async ([name, fails]) => {
    const failing = (await read(context, link, fails as (read: string) => boolean)).page;
    await expect.poll(async () => (await waiting(failing)).filter((place) => !usual.includes(place)),
      { message: `still waiting after ${name} of the reads failed: ${known.join(", ")}` }).toEqual([]);
    if (name === "all") await expect(failing.locator("main").getByText(FAILED)
      .or(failing.locator("main [role=alert]")).first()).toBeVisible();
  }));
});

/** The page's lines with a number in them, and its charts. */
const content = (page: Page) => page.evaluate(() => ({
  lines: document.querySelector("main")!.innerText.split("\n").map((line) => line.trim()).filter((line) => /\d/.test(line)),
  charts: [...document.querySelectorAll("main canvas")].filter((chart) => chart.getBoundingClientRect().height > 40).length,
}));

/** Follows a link within the app: the page stays loaded, as from the side panel or a search. */
const follow = (page: Page, link: string) => page.evaluate((to) => {
  history.pushState({}, "", to);
  dispatchEvent(new PopStateEvent("popstate", { state: {} }));
}, link);

/** A page whose reads wait for ``release`` when ``holds`` says so. */
async function open(context: BrowserContext, link: string) {
  const page = await context.newPage();
  const asked = new Set<string>();
  const state = { holds: (_read: string) => false, held: 0, release: () => {} };
  await page.route(isRead, async (route) => {
    const { pathname, search } = new URL(route.request().url());
    const read = pathname + search;
    asked.add(read);
    if (state.holds(read)) {
      state.held += 1;
      await new Promise<void>((resolve) => {
        const before = state.release;
        state.release = () => { before(); resolve(); };
      });
    }
    await route.fallback().catch(() => undefined);
  });
  return { page, asked, state, go: async () => { await page.goto(link); await settled(page); } };
}

for (const [from, to] of switches) test(`${to} opened from ${from} shows nothing of it`, async ({ context, page: _guard }) => {
  const [last, next, late] = [await open(context, address(from)), await open(context, address(to)), await open(context, address(from))];
  await Promise.all([last.go(), next.go()]);
  const [before, own] = [await content(last.page), await content(next.page)];
  const others = (lines: string[]) => lines.filter((line) => before.lines.includes(line) && !own.lines.includes(line));

  // While its own reads are on their way.
  const known = new Set(last.asked);
  last.state.holds = (read) => !known.has(read);
  await follow(last.page, address(to));
  await expect.poll(() => last.state.held, "the next page has reads of its own").toBeGreaterThan(0);
  await expect.poll(async () => others((await content(last.page)).lines), "numbers of the last page").toEqual([]);
  await expect.poll(async () => (await content(last.page)).charts, "charts of the last page").toBe(0);
  last.state.release();

  // The first page's own answers, when they come after the next page is there.
  late.state.holds = (read) => !next.asked.has(read);
  await late.page.goto(address(from), { waitUntil: "commit" });
  await expect.poll(() => late.state.held, "the first page has reads of its own").toBeGreaterThan(0);
  late.state.holds = () => false;
  await follow(late.page, address(to));
  await expect.poll(async () => (await content(late.page)).lines.length).toBeGreaterThan(0);
  late.state.release();
  await settled(late.page);
  await expect.poll(async () => others((await content(late.page)).lines), "late answers about the last page").toEqual([]);
});
