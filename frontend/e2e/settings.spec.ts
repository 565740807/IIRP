import path from "node:path";
import { test, expect, openSettings, output, pageTitle, translated } from "./fixtures";
import type { Page } from "@playwright/test";
import { problemsByWindow } from "./layout";

// Settings and data in one page: subjects at the left, the chosen one's blocks at the right.
const SUBJECTS = ["status", "tasks", "automatic", "prices", "supplement", "guests", "requests", "display", "watchlist"];

test("every subject opens from the list, and the pages fit every window", async ({ page, text }, info) => {
  test.setTimeout(240_000);
  await page.goto("/data");
  await expect(pageTitle(page)).toHaveText(text("ui.page.data"));
  // The installed modules' subjects too.
  const subjects = await page.locator("[data-subject]").evaluateAll((items) =>
    items.map((item) => item.getAttribute("data-subject")!));
  for (const name of SUBJECTS) expect(subjects).toContain(name);
  for (const name of subjects) {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.locator(`[data-subject="${name}"]`).click();
    await expect(page.locator(`[data-subject="${name}"]`)).toHaveAttribute("aria-current", "page");
    await expect(page.locator("[data-slot=subject] section").first()).toBeVisible();
    await expect(page.locator("main [data-slot=skeleton], main [aria-busy=true]")).toHaveCount(0);
    await translated(page);
    await page.screenshot({ path: path.join(output, `settings-${name}-${info.project.name}.png`), fullPage: true });
    expect(await problemsByWindow(page), name).toEqual({});
  }
});

test("links from before the subjects had addresses still lead to their block", async ({ page }) => {
  for (const [address, subject, block] of [
    ["/data#data-requests", "requests", "data-requests"], ["/data#data-tasks", "tasks", "data-tasks"],
    ["/data?category=history&kind=sec", "tasks", "data-tasks"], ["/data#data-guests", "guests", "data-guests"],
    ["/data#data-system", "status", "data-system"],
  ]) {
    await page.goto(address);
    await expect(page.locator(`[data-subject=${subject}]`)).toHaveAttribute("aria-current", "page");
    await expect(page.locator(`#${block}`)).toBeInViewport();
  }
});

test("settings open beside the page they are asked for on, and in their place on the settings page", async ({ page, text }) => {
  await page.goto("/insiders");
  await openSettings(page, text);
  const sheet = page.getByRole("dialog");
  await expect(sheet.getByRole("radiogroup", { name: text("ui.settings.colors.title") })).toBeVisible();
  await expect(page).toHaveURL(/\/insiders$/);
  await sheet.getByRole("link", { name: new RegExp(text("ui.settings.all")) }).click();
  await expect(sheet).toHaveCount(0);
  await expect(page.locator("[data-subject=display]")).toHaveAttribute("aria-current", "page");
  await page.locator("[data-subject=status]").click();
  await openSettings(page, text);
  await expect(page.locator("[data-subject=display]")).toHaveAttribute("aria-current", "page");
  await expect(sheet).toHaveCount(0);
});

const refuse = (page: Page, path: string, method: string) => page.route(path, (route) =>
  route.request().method() === method
    ? route.fulfill({ status: 500, json: { detail: "Not saved" } }) : route.fallback());  // ui-text-ok: synthetic answer

test.describe("colors that cannot be saved", () => {
  test.use({ expectedApiFailures: [{ path: "/api/v1/display", status: 500 }] });
  test("say so and go back to the saved ones", async ({ page, text }) => {
    await refuse(page, "**/api/v1/display", "PUT");
    await page.goto("/data?tab=display");
    const colors = page.getByRole("radiogroup", { name: text("ui.settings.colors.title") });
    await expect(page.locator("[data-strip-choices]")).toBeVisible();
    const chosen = await colors.locator("input:checked").getAttribute("value");
    await colors.locator(`input[value=${chosen === "asia" ? "us" : "asia"}]`).click();
    await expect(page.getByRole("alert")).toHaveText("Not saved");
    await expect(colors.locator(`input[value=${chosen}]`)).toBeChecked();
  });
});

test.describe("an update that cannot be switched", () => {
  test.use({ expectedApiFailures: [{ path: "/api/v1/collection-policy", status: 500 }] });
  test("says so and stays as it is", async ({ page }) => {
    await refuse(page, "**/api/v1/collection-policy", "PATCH");
    await page.goto("/data?tab=automatic");
    const backup = page.locator("[data-policy=backup]");
    const before = await backup.getByRole("switch").getAttribute("aria-checked");
    await backup.getByRole("switch").click();
    await expect(backup).toContainText("Not saved");
    await expect(backup.getByRole("switch")).toHaveAttribute("aria-checked", before!);
  });
});
