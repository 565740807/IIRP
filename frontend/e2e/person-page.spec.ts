import { test, expect, translated } from "./fixtures";
import { problemsByWindow } from "./layout";

const PERSON = "/people/0000000456?rows=all";

for (const touch of [false, true]) {
  test.describe(touch ? "for fingers" : "with a mouse", () => {
    test.use({ hasTouch: touch, isMobile: touch });
    test(`a person's page fits every window, ${touch ? "for fingers" : "with a mouse"}`, async ({ page }) => {
      await page.goto(PERSON);
      await expect(page.locator("main [data-row-id]").first()).toBeVisible();
      await expect(page.getByTestId("entity-chart").locator("canvas").first()).toBeVisible();
      await translated(page);
      expect(await problemsByWindow(page, "main")).toEqual({});
    });
  });
}

test("a person's trades: chosen by keyboard, opened at the side by a click and on their page by Enter", async ({ page }) => {
  await page.goto(PERSON);
  const rows = page.locator("main [data-row-id]");
  await expect(rows.nth(1)).toBeVisible();
  await rows.first().locator("[data-column=amount]").click();
  const sheet = page.locator("[data-preview-sheet]");
  await expect(sheet.locator("[data-trade-prices]")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(sheet).toHaveCount(0);
  await expect(page.locator("main [data-list]")).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(rows.nth(1)).toHaveAttribute("aria-selected", "true");
  await expect(sheet).toHaveCount(0);
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/transactions\//);
  // The person's page stays until the trade's is ready, with a way back of its own.
  await expect(page.locator("[data-trade-prices=candles]")).toBeVisible();
  await page.locator("[data-page-back]").click();
  await expect(page).toHaveURL(/\/people\/0000000456\?rows=all/);
});

test("a person's page: the sentence names the range, the list has every trade or the purchases and sales", async ({ page, text }) => {
  const read = page.waitForResponse((response) => response.url().includes("/api/v1/people/0000000456?"));
  await page.goto("/people/0000000456");
  const { data } = await (await read).json();
  await expect(page.locator("[data-conclusion]")).toContainText(text("ui.entity.scope.months_other").replace("{{count}}", "6"));
  const scope = page.getByRole("radiogroup", { name: text("ui.entity.rows_label") }).getByRole("radio");
  await expect(scope.nth(1)).toContainText(String(data.items.length));
  await scope.nth(1).click();
  await expect(page).toHaveURL(/rows=all/);
  await page.getByRole("radio", { name: text("ui.range.ten_trades"), exact: true }).click();
  await expect(page).toHaveURL(/range=10t/);
  await expect(page.locator("[data-conclusion]")).not.toContainText(text("ui.entity.scope.months_other").replace("{{count}}", "6"));
});

test("the wheel over a long list of trades moves the page first, then the list, then the page again", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.route(/\/api\/v1\/people\/0000000456\?/, async (route) => {
    const body = await (await route.fetch()).json();
    const { items } = body.data;
    body.data.items = Array.from({ length: 80 }, (_, index) => ({ ...items[index % items.length], id: `long-${index}` }));
    body.data.next_cursor = null;
    await route.fulfill({ json: body });
  });
  await page.goto(PERSON);
  const list = page.locator("main [data-list]");
  await expect(list.locator("[data-row-id]").first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  const state = () => list.evaluate((box) => ({ page: Math.round(scrollY), box: Math.round(box.scrollTop),
    below: Math.round(box.getBoundingClientRect().bottom - innerHeight) }));
  // Only the top 150px of the list are in view, the pointer over them.
  await list.evaluate((box) => scrollTo(0, scrollY + box.getBoundingClientRect().top - innerHeight + 150));
  await page.mouse.move(683, 768 - 75);
  const start = await state();
  expect(start.below).toBeGreaterThan(300);
  await page.mouse.wheel(0, 200);
  await expect.poll(state).toMatchObject({ page: start.page + 200, box: 0 });
  for (let turn = 0; turn < 6; turn++) await page.mouse.wheel(0, 300);
  await expect.poll(async () => (await state()).box).toBeGreaterThan(0);
  expect((await state()).below).toBeLessThanOrEqual(0);
  // Past the last row the page goes on.
  await list.evaluate((box) => {
    const footer = document.createElement("div");
    footer.style.height = "300px";
    document.body.append(footer);
    box.scrollTop = box.scrollHeight;
  });
  const end = await state();
  for (let turn = 0; turn < 4; turn++) { await page.mouse.wheel(0, 100); await page.waitForTimeout(80); }
  await expect.poll(async () => (await state()).page).toBeGreaterThan(end.page);
});
