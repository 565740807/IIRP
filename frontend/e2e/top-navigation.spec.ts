import {
  test, expect, sample, translated, homeRows, output, openMenu, openTasks, openSettings, openData,
  topMenu,
} from "./fixtures";
import type { Page } from "@playwright/test";
import path from "node:path";

const health = (page: Page, severity: string) =>
  page.route("**/api/v1/system/health", route => route.fulfill({ json: {
    status: "issues", checked_at: sample.clock,
    groups: [{ key: "backup_stale", severity, count: 1,
      message: JSON.stringify({ code: "health.backup_none", params: {} }), action: null }],
  } }));

test("the top bar highlights the current page and works from the keyboard", async ({ page }) => {
  await page.goto("/");
  await homeRows(page);
  await page.keyboard.press("/");
  await expect(page.locator("header input[aria-keyshortcuts='/']")).toBeFocused();
  const nav = page.locator("[data-scroll-header] nav");
  const links = nav.locator("a");
  await links.first().focus();
  await page.keyboard.press("ArrowRight");
  await expect(links.nth(1)).toBeFocused();
  await page.keyboard.press("End");
  await expect(links.last()).toBeFocused();
  await page.keyboard.press("ArrowRight");
  await expect(links.first()).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(links.nth(1)).toBeFocused();
  const href = await links.nth(1).getAttribute("href");
  await page.keyboard.press("Enter");
  await expect.poll(() => new URL(page.url()).pathname).toBe(href);
  await expect(nav.locator('a[aria-current="page"]')).toHaveCount(1);
  await expect(links.nth(1)).toHaveAttribute("aria-current", "page");

  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  await expect(page.locator("main canvas:visible").first()).toBeVisible();
  const analysis = nav.locator('a[href^="/analysis/monthly"]');
  await expect(analysis).toHaveAttribute("aria-current", "page");
  // Away from the analysis, its entry opens the monthly page on its default research.
  await nav.locator('a[href="/sectors"]').click();
  await expect(nav.locator('a[href="/sectors"]')).toHaveAttribute("aria-current", "page");
  await expect(analysis).toHaveAttribute("href", "/analysis/monthly");
  await expect(analysis).not.toHaveAttribute("aria-current", "page");
  await analysis.click();
  await expect(page).toHaveURL(/\/analysis\/monthly$/);
  await page.goto("/analysis/interval");
  await expect(analysis).toHaveAttribute("aria-current", "page");
  await page.goBack();
  await expect(page).toHaveURL(/\/analysis\/monthly$/);
  await page.goto("/companies/0000000123");
  // A detail page has no current entry; its head leads back.
  await expect(nav.locator('a[aria-current="page"]')).toHaveCount(0);
  await expect(page.locator("main [data-page-back]")).toBeVisible();
  await translated(page);
});

/** What in the bar does not fit: cut, over another part, or a current entry out of view. */
const barProblems = (page: Page) => page.evaluate(() => {
  const bar = document.querySelector<HTMLElement>("[data-scroll-header]")!;
  const shown = (node: Element) => node.getClientRects().length > 0;
  const box = (node: Element) => node.getBoundingClientRect();
  const problems: string[] = [];
  if (bar.scrollWidth > bar.clientWidth) problems.push("the bar overflows");
  const nav = bar.querySelector("nav")!;
  const current = nav.querySelector("[aria-current=page]");
  if (current && (box(current).left < box(nav).left - 1 || box(current).right > box(nav).right + 1)) {
    problems.push("the current entry is out of view");
  }
  const parts = [...bar.querySelectorAll("a, button, input, [role=radio]")].filter(shown)
    .filter(node => !nav.contains(node) || (box(node).right <= box(nav).right && box(node).left >= box(nav).left));
  for (const node of parts) {
    const { left, right, height } = box(node);
    const name = node.getAttribute("aria-label") ?? node.textContent ?? "";
    if (left < 0 || right > innerWidth) problems.push(`outside: ${name}`);
    if (matchMedia("(pointer: coarse)").matches && height < 40) problems.push(`small for a finger: ${name}`);
    for (const other of parts) {
      if (node === other || node.contains(other) || other.contains(node)) continue;
      if (left < box(other).right - 1 && box(other).left < right - 1) problems.push(`${name} over ${other.textContent}`);
    }
  }
  return problems;
});

