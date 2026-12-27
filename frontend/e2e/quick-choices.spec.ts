import type { Page } from "@playwright/test";
import { expect, homeRows, test } from "./fixtures";

// Both events run in one browser task, before the router can render the first change.
async function together(page: Page, first: string, second: string, value?: string) {
  await expect(page.locator(first)).toBeVisible();
  await expect(page.locator(second)).toBeVisible();
  await page.evaluate(({ first, second, value }) => {
    document.querySelector<HTMLElement>(first)!.click();
    const control = document.querySelector<HTMLElement>(second)!;
    if (control instanceof HTMLSelectElement) {
      control.value = value!;
      control.dispatchEvent(new Event("change", { bubbles: true }));
    } else control.click();
  }, { first, second, value });
}

test("the home feed keeps both quick choices", async ({ page }) => {
  await page.goto("/");
  await homeRows(page);
  await page.locator("[data-feed-options]").click();
  await together(page, "[data-feed-options-panel] [data-value=transaction]", "[data-feed-type]", "all");
  await expect(page.locator("[data-filter-chip]")).toHaveCount(2);
  await expect(page).toHaveURL(url => url.searchParams.get("order") === "transaction" && url.searchParams.get("filter") === "all");
});

test("the latest filings keep both quick choices", async ({ page }) => {
  await page.goto("/insiders/latest");
  await page.locator("[data-facet=order]").click();
  const type = "main [role=radio][data-value=buy]";
  await together(page, "[role=menuitemradio][data-value=transaction]", type);
  await expect(page.locator(type)).toHaveAttribute("aria-checked", "true");
  await expect(page.locator("[data-facet=order]")).toHaveAttribute("data-changed", "true");
  await expect(page).toHaveURL(url => url.searchParams.get("order") === "transaction" && url.searchParams.get("filter") === "buy");
});

test("the task list keeps both quick choices", async ({ page }) => {
  await page.goto("/data?tab=tasks");
  const status = "#data-tasks [data-value=history]";
  const kind = "#data-tasks [data-filter-bar] select";
  await together(page, status, kind, "sec");
  await expect(page.locator(status)).toHaveAttribute("aria-checked", "true");
  await expect(page.locator(kind)).toHaveValue("sec");
  await expect(page).toHaveURL(url => url.searchParams.get("category") === "history" && url.searchParams.get("kind") === "sec");
});

test("the calendar keeps both quick choices", async ({ page }) => {
  await page.goto("/analysis/calendar");
  const sort = "[data-calendar-sort] [data-value=vol]";
  const by = "[data-calendar-by] [data-value=QQQ]";
  await together(page, sort, by);
  await expect(page.locator(sort)).toHaveAttribute("aria-checked", "true");
  await expect(page.locator(by)).toHaveAttribute("aria-checked", "true");
  await expect(page).toHaveURL(url => url.searchParams.get("sort") === "vol" && url.searchParams.get("by") === "QQQ");
});
