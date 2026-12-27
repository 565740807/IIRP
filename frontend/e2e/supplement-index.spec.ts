import path from "node:path";
import type { Locator, Page } from "@playwright/test";
import { test, expect, sample, output, translated } from "./fixtures";
import { problemsByWindow } from "./layout";

// The seed has five named index changes without an announcement day: DEMO (observed) and
// IDXB joining and IDXC leaving the S&P 500, IDXD joining and IDXE leaving the Nasdaq-100.
// sample.index_first saves IDXD and IDXE; sample.index_answer then previews every status.
// 720 more changes of past members BLK000-BLK359 (2016-2020) make the full list 725 long:
// fifteen prompt batches of 50 (see scripts/e2e_data.py).
const ALL = 725;
const NAMED = "/data/supplement?kind=index_dates&symbols=DEMO,IDXB,IDXC,IDXD,IDXE";
const fill = (template: string, values: Record<string, string | number>) =>
  Object.entries(values).reduce((text, [key, value]) => text.split(`{{${key}}}`).join(String(value)), template);

const rowOf = (scope: Locator) => scope.locator("[data-row-id]");
/** The change of one ticker in the list. */
const change = (scope: Locator, ticker: string) => rowOf(scope).filter({ has: scope.page().getByText(ticker, { exact: true }) });
/** Saved rows in one state. */
const inState = (scope: Locator, state: string) =>
  rowOf(scope).filter({ has: scope.page().locator(`[data-state='${state}']`) });

/** The page's own switch of kinds; the saved view has one more, of the kinds alone. */
const kinds = (page: Page, text: (key: string) => string) => page.getByRole("radiogroup", { name: text("ui.supplement.kinds") });

const panel = (page: Page, title: string) => page.getByRole("region", { name: title, exact: true });