for (const touch of [false, true]) {
  test.describe(touch ? "for fingers" : "with a mouse", () => {
    test.use({ hasTouch: touch, isMobile: touch });
    test(`the top bar fits every width, ${touch ? "for fingers" : "with a mouse"}`, async ({ page }, info) => {
      await health(page, "critical");
      await page.goto("/insiders");
      await expect(topMenu(page)).toBeVisible();
      for (const width of [375, 590, 699, 701, 820, 999, 1001, 1180, 1359, 1361, 1440, 2000, 2560]) {
        await page.setViewportSize({ width, height: 820 });
        await expect.poll(() => barProblems(page), { message: `${width}` }).toEqual([]);
        // The language is in the bar, or in the menu where the bar has no room for it.
        const inBar = page.locator("[data-scroll-header]").getByRole("radio", { name: "中文" });
        await expect(inBar).toBeVisible({ visible: !touch && width >= 1360 });
        if (width === 820 || width === 1361) {
          await page.screenshot({ path: path.join(output, `top-bar-${touch ? "touch" : "mouse"}-${width}-${info.project.name}.png`) });
        }
      }
      await page.setViewportSize({ width: 820, height: 820 });
      const menu = await openMenu(page);
      await expect(menu.getByRole("radio", { name: "中文" })).toBeVisible();
      await translated(page);
    });
  });
}

test("where the search has no room an icon or / opens it over the bar", async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 800 });
  await page.goto("/");
  await homeRows(page);
  const box = page.locator("header input[aria-keyshortcuts='/']");
  await expect(box).toBeHidden();
  await page.locator("[data-search-open]").click();
  await expect(box).toBeFocused();
  // Without a keyboard the empty box has a button that closes it.
  await page.locator("[data-search-close]").click();
  await expect(box).toBeHidden();
  await expect(page.locator("[data-search-open]")).toBeFocused();
  await page.locator("[data-search-open]").click();
  await page.keyboard.press("Escape");
  await expect(box).toBeHidden();
  await expect(page.locator("[data-search-open]")).toBeFocused();
  await page.keyboard.press("/");
  await expect(box).toBeFocused();
  await box.fill("demo");
  await page.getByRole("option").first().click();
  await expect(page).toHaveURL(/\/companies\/0000000123$/);
  await expect(box).toBeHidden();
});

test("the menu leads to the tasks, the settings and the data page, and gives the focus back", async ({ page, text }) => {
  await page.goto("/");
  await homeRows(page);
  // Twice: the second time their code is there at once.
  for (const round of [1, 2]) {
    await openTasks(page, text);
    await expect(page.locator("[data-slot=sheet-content]"), `${round}`).toContainText(text("ui.tasks.title"));
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(topMenu(page)).toBeFocused();
    await openSettings(page, text);
    await expect(page.locator("[data-settings-shown]"), `${round}`).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(topMenu(page)).toBeFocused();
  }
  await openData(page);
  await expect(page).toHaveURL(/\/data$/);
  await expect(page.locator("[data-scroll-header] nav a[aria-current=page]")).toHaveCount(0);
  // Several migration heads read as their count and the core head; opened, the names wrap
  // after their commas, never inside a name.
  await page.setViewportSize({ width: 1366, height: 768 });
  const heads = page.locator("dt", { hasText: text("ui.system.migration") })
    .locator("xpath=following-sibling::dd[1]").locator("[data-migration-heads]");
  await expect(heads.locator("summary")).toContainText(/\b\d{4}_\w+/);
  await heads.locator("summary").click();
  await expect(heads.locator("p")).toHaveText(/^[^,\s]+(, [^,\s]+)+$/);
});

test("system status leads the data page; a critical problem marks the menu and leads there", async ({
  page, text,
}, info) => {
  await health(page, "critical");
  await page.goto("/");
  await homeRows(page);
  await expect(topMenu(page)).toHaveAttribute("data-mark", "true");
  await expect(topMenu(page)).toHaveAccessibleName(`${text("ui.nav.menu")} ${text("ui.nav.health_issue")}`);
  await page.locator("[data-scroll-header]").first().screenshot({ path: path.join(output, `top-nav-dot-${info.project.name}.png`) });
  const issue = (await openMenu(page)).locator("[data-menu-issue]");
  await expect(issue).toHaveText(text("health.backup_none"));
  await issue.click();
  await expect(page).toHaveURL(/\/data#data-health%2F/);
  await expect(page.locator("#data-health")).toBeInViewport();
  const system = page.locator("#data-system");
  await expect(system.getByRole("heading", { name: text("ui.system.title") })).toBeVisible();
  await expect(system.getByText(text("ui.system.worker"), { exact: true })).toBeVisible();
  // The health check leads, and the list of subjects says how many problems there are.
  await expect(page.locator("main section").first()).toContainText(text("ui.data.health"));
  await expect(page.locator("[data-subject=status] [data-problems]")).toBeVisible();
  await translated(page);

  // Warnings and notes stay on the data page; only a critical problem marks the menu.
  for (const severity of ["warning", "info"]) {
    await page.unroute("**/api/v1/system/health");
    await health(page, severity);
    const read = page.waitForResponse("**/api/v1/system/health");
    await page.goto("/");
    await homeRows(page);
    await read;
    await expect(topMenu(page)).toHaveAccessibleName(text("ui.nav.menu"));
    await expect(topMenu(page)).not.toHaveAttribute("data-mark");
  }
});
