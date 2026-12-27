import { test as base, expect, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

export const output = process.env.IIRP_E2E_OUTPUT_DIR!;
export const sample = JSON.parse(fs.readFileSync(path.join(output, "fixtures.json"), "utf8"));
const featureRoot = new URL("../src/features/", import.meta.url);
const featureNames = fs.existsSync(featureRoot) ? fs.readdirSync(featureRoot).filter(name => fs.existsSync(new URL(`${name}/locales/en.json`, featureRoot))) : [];
const translations = Object.fromEntries(["en", "zh"].map(language => [language,
  Object.assign(JSON.parse(fs.readFileSync(new URL(`../src/locales/${language}/translation.json`, import.meta.url), "utf8")),
    ...featureNames.map(name => JSON.parse(fs.readFileSync(new URL(`${name}/locales/${language}.json`, featureRoot), "utf8"))))]));

type ExpectedApiFailure = { path: string; status: number };
export const test = base.extend<{
  text: (key: string) => string; expectedApiFailures: ExpectedApiFailure[]; tolerated: RegExp[];
  colorNotice: boolean;
  routeTeardown: "wait" | "ignoreErrors";
}>({
  expectedApiFailures: [[], { option: true }],
  // The default palette notice shows once per browser; a returning reader no longer sees it.
  // Tests of the notice itself start as a first visit.
  colorNotice: [false, { option: true }],
  // A delayed mock may still be holding a write. Drain it before removing its route.
  routeTeardown: ["wait", { option: true }],
  text: async ({}, use, info) => { await use(key => translations[info.project.name][key]); },
  // Browser errors a test causes on purpose (a missing chunk, a failing page), by pattern.
  tolerated: async ({}, use) => { await use([]); },
  page: async ({ page, context, baseURL, expectedApiFailures, tolerated, colorNotice, routeTeardown },
    use, info) => {
    const errors: string[] = [];
    const expectedFailure = (url: string, status: number) => expectedApiFailures.some(
      failure => new URL(url, baseURL).pathname === failure.path && status === failure.status,
    );
    const untranslated = new Set<string>();
    await page.exposeFunction("reportUntranslated", (keys: string[]) => keys.forEach(key => untranslated.add(key)));
    await context.addInitScript(() => {
      document.addEventListener("DOMContentLoaded", () => {
        const check = () => {
          const keys = document.body.innerText.match(/\b(?:ui|[a-z_]+\.ui)\.[a-z_]+(?:\.[a-z_\d]+)+/g);
          if (keys) void (window as any).reportUntranslated(keys);
        };
        new MutationObserver(check).observe(document.body, { subtree: true, childList: true, characterData: true });
        check();
      });
    });
    await context.addInitScript(language => localStorage.setItem("iirp.language", language), info.project.name);
    if (!colorNotice)
      await context.addInitScript(() => localStorage.setItem("iirp.colors.notice-seen", "1"));
    await page.clock.setFixedTime(new Date(sample.clock));
    await context.route("**/*", async route => {
      const url = new URL(route.request().url());
      if (url.origin !== new URL(baseURL!).origin) {
        errors.push(`External request: ${url.href}`);
        await route.abort();
      } else await route.continue();
    });
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => {
      if (message.type() !== "error") return;
      const httpError = message.text().match(/^Failed to load resource:.*status of (\d+)/);
      if (httpError && expectedFailure(message.location().url, Number(httpError[1]))) return;
      errors.push(message.text());
    });
    page.on("response", response => {
      // No API 404 is expected with these complete local fixtures. Future
      // exceptions must name the exact endpoint and why its absence is normal.
      if (new URL(response.url()).pathname.startsWith("/api/") && response.status() >= 400
        && !expectedFailure(response.url(), response.status()))
        errors.push(`${response.status()} ${response.url()}`);
    });
    page.on("requestfailed", request => {
      // Route navigation may cancel an obsolete query; other failures are errors.
      if (request.url().includes("/api/") && request.failure()?.errorText !== "net::ERR_ABORTED")
        errors.push(`${request.failure()?.errorText} ${request.url()}`);
    });
    await expect.poll(async () => {
      try {
        const response = await page.request.get(`${baseURL}/api/v1/home`);
        return new Date((await response.json()).observed_at).toISOString();
      } catch { return "starting"; }
    }, { message: "The web worker thread must use the same fixed clock as Chromium" })
      .toBe(new Date(sample.clock).toISOString());
    try {
      await use(page);
    } finally {
      // Route callbacks can outlive the final assertion, including after navigation.
      // Drain the context guard first: removing page routes can otherwise resume a
      // request whose context callback is still about to continue it.
      await context.unrouteAll({ behavior: "wait" });
      await page.unrouteAll({ behavior: routeTeardown });
    }
    await info.attach("browser-errors", { body: JSON.stringify(errors), contentType: "application/json" });
    await info.attach("untranslated-keys", { body: JSON.stringify([...untranslated]), contentType: "application/json" });
    expect([...untranslated], "No message keys may flash during rendering or language changes").toEqual([]);
    expect(errors.filter(error => !tolerated.some(pattern => pattern.test(error))),
      "Console, page errors, API failures and external requests").toEqual([]);
  },
});

export async function translated(page: Page) {
  await expect(page.locator("body")).not.toContainText(/\b(?:ui|[a-z_]+\.ui)\.[a-z_]+(?:\.[a-z_]+)+/);
}

/** Opens the conditions of the result shown from its summary line; open already is fine. */
export async function editConditions(page: Page) {
  const drawer = page.locator("[data-conditions-drawer]");
  if (!await drawer.isVisible()) await page.locator("[data-edit-conditions]").click();
  await expect(drawer).toBeVisible();
  return drawer;
}