test("the index dates flow from the changes to a saved and removed import", async ({ page, context, text }) => {
  test.setTimeout(90_000);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  page.on("dialog", (dialog) => void dialog.accept());

  await page.goto("/data/supplement");
  await kinds(page, text).getByRole("radio", { name: new RegExp(`^${text("ui.supplement.kind_tab.index_dates")}`) }).click();
  await expect(page).toHaveURL(/\/data\/supplement\?kind=index_dates$/);
  // The flow follows the five named changes, as a link with their codes lists them.
  await page.goto(NAMED);

  // ① Every change without a day is listed and ticked; the filters carry the server's counts.
  const list = panel(page, text("ui.supplement.index.title"));
  const rows = rowOf(list);
  await expect(rows).toHaveCount(5);
  for (const ticker of ["DEMO", "IDXB", "IDXC", "IDXD", "IDXE"])
    await expect(change(list, ticker).getByRole("checkbox")).toBeChecked();
  await expect(change(list, "DEMO")).toContainText(text("ui.supplement.index.date_kind.observed"));
  await expect(change(list, "IDXB")).toContainText(text("ui.supplement.index.date_kind.effective"));
  const filter = (status: string) => list.getByRole("button", { name: new RegExp(`^${text(`ui.supplement.index.status.${status}`)}`) });
  await expect(filter("missing").locator("span").last()).toHaveText("5");
  await expect(filter("filled").locator("span").last()).toHaveText("0");
  await expect(filter("filled")).toHaveAttribute("aria-pressed", "false");

  // The index, change and year narrow the list on the server and stay in the link.
  await list.getByRole("combobox", { name: text("ui.supplement.index.filter.index") }).selectOption("nasdaq100");
  await expect(rows).toHaveCount(2);
  await expect(page).toHaveURL(/index=nasdaq100/);
  await list.getByRole("combobox", { name: text("ui.supplement.index.filter.action") }).selectOption("remove");
  await expect(rows).toHaveCount(1);
  await expect(filter("missing").locator("span").last()).toHaveText("1");
  await list.getByRole("combobox", { name: text("ui.supplement.index.filter.year") }).selectOption("2024");
  await expect(rows).toHaveCount(0);
  await expect(list).toContainText(text("ui.supplement.index.empty"));
  await list.getByRole("combobox", { name: text("ui.supplement.index.filter.year") }).selectOption("");
  await expect(rows).toHaveCount(1);
  await list.getByRole("combobox", { name: text("ui.supplement.index.filter.index") }).selectOption("");
  await list.getByRole("combobox", { name: text("ui.supplement.index.filter.action") }).selectOption("");
  await expect(rows).toHaveCount(5);

  // ② The server fills the prompt with the ticked changes and counts them.
  const prompt = panel(page, text("ui.supplement.prompt.title"));
  const chosen = prompt.locator("[data-prompt-chosen]");
  await expect(chosen).toHaveText(fill(text("ui.supplement.index.prompt.chosen_other"), { count: 5, symbols: 5 }));
  await expect(prompt.locator("[data-filled-prompt]")).toContainText("ticker=DEMO (SYNTHETIC DEMO)");
  await change(list, "IDXC").getByRole("checkbox").uncheck();
  await expect(chosen).toHaveText(fill(text("ui.supplement.index.prompt.chosen_other"), { count: 4, symbols: 4 }));
  await expect(prompt.locator("[data-filled-prompt]")).not.toContainText("ticker=IDXC");
  await prompt.getByRole("button", { name: text("ui.ai.prompt.copy") }).click();
  await expect(prompt.getByRole("button", { name: text("ui.ai.prompt.copied") })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain("action=remove, ticker=IDXE");

  // A saved template is the kind's own; restoring brings the default back.
  await prompt.getByRole("button", { name: text("ui.ai.prompt.view_edit") }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: text("ui.ai.prompt.edit"), exact: true }).click();
  await expect(dialog).toContainText(text("ui.supplement.index.prompt.dialog"));
  await dialog.getByRole("textbox").fill("SYNTHETIC INDEX TEMPLATE\n{{gaps}}");
  await dialog.getByRole("button", { name: text("ui.ai.prompt.save") }).click();
  await expect(dialog.getByRole("button", { name: text("ui.ai.prompt.edit"), exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(prompt.locator("[data-filled-prompt]")).toContainText("SYNTHETIC INDEX TEMPLATE");
  await prompt.getByRole("button", { name: text("ui.ai.prompt.view_edit") }).click();
  await dialog.getByRole("button", { name: text("ui.ai.prompt.edit"), exact: true }).click();
  await dialog.getByRole("button", { name: text("ui.ai.prompt.reset") }).click();
  await expect(dialog.getByRole("textbox")).not.toHaveValue(/SYNTHETIC INDEX TEMPLATE/);
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(prompt.locator("[data-filled-prompt]")).not.toContainText("SYNTHETIC INDEX TEMPLATE");

  // ③ → ④ A first answer saves two days; the second previews every status.
  const paste = panel(page, text("ui.supplement.paste.title"));
  const preview = panel(page, text("ui.supplement.preview.title"));
  await paste.getByRole("textbox").fill(sample.index_first);
  await paste.getByRole("button", { name: text("ui.supplement.paste.check") }).click();
  await preview.getByRole("button", { name: fill(text("ui.supplement.index.save_other"), { count: 2, replaced: 0 }) }).click();
  await expect(preview.getByRole("status")).toHaveText(fill(text("ui.supplement.index.saved_other"), { count: 2, replaced: 0 }));
  await expect(filter("filled").locator("span").last()).toHaveText("2");
  await expect(rows).toHaveCount(3);

  await paste.getByRole("textbox").fill(sample.index_answer);
  await paste.getByRole("button", { name: text("ui.supplement.paste.check") }).click();
  const tag = (status: string) => status === "same" ? text("ui.supplement.index.same") : text(`ui.supplement.preview.${status}`);
  for (const [status, count] of [["new", 2], ["same", 1], ["conflict", 1], ["rejected", 1]] as const) {
    await expect(preview.locator("[data-preview-counts]")).toContainText(`${tag(status)}${count}`);
    await expect(preview.locator(`tbody tr[data-preview='${status}']`)).toHaveCount(count);
  }
  const uncertain = preview.locator("tbody tr[data-uncertain]");
  await expect(uncertain).toHaveCount(1);
  await expect(uncertain).toContainText("DEMO");
  await expect(preview.locator("tbody tr[data-preview='conflict']")).toContainText("2023-12-08");
  await expect(preview.locator("tbody tr[data-preview='rejected']")).toContainText("NOPE");
  await preview.getByRole("button", { name: fill(text("ui.supplement.index.save_other"), { count: 3, replaced: 1 }) }).click();
  await expect(preview.getByRole("status")).toHaveText(fill(text("ui.supplement.index.saved_other"), { count: 3, replaced: 1 }));
  await expect(rows).toHaveCount(1);
  await expect(filter("filled").locator("span").last()).toHaveText("4");
  await filter("filled").click();
  await expect(change(list, "IDXE")).toContainText("2023-12-11");

  // The saved view of this kind: two imports, each row turned off or deleted.
  await kinds(page, text).getByRole("radio", { name: text("ui.supplement.kind_tab.saved") }).click();
  await expect(page).toHaveURL(/kind=index_dates.*view=saved|view=saved.*kind=index_dates/);
  await expect(page.getByRole("radiogroup", { name: text("ui.supplement.saved.kind") }).getByRole("radio", { checked: true }))
    .toHaveText(text("ui.supplement.kind_tab.index_dates"));
  const imports = panel(page, text("ui.supplement.saved.imports"));
  await expect(imports.locator("li[data-import]")).toHaveCount(2);
  // Both imports may carry the same time under the fixed clock: find each by what it holds.
  for (const held of [3, 1])
    await expect(imports.locator("li[data-import]", { hasText: fill(text("ui.supplement.index.import_rows"), { rows: held }) })).toHaveCount(1);
  const saved = panel(page, text("ui.supplement.index.rows"));
  await expect(inState(saved, "used")).toHaveCount(4);
  await rowOf(saved).first().getByRole("button", { name: text("ui.supplement.saved.turn_off") }).click();
  await expect(inState(saved, "disabled")).toHaveCount(1);
  await inState(saved, "used").first().getByRole("button", { name: text("ui.supplement.saved.delete_row") }).click();
  await expect(rowOf(saved)).toHaveCount(3);
  await inState(saved, "disabled").getByRole("button", { name: text("ui.supplement.saved.turn_on") }).click();
  await expect(inState(saved, "used")).toHaveCount(3);

  for (const remaining of [1, 0]) {
    await imports.locator("li[data-import]").first().getByRole("button", { name: text("ui.supplement.saved.delete_import") }).click();
    const confirm = page.getByRole("dialog");
    await expect(confirm).toContainText(text("ui.supplement.saved.delete_title"));
    await confirm.getByRole("button", { name: text("ui.supplement.saved.delete_confirm") }).click();
    await expect(imports.locator("li[data-import]")).toHaveCount(remaining);
  }
  await expect(saved).toContainText(text("ui.supplement.saved.no_rows"));
  await expect(imports).toContainText(text("ui.supplement.saved.no_imports"));

  // The switch is the kind's own and saved on the server.
  await expect(page.getByRole("switch", { name: text("ui.supplement.index.use") })).toBeVisible();
  const toggle = page.getByRole("switch");
  await expect(toggle).toHaveAttribute("aria-checked", "true");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  expect((await (await page.request.get("/api/v1/supplements/index_dates/setting")).json()).used).toBe(false);
  await page.reload();
  await expect(page.getByRole("switch")).toHaveAttribute("aria-checked", "false");
  await page.getByRole("switch").click();
  await expect(page.getByRole("switch")).toHaveAttribute("aria-checked", "true");

  // The dividends saved view and tab still open as before.
  await page.getByRole("radiogroup", { name: text("ui.supplement.saved.kind") })
    .getByRole("radio", { name: text("ui.supplement.kind_tab.dividends") }).click();
  await expect(panel(page, text("ui.supplement.saved.rows"))).toBeVisible();
  await kinds(page, text).getByRole("radio", { name: new RegExp(`^${text("ui.supplement.kind_tab.dividends")}`) }).click();
  await expect(page).toHaveURL(/\/data\/supplement\?symbols=[^&]+$/);
  await expect(panel(page, text("ui.supplement.gaps.title"))).toBeVisible();

  await page.goto("/data/supplement?kind=index_dates");
  await expect(filter("missing").locator("span").last()).toHaveText(String(ALL));
});

test("a long change list fills its prompt in batches with small requests", async ({ page, text }) => {
  // Every filled prompt request, with its body size: it names filters and flips, not the ticked ids.
  const filled: { kind: string; size: number; status: number; body: Record<string, unknown> }[] = [];
  const large: string[] = [];
  page.on("response", (response) => {
    if (response.status() === 413) large.push(response.url());
    const kind = /\/supplements\/(\w+)\/prompt\/filled$/.exec(response.url())?.[1];
    if (kind) {
      const sent = response.request().postData() ?? "";
      filled.push({ kind, size: Buffer.byteLength(sent), status: response.status(), body: JSON.parse(sent) });
    }
  });
  const prompt = panel(page, text("ui.supplement.prompt.title"));
  const label = prompt.locator("[data-batch]");
  const shows = (batch: number, batches: number) => expect(label).toHaveText(fill(text("ui.ai.prompt.batch"), { batch, batches }));
  const chosen = (count: number, symbols: number) =>
    expect(prompt.locator("[data-prompt-chosen]")).toHaveText(fill(text(`ui.supplement.index.prompt.chosen_${count === 1 ? "one" : "other"}`), { count, symbols }));
  const filledText = prompt.locator("[data-filled-prompt]");
  const previous = prompt.getByRole("button", { name: text("ui.ai.prompt.previous") });
  const next = prompt.getByRole("button", { name: text("ui.ai.prompt.next") });

  // Opened as it is: every change without a day is ticked, the prompt names the first 50.
  await page.goto("/data/supplement?kind=index_dates");
  await shows(1, 15);
  await chosen(50, 50);
  await expect(filledText).toContainText("ticker=DEMO (SYNTHETIC DEMO)");
  await expect(filledText).toContainText("action=remove, ticker=BLK359:");
  await expect(prompt.locator("[data-batch]")).toHaveAttribute("title", /\b50\b/);
  await expect(previous).toBeDisabled();
  await next.click();
  await shows(2, 15);
  await expect(filledText).not.toContainText("ticker=DEMO");
  await expect(filledText).toContainText("ticker=BLK");
  await previous.click();
  await shows(1, 15);
  await expect(filledText).toContainText("ticker=DEMO");
  await next.click();
  await shows(2, 15);
  // Another tick is another choice: its batches start again from the first.
  const list = panel(page, text("ui.supplement.index.title"));
  await list.locator("[data-row-id$=':remove']").filter({ has: page.getByText("BLK359", { exact: true }) }).getByRole("checkbox").uncheck();
  await shows(1, 15);
  await expect(filledText).toContainText("ticker=DEMO");
  await expect(filledText).not.toContainText("action=remove, ticker=BLK359:");

  // Links narrowed by index, change, year or codes fill their own batches.
  await page.goto("/data/supplement?kind=index_dates&index=sp500&action=add");
  await shows(1, 4);
  await expect(filledText).toContainText("action=add");
  await expect(filledText).not.toContainText("action=remove");
  await expect(filledText).not.toContainText("index=nasdaq100");
  await page.goto("/data/supplement?kind=index_dates&index=sp500&year=2017");
  await shows(1, 2);
  await next.click();
  await shows(2, 2);
  await expect(next).toBeDisabled();
  await page.goto("/data/supplement?kind=index_dates&symbols=BLK001,BLK002");
  await chosen(4, 2);
  await expect(filledText).toContainText("ticker=BLK001");
  await expect(prompt.locator("[data-batch]")).toHaveCount(0);

  // The dividends tab asks the same way; supplement.spec.ts checks it, as the flow there saves
  // and removes dividends in another worker while this file runs.
  expect(large).toEqual([]);
  expect(filled.every((request) => request.status === 200)).toBe(true);
  expect(new Set(filled.map((request) => request.kind))).toEqual(new Set(["index_dates"]));
  for (const request of filled) {
    expect(request.size).toBeLessThan(1024);
    expect(request.body).not.toHaveProperty("gaps");
  }
  // Only the one unticked change was sent as an id.
  expect(Math.max(...filled.map((request) => (request.body.flipped as string[]).length))).toBe(1);
});

/** Saved rows shown without writing any: the layout check runs beside the flow above. */
async function savedFixture(page: Page) {
  const row = (id: string, state: string, uncertain = false) => ({
    id, import_id: "synthetic-import", index_name: "sp500", ticker: "IDXB", action: "add",
    membership_id: "synthetic", list_date: "2024-03-18", list_date_kind: "effective",
    announced_on: "2024-03-01", announced_session: "post", effective_on: "2024-03-18",
    source: "SYNTHETIC index provider", url: "https://example.com/idxb", uncertain,
    note: uncertain ? "SYNTHETIC session" : null, enabled: state !== "disabled", created_at: sample.clock, state,
  });
  await page.route("**/api/v1/supplements/index_dates/rows", (route) => route.fulfill({ json: {
    used: true, counts: { used: 2, no_change: 1, disabled: 1 },
    rows: [row("a", "used"), row("b", "used", true), row("c", "no_change"), row("d", "disabled")],
  } }));
  await page.route("**/api/v1/supplements/index_dates/imports", (route) => route.fulfill({ json: [{
    id: "synthetic-import", kind: "index_dates", language: "zh", created_at: sample.clock,
    counts: { new: 4, same: 1, conflict: 1, rejected: 1 }, rows: { index_announcement: 4 },
  }] }));
}

test("the index dates steps and what is saved fit every window", async ({ page, text }, info) => {
  test.setTimeout(120_000);
  await page.goto("/data/supplement?kind=index_dates");
  const list = panel(page, text("ui.supplement.index.title"));
  // Every status is shown: the flow test may be saving these changes at the same time.
  const filled = list.locator("[data-status-filter=filled]");
  await filled.click();
  await expect(filled).toHaveAttribute("aria-pressed", "true");
  await expect(list.getByRole("grid")).toHaveAttribute("aria-rowcount", String(ALL + 1));
  const paste = panel(page, text("ui.supplement.paste.title"));
  await paste.getByRole("textbox").fill(sample.index_answer);
  await paste.getByRole("button", { name: text("ui.supplement.paste.check") }).click();
  await expect(panel(page, text("ui.supplement.preview.title")).locator("tbody tr")).toHaveCount(5);
  await translated(page);
  expect(await problemsByWindow(page)).toEqual({});
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.screenshot({ path: path.join(output, `supplement-index-${info.project.name}.png`), fullPage: true });

  await savedFixture(page);
  await kinds(page, text).getByRole("radio", { name: text("ui.supplement.kind_tab.saved") }).click();
  await expect(rowOf(panel(page, text("ui.supplement.index.rows")))).toHaveCount(4);
  await translated(page);
  expect(await problemsByWindow(page)).toEqual({});
});
