import type { Page } from "@playwright/test";
import { test, expect, sample, editConditions } from "./fixtures";

type Text = (key: string) => string;
const answer = (page: Page, text: Text) => page.getByLabel(text("ui.events.paste.label"), { exact: true });

/** Opens the step that takes the answer: always open for events, optional for earnings. */
async function openPaste(page: Page, text: Text) {
  const optional = page.getByRole("button", { name: text("ui.events.dates.ai_optional"), exact: true });
  await expect(answer(page, text).or(optional)).toBeVisible();
  if (!await answer(page, text).isVisible()) await optional.click();
  await expect(answer(page, text)).toBeVisible();
}

const ANSWER = `\`\`\`json
{"events": [
  {"ticker": "DEMO", "date": "2024-01-10", "session": "during", "name": "SYNTHETIC one"},
  {"ticker": "DEMO",
   "date": "10 January", "session": "during", "name": "SYNTHETIC two"}
]}
\`\`\``;

test("a problem of the pasted JSON names its line and shows it in the box", async ({ page, text }) => {
  await page.goto("/analysis/events");
  await openPaste(page, text);
  const box = answer(page, text);
  const problems = page.locator("[data-issues=error] li");
  const line = (n: number) => text("ui.ai.line").replace("{{line}}", String(n));
  const marked = () => box.evaluate((node: HTMLTextAreaElement) =>
    node.value.slice(node.selectionStart, node.selectionEnd));
  await box.fill(ANSWER);
  // Counted in the text as pasted, with its fence.
  await expect(problems).toHaveCount(1);
  await expect(problems).toContainText(line(5));
  await expect(problems).toContainText(text("ui.ai.item").replace("{{index}}", "2"));
  await problems.getByRole("button").click();
  await expect(box).toBeFocused();
  expect(await marked()).toBe(ANSWER.split("\n")[4]);
  // The same for text that is no JSON at all: the line the comma is missing before.
  const broken = ANSWER.replace('one"},', 'one"}');
  await box.fill(broken);
  await expect(problems).toContainText(line(4));
  await expect(problems).toContainText(text("ui.ai.json.comma"));
  await problems.getByRole("button").click();
  expect(await marked()).toBe(broken.split("\n")[3]);
  await box.fill("Here are the dates you asked for.");
  await expect(problems).toContainText(text("ui.ai.json.none"));
});

test("a pasted answer stays over a reload, another page and a closed drawer until it is saved",
  async ({ page, text }) => {
  await page.goto("/analysis/events");
  await openPaste(page, text);
  await answer(page, text).fill(ANSWER);
  await page.reload();
  await expect(answer(page, text)).toHaveValue(ANSWER);
  await page.goto("/insiders");
  await page.goto(`/analysis/events?a=${sample.event_dates}`);
  const drawer = await editConditions(page);
  await expect(answer(page, text)).toHaveValue(ANSWER);
  const right = ANSWER.replace("10 January", "2024-02-10");
  await answer(page, text).fill(right);
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);
  await editConditions(page);
  await expect(answer(page, text)).toHaveValue(right);
  // The earnings page keeps its own.
  await page.goto("/analysis/earnings");
  await openPaste(page, text);
  await expect(answer(page, text)).toHaveValue("");
  await page.goto("/analysis/events");
  const save = page.getByRole("button", { name: text("ui.events.paste.save_analyze"), exact: true });
  await expect(save).toBeEnabled();
  await save.click();
  await expect(page).toHaveURL(/[?&]a=/);
  await page.reload();
  await editConditions(page);
  await openPaste(page, text);
  await expect(answer(page, text)).toHaveValue("");
});

test("an edited prompt template is still there after a reload", async ({ page, text }) => {
  await page.goto("/analysis/events");
  const open = page.getByRole("button", { name: text("ui.ai.prompt.view_edit"), exact: true });
  const reach = () => open.click();
  await reach();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: text("ui.ai.prompt.edit"), exact: true }).click();
  const box = dialog.getByLabel(text("ui.ai.prompt.edit"), { exact: true });
  await box.fill("A prompt of my own");
  await expect(dialog.getByText(text("ui.ai.prompt.unsaved"))).toBeVisible();
  await page.reload();
  await reach();
  await expect(box).toHaveValue("A prompt of my own");
  // Cancel drops it; the template was never changed.
  await dialog.getByRole("button", { name: text("ui.cancel"), exact: true }).click();
  await expect(dialog.getByLabel(text("ui.ai.prompt.filled"))).not.toHaveValue("A prompt of my own");
  await page.reload();
  await reach();
  await expect(box).toHaveCount(0);
});