type Text = (key: string) => string;

/** The page's name: its section's on the section's pages, else its own (for assistive technology). */
export const pageTitle = (page: Page) => page.locator("[data-page-title]:visible");

/** A tab of the section's head above the page, by its key. */
export const sectionTab = (page: Page, key: string) => page.locator(`[data-section-tab="${key}"]`);
export const sectionTabs = (page: Page) => page.locator("[data-section-tab]")
  .evaluateAll(tabs => tabs.map(tab => tab.getAttribute("data-section-tab")));

/** Every page the navigation leads to: the tabs of each section in the top bar, and the menu's. */
export async function everyPage(page: Page) {
  const links = (selector: string) => page.locator(selector)
    .evaluateAll(nodes => nodes.map(node => node.getAttribute("href")!));
  await page.goto("/");
  await expect(page.locator("[data-scroll-header] nav a").first()).toBeVisible();
  const pages: string[] = [];
  for (const href of await links("[data-scroll-header] nav a")) {
    await page.goto(href);
    await expect(pageTitle(page)).toBeAttached();
    const tabs = await links("[data-section-tab]");
    pages.push(...tabs.length ? tabs : [href]);
  }
  // The data page, for the owner, from the menu.
  await openMenu(page);
  return [...pages, ...await links("[data-menu-data]")];
}

/** The top bar's link to a page. */
export const navLink = (page: Page, href: string) => page.locator(`[data-scroll-header] nav a[href="${href}"]`);

/** The top bar's menu of the installation: its button, and what it holds once open. */
export const topMenu = (page: Page) => page.locator("[data-top-menu]");
export async function openMenu(page: Page) {
  await topMenu(page).click();
  const menu = page.locator("[data-top-menu-content]");
  await expect(menu).toBeVisible();
  return menu;
}
/** ``section``: the name of one of the settings, chosen once they are open. */
export async function openSettings(page: Page, text: Text, section?: string) {
  await (await openMenu(page)).getByRole("button", { name: text("ui.settings.open"), exact: true }).click();
  await expect(page.locator("[data-top-menu-content]")).toHaveCount(0);
  if (section) await page.getByRole("dialog").getByRole("radio", { name: text(section), exact: true }).click();
}
export async function openTasks(page: Page, text: Text) {
  await (await openMenu(page)).getByRole("button", { name: text("ui.tasks.title") }).click();
  await expect(page.locator("[data-top-menu-content]")).toHaveCount(0);
}
export async function openData(page: Page) {
  await (await openMenu(page)).locator("[data-menu-data]").click();
}

/** The top bar's count of the owner's tasks, there while any run or need attention. */
export const tasksMark = (page: Page) => page.locator("[data-tasks-mark]");

/** The watched stocks beside the page. */
export const rail = (page: Page) => page.locator("[data-watchlist-rail]");

/** A dialog opened over the page or over the conditions drawer, not the drawer itself. */
export const modal = (page: Page) => page.locator('[role="dialog"]:not([data-conditions-drawer])');

/**
 * Clicks at a point outside the dialog just opened. A dialog hears a press outside from a timer
 * after it has mounted, some milliseconds after it is in the page (a tenth of a second on a busy
 * machine), sooner than a person can move there but not always than a test: the focus moves into
 * the dialog in the same step that sets the timer, so the click goes one timer after it.
 */
export async function clickOutside(page: Page, x: number, y: number) {
  await expect.poll(() => page.evaluate(() => !!document.activeElement?.closest("[role=dialog]"))).toBe(true);
  await page.evaluate(() => new Promise(resolve => setTimeout(resolve)));
  await page.mouse.click(x, y);
}

/** The interval result with a second ticker beside DEMO: the comparison views and a long page. */
export async function twoTickerInterval(page: Page) {
  const original = await (await page.request.get(`/api/v1/analyses/${sample.interval}`)).json();
  const view = structuredClone(original);
  view.results.push({ ...structuredClone(view.results[0]), symbol: "SAMP" });
  view.params.tickers = ["DEMO", "SAMP"];
  await page.route(`**/api/v1/analyses/${sample.interval}`, route => route.fulfill({ json: view }));
}

/**
 * Stops the page clock at about its current time. The clock keeps running until pauseAt()
 * arrives, so on a busy machine a target read just before can already be past. pauseAt() stops
 * the clock before it compares, so it is then stopped where it is, and Date and the timers stay in
 * step, which is all the tests need.
 */
export async function pauseClock(page: Page) {
  const now = await page.evaluate(() => Date.now());
  await page.clock.pauseAt(now + 100).catch((error: Error) => {
    if (!error.message.includes("Cannot fast-forward to the past")) throw error;
  });
}

/**
 * Opens a page with its clock standing still from the start, moved a few milliseconds at a time
 * until ``ready``. What the page does a second after its rows show then waits for all of them,
 * however long they take to load, and starts when the test moves the clock on.
 */
export async function openPaused(page: Page, href: string, ready: () => Promise<boolean>) {
  await page.clock.install({ time: new Date(sample.clock) });
  await pauseClock(page);
  await page.goto(href);
  await expect.poll(async () => {
    await page.clock.runFor(5);
    return ready();
  }, { intervals: [100] }).toBe(true);
}

/** Whether the home page shows its trades (``homeRows`` without waiting). */
export const homeRowsShown = (page: Page) =>
  page.locator("main [data-group-id]").filter({ hasText: /synthetic/i }).first().isVisible();

export async function homeRows(page: Page) {
  await expect(page.locator("main [data-group-id]").filter({ hasText: /synthetic/i }).first()).toBeVisible();
}
export { expect };
