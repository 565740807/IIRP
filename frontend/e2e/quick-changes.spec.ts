import type { Route } from "@playwright/test";
import { test, expect, openSettings } from "./fixtures";

test("a custom color picked just before the settings close is saved", async ({ page, text }) => {
  const display = await (await page.request.get("/api/v1/display")).json();
  const saved: any[] = [];
  // Answered here: the other tests share this server's settings.
  await page.route("**/api/v1/display", (route) => {
    if (route.request().method() !== "PUT") return route.fallback();
    const { colors } = route.request().postDataJSON();
    saved.push(colors);
    return route.fulfill({ json: { ...display, colors } });
  });
  await page.goto("/");
  await openSettings(page, text);
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("radio", { name: new RegExp(text("ui.settings.colors.preset.custom")) }).click();
  await expect.poll(() => saved.length).toBe(1);
  await dialog.locator("input[type=color]").first().fill("#123456");
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect.poll(() => saved.at(-1).up).toBe("#123456");
});

test("stocks removed in a row are removed one after another", async ({ page }) => {
  const list = await (await page.request.get("/api/v1/watchlist")).json();
  const asked: { ticker: string; route: Route }[] = [];
  await page.route("**/api/v1/watchlist/*", (route) => {
    if (route.request().method() !== "DELETE") return route.fallback();
    asked.push({ ticker: route.request().url().split("/").pop()!, route });
  });
  await page.goto("/");
  const row = (ticker: string) => page.locator(`[data-watchlist-rail] [data-watch-remove="${ticker}"]`);
  const without = (...gone: string[]) => ({ ...list,
    items: list.items.filter((item: { ticker: string }) => !gone.includes(item.ticker)) });
  await row("DEMO").click();
  await expect.poll(() => asked.length).toBe(1);
  await row("SAMP").click();
  await expect(row("SAMP")).toHaveCount(0);
  await page.waitForTimeout(300);
  // Two changes under way at once could be answered in either order.
  expect(asked.map((item) => item.ticker)).toEqual(["DEMO"]);
  await asked[0].route.fulfill({ json: without("DEMO") });
  await expect.poll(() => asked.length).toBe(2);
  await expect(row("SAMP")).toHaveCount(0);
  await asked[1].route.fulfill({ json: without("DEMO", "SAMP") });
});

test("the summary of a company's trades keeps its range's name until the next range is in",
  async ({ page, text }) => {
  await page.goto("/companies/0000000123?tab=insider");
  const months = text("ui.entity.scope.months_other").replace("{{count}}", "6");
  const line = page.getByText(months).first();
  await expect(line).toBeVisible();
  const held: Route[] = [];
  await page.route("**/api/v1/companies/0000000123?*", (route) => { held.push(route); });
  await page.getByRole("radio", { name: text("ui.range.ten_trades"), exact: true }).click();
  await expect.poll(() => held.length).toBe(1);
  await expect(line).toBeVisible();
  await held[0].continue();
  await expect(line).toHaveCount(0);
});

test("an edited prompt survives a click beside its window", async ({ page, text }) => {
  await page.goto("/analysis/events");
  const edit = page.getByRole("button", { name: text("ui.ai.prompt.view_edit"), exact: true });
  await edit.click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: text("ui.ai.prompt.edit"), exact: true }).click();
  const box = dialog.locator("textarea");
  await box.fill("A prompt of my own");
  await page.mouse.click(5, 500);
  await page.waitForTimeout(300);
  await expect(box).toHaveValue("A prompt of my own");
  // Unchanged, the window closes as any other.
  await dialog.getByRole("button", { name: text("ui.cancel"), exact: true }).click();
  await page.mouse.click(5, 500);
  await expect(dialog).toHaveCount(0);
});
