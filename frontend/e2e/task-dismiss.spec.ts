import fs from "node:fs";
import path from "node:path";
import { test, expect, translated, output, sample, tasksMark } from "./fixtures";

const zh = JSON.parse(
  fs.readFileSync(new URL("../src/locales/zh/translation.json", import.meta.url), "utf8"));
const ITEMS = ["attention_partial", "attention_failed", "attention_failed_again"]
  .map(name => `SYNTHETIC ${name}`);
type Words = (key: string) => string;

// Dismissing only moves items from "needs attention" into history; the batches stay.
test("dismiss items that need attention, one and all, in both languages", async (
  { page, text }, info) => {
  test.skip(info.project.name !== "en",
    "One language owns these shared dismissals; it checks both languages.");
  // The week an item stays in "needs attention" runs on the database clock.
  await page.clock.setFixedTime(new Date(sample.database_clock));
  const shot = (name: string) =>
    page.screenshot({ path: path.join(output, `task-dismiss-${name}.png`) });
  const drawer = page.getByRole("dialog");
  const entry = tasksMark(page);
  // Other tests may start tasks meanwhile; only the attention part of the label is checked.
  const counted = (words: Words, count: number) => new RegExp(`${words("ui.tasks.entry_label")
    .replace("{{running}}", "\\d+").replace("{{attention}}", String(count))}$`);
  const tab = (words: Words, count: number) => drawer.getByRole("radio",
    { name: `${words("ui.tasks.attention")} ${count || ""}`.trim(), exact: true });
  const open = async (words: Words) => {
    await entry.click();
    await drawer.getByRole("radio", { name: new RegExp(`^${words("ui.tasks.attention")}`) })
      .click();
  };
  const dismiss = (words: Words, title: string) => drawer.getByRole("button",
    { name: words("ui.tasks.dismiss_label").replace("{{title}}", title), exact: true });
  const dismissed = () => page.waitForResponse(r => r.url().endsWith("/api/v1/batches/dismissals"));

  await page.goto("/");
  await expect(entry).toHaveAttribute("aria-label", counted(text, 3));
  await open(text);
  for (const title of ITEMS) await expect(drawer.getByText(title, { exact: true })).toBeVisible();
  await expect(tab(text, 3)).toBeVisible();
  await shot("before-en");

  // The item changed before the dismissal landed: it stays, a note says why, focus stays on it.
  await page.route("**/api/v1/batches/dismissals",
    route => route.fulfill({ json: { dismissed: 0 } }), { times: 1 });
  await dismiss(text, ITEMS[0]).focus();
  await Promise.all([dismissed(), page.keyboard.press("Enter")]);
  await expect(drawer.locator("[data-dismiss-kept]"))
    .toHaveText(text("ui.tasks.dismiss_changed_one"));
  await expect(dismiss(text, ITEMS[0])).toBeFocused();
  await expect(tab(text, 3)).toBeVisible();

  // One item by keyboard: the next item's button takes focus and the counts drop.
  await dismiss(text, ITEMS[0]).focus();
  await Promise.all([dismissed(), page.keyboard.press("Enter")]);
  await expect(drawer.getByText(ITEMS[0], { exact: true })).toBeHidden();
  await expect(dismiss(text, ITEMS[1])).toBeFocused();
  await expect(drawer.locator("[data-dismiss-kept]")).toBeHidden();
  await expect(tab(text, 2)).toBeVisible();
  await expect(entry).toHaveAttribute("aria-label", counted(text, 2));
  // Retry and the result link keep their place next to Dismiss.
  const row = drawer.getByRole("listitem")
    .filter({ has: page.getByText(ITEMS[1], { exact: true }) });
  await expect(row.getByRole("button", { name: text("ui.tasks.action.retry_failed"), exact: true }))
    .toBeVisible();
  await expect(row.getByRole("link", { name: text("ui.tasks.open_result"), exact: true }))
    .toBeVisible();
  await shot("after-en");
  await translated(page);

  // The rest at once in Chinese: focus returns to the tab and the count clears.
  await page.keyboard.press("Escape");
  await page.getByRole("radio", { name: "中文", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "zh-CN");
  const words: Words = key => zh[key];
  await open(words);
  await expect(dismiss(words, ITEMS[2])).toBeVisible();
  await shot("before-zh");
  const all = drawer.getByRole("button",
    { name: zh["ui.tasks.dismiss_all_label"].replace("{{count}}", "2"), exact: true });
  await expect(all).toHaveText(zh["ui.tasks.dismiss_all"]);
  await all.focus();
  await Promise.all([dismissed(), page.keyboard.press("Enter")]);
  await expect(drawer.getByText(zh["ui.tasks.empty.attention"], { exact: true })).toBeVisible();
  await expect(tab(words, 0)).toBeFocused();
  await expect(entry).toHaveAttribute("aria-label", counted(words, 0));
  await shot("after-zh");
  await translated(page);

  // History still lists all three, marked as dismissed, in both languages.
  await drawer.getByRole("link", { name: zh["ui.tasks.open_data"], exact: true }).click();
  const tasks = page.locator("#data-tasks");
  await tasks.getByRole("radio", { name: zh["ui.data.category.history"], exact: true }).click();
  const line = (title: string) => tasks.getByRole("row")
    .filter({ has: page.getByText(title, { exact: true }) });
  // "Dismissed" sits under the status badge and stays inside the status cell.
  const inside = async (title: string) => {
    const mark = line(title).locator("[data-dismissed]");
    const cell = line(title).getByRole("gridcell")
      .filter({ has: page.locator("[data-dismissed]") });
    // The table lays out again after a resize; measure once both boxes are there.
    await expect.poll(async () => {
      const [inner, outer] = [await mark.boundingBox(), await cell.boundingBox()];
      return inner && outer ? outer.x + outer.width - (inner.x + inner.width) : -1;
    }, { message: `${title}: Dismissed stays in its column` }).toBeGreaterThanOrEqual(0);
  };
  for (const title of ITEMS) await expect(line(title)).toContainText(zh["ui.tasks.dismissed"]);
  for (const title of ITEMS) await inside(title);
  await tasks.screenshot({ path: path.join(output, "task-dismiss-history-zh.png") });
  await page.getByRole("radio", { name: "English", exact: true }).click();
  await expect(line(ITEMS[0])).toContainText(text("ui.tasks.dismissed"));
  for (const width of [1366, 1440]) {
    await page.setViewportSize({ width, height: 1000 });
    for (const title of ITEMS) await inside(title);
    await tasks.screenshot({ path: path.join(output, `task-dismiss-history-en-${width}.png`) });
  }
  await translated(page);
});
