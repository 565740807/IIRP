import { test, expect, translated } from "./fixtures";
import { tradeList } from "./stock-page";
import type { Page } from "@playwright/test";

// The trade table's optional columns whose headers are plain text, in table order.
const PLAIN = ["filed", "action", "shares", "price", "amount", "after", "ownership"];

async function openMenu(page: Page) {
  await page.locator("[data-column-settings]").first().click();
  const menu = page.locator("[data-column-menu]");
  await expect(menu.getByRole("checkbox").first()).toBeVisible();
  return menu;
}

const names = (menu: ReturnType<Page["locator"]>) =>
  menu.locator("li label").evaluateAll(labels => labels.map(label => label.textContent!.trim()));

test("the column menu names each trade column as its header does", async ({ page, text }) => {
  const keys = PLAIN.map(id => `ui.trades.${id}`);
  const company = tradeList(page);
  const person = page.getByRole("grid", { name: text("ui.trades.table_label") });
  // Among them a company's list names the insider, a person's the company.
  for (const [path, second, table] of [
    ["/people/0000000456?rows=all", "ui.trades.company", person],
    ["/companies/0000000123?tab=insider&rows=all", "ui.entity.overview.person", company],
  ] as const) {
    const columns = [keys[0], second, ...keys.slice(1)];
    const heads = table.getByRole("columnheader");
    await page.goto(path);
    await expect(table.locator("tbody tr, [data-row-id]").first()).toBeVisible();
    const menu = await openMenu(page);
    // Columns that start hidden are named too, not by their ids.
    const expected = columns.map(key => text(key));
    expect((await names(menu)).slice(0, columns.length)).toEqual(expected);
    for (const id of ["filed", "after", "ownership"])
      await expect(menu.getByRole("checkbox", { name: text(`ui.trades.${id}`), exact: true })).not.toBeChecked();
    // Switched on by hand they stay however narrow the list is, under the menu's own words.
    for (const checkbox of await menu.getByRole("checkbox").all()) await checkbox.check();
    await page.keyboard.press("Escape");
    // A list leaves out what does not fit: a company's has every column enlarged, a person's in a
    // window wide enough.
    const window = page.viewportSize()!;
    if (table === company) await page.locator("#insider > header").getByRole("button").last().click();
    else await page.setViewportSize({ width: 2560, height: window.height });
    const every = table === company ? page.getByRole("dialog").getByRole("columnheader") : heads;
    await expect(every.last()).toBeVisible();
    const headers = await every.evaluateAll(cells => cells.map(cell => cell.textContent!.trim()));
    expect(headers).toContain(text("ui.trades.traded"));
    for (const id of ["filed", "action", "amount", "after", "ownership"]) expect(headers).toContain(text(`ui.trades.${id}`));
    await page.setViewportSize(window);
    // The choice is kept under the same column ids: reloaded, they stay shown.
    await page.reload();
    await expect(heads.filter({ hasText: text("ui.trades.filed") })).toHaveCount(1);
    await (await openMenu(page)).getByRole("button", { name: text("ui.view.columns_reset") }).click();
    await page.keyboard.press("Escape");
    await expect(heads.filter({ hasText: text("ui.trades.filed") })).toHaveCount(0);
  }
});

test("column menu names fit the menu", async ({ page, text }) => {
  await page.goto("/people/0000000456?rows=all");
  await expect(page.locator("main [data-row-id]").first()).toBeVisible();
  const menu = await openMenu(page);
  await menu.screenshot({ path: test.info().outputPath("column-menu.png") });
  await expect(menu.getByRole("checkbox", { name: text("ui.trades.filed"), exact: true })).toBeVisible();
  await translated(page);
  // Every name stays inside the menu, wrapping rather than running past its edge.
  const layout = await menu.evaluate(box => {
    const edge = box.getBoundingClientRect().right;
    return {
      wide: box.scrollWidth > box.clientWidth,
      past: [...box.querySelectorAll("li label > span")]
        .filter(name => name.scrollWidth > name.clientWidth + 1 || name.getBoundingClientRect().right > edge)
        .map(name => name.textContent),
    };
  });
  expect(layout).toEqual({ wide: false, past: [] });
});
