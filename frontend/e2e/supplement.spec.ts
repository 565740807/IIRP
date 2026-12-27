import path from "node:path";
import type { Locator, Page } from "@playwright/test";
import { test, expect, sample, output, translated } from "./fixtures";
import { problemsByWindow } from "./layout";

// The seed has two synthetic codes with one gap each: DIVA likely missing two payments,
// DIVB maybe paused for three. sample.supplement_answer fills them (see scripts/e2e_data.py).
const fill = (template: string, values: Record<string, string | number>) =>
  Object.entries(values).reduce((text, [key, value]) => text.split(`{{${key}}}`).join(String(value)), template);

/** A row of the page's lists, by how its id begins. */
const rowOf = (scope: Locator, id = "") => scope.locator(`[data-row-id${id && `^='${id}'`}]`);
/** Saved rows in one state. */
const inState = (scope: Locator, state: string) =>
  rowOf(scope).filter({ has: scope.page().locator(`[data-state='${state}']`) });

/** The page's own switch of kinds; the saved view has one more, of the kinds alone. */
const kinds = (page: Page, text: (key: string) => string) => page.getByRole("radiogroup", { name: text("ui.supplement.kinds") });

const panel = (page: Page, title: string) => page.getByRole("region", { name: title, exact: true });

test("the supplement flow from the gaps to a saved and removed import", async ({ page, context, text }) => {
  test.setTimeout(60_000);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  page.on("dialog", (dialog) => void dialog.accept());

  await page.goto("/data");
  await page.locator("[data-subject=supplement]").click();
  await expect(page).toHaveURL(/\/data\/supplement$/);
  await expect(page.locator("[data-subject=supplement]")).toHaveAttribute("aria-current", "page");

  // ① Only the likely missing gap is ticked; the filters carry the server's counts.
  const gaps = panel(page, text("ui.supplement.gaps.title"));
  const diva = rowOf(gaps, "DIVA:");
  const divb = rowOf(gaps, "DIVB:");
  await expect(diva.getByRole("checkbox")).toBeChecked();
  await expect(divb.getByRole("checkbox")).not.toBeChecked();
  await expect(diva).toContainText(text("ui.supplement.gap.suspected_missing"));
  await expect(divb).toContainText(text("ui.supplement.gap.possible_suspension"));
  const filter = (status: string) => gaps.getByRole("button", { name: new RegExp(`^${text(`ui.supplement.gap.${status}`)}`) });
  await expect(filter("supplemented")).toHaveAttribute("aria-pressed", "false");
  await expect(filter("supplemented")).toContainText("0");

  // ② The server fills the prompt and counts what is chosen.
  const prompt = panel(page, text("ui.supplement.prompt.title"));
  const chosen = prompt.locator("[data-prompt-chosen]");
  await expect(chosen).toHaveText(fill(text("ui.supplement.prompt.chosen_one"), { count: 1, missing: 2 }));
  await expect(prompt.locator("[data-filled-prompt]")).toContainText("DIVA (SYNTHETIC DIVA)");
  await divb.getByRole("checkbox").check();
  await expect(chosen).toHaveText(fill(text("ui.supplement.prompt.chosen_other"), { count: 2, missing: 5 }));
  await filter("possible_suspension").click();
  await expect(divb).toHaveCount(0);
  await expect(chosen).toHaveText(fill(text("ui.supplement.prompt.chosen_one"), { count: 1, missing: 2 }));
  await filter("possible_suspension").click();
  await divb.getByRole("checkbox").uncheck();
  await prompt.getByRole("button", { name: text("ui.ai.prompt.copy") }).click();
  await expect(prompt.getByRole("button", { name: text("ui.ai.prompt.copied") })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain("DIVA (SYNTHETIC DIVA)");

  // A saved template fills the same way; restoring brings the default back.
  await prompt.getByRole("button", { name: text("ui.ai.prompt.view_edit") }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: text("ui.ai.prompt.edit"), exact: true }).click();
  await dialog.getByRole("textbox").fill("SYNTHETIC TEMPLATE\n{{gaps}}");
  await dialog.getByRole("button", { name: text("ui.ai.prompt.save") }).click();
  await expect(dialog.getByRole("button", { name: text("ui.ai.prompt.edit"), exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(prompt.locator("[data-filled-prompt]")).toContainText("SYNTHETIC TEMPLATE");
  await prompt.getByRole("button", { name: text("ui.ai.prompt.view_edit") }).click();
  await dialog.getByRole("button", { name: text("ui.ai.prompt.edit"), exact: true }).click();
  await dialog.getByRole("button", { name: text("ui.ai.prompt.reset") }).click();
  await expect(dialog.getByRole("textbox")).not.toHaveValue(/SYNTHETIC TEMPLATE/);
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(prompt.locator("[data-filled-prompt]")).not.toContainText("SYNTHETIC TEMPLATE");
  await expect(prompt.locator("[data-filled-prompt]")).toContainText("DIVA (SYNTHETIC DIVA)");

  // ③ → ④ The pasted answer previews in the four statuses; nothing is saved yet.
  const paste = panel(page, text("ui.supplement.paste.title"));
  await paste.getByRole("textbox").fill(sample.supplement_answer);
  await paste.getByRole("button", { name: text("ui.supplement.paste.check") }).click();
  const preview = panel(page, text("ui.supplement.preview.title"));
  for (const [status, count] of [["new", 2], ["same", 1], ["conflict", 1], ["rejected", 1], ["none", 1]] as const) {
    await expect(preview.locator("[data-preview-counts]")).toContainText(`${text(`ui.supplement.preview.${status}`)}${count}`);
    await expect(preview.locator(`tbody tr[data-preview='${status}']`)).toHaveCount(count);
  }
  const uncertain = preview.locator("tbody tr[data-uncertain]");
  await expect(uncertain).toHaveCount(1);
  await expect(uncertain).toContainText(text("ui.supplement.preview.uncertain"));
  // Per share at the time, divided by the later 2:1 split: Yahoo's units.
  const added = preview.locator("tbody tr[data-preview='new']").first();
  await expect(added.locator("[data-column=amount]")).toHaveText("0.5");
  await expect(added.locator("[data-column=adjusted]")).toHaveText("0.25");
  await expect(preview.locator("tbody tr[data-preview='rejected']")).toContainText("NOPE");
  await expect(filter("supplemented")).toContainText("0");

  await preview.getByRole("button", { name: fill(text("ui.supplement.preview.save_other"), { count: 2 }) }).click();
  await expect(preview.getByRole("status")).toHaveText(
    fill(text("ui.supplement.preview.saved_other"), { count: 2, replaced: 0, none: 1 }));
  await expect(diva).toHaveCount(0);
  await expect(filter("supplemented")).toContainText("1");
  await expect(filter("confirmed_none")).toContainText("1");
  await filter("supplemented").click();
  await expect(diva).toContainText(text("ui.supplement.gap.supplemented"));

  // The saved view: the import, the confirmed range, each row turned off or deleted.
  await kinds(page, text).getByRole("radio", { name: text("ui.supplement.kind_tab.saved") }).click();
  await expect(page).toHaveURL(/view=saved/);
  const imports = panel(page, text("ui.supplement.saved.imports"));
  await expect(imports.locator("li[data-import]")).toHaveCount(1);
  await expect(imports).toContainText(fill(text("ui.supplement.saved.import_rows"), { rows: 2, none: 1 }));
  await expect(panel(page, text("ui.supplement.saved.confirmed_none")).locator("li[data-confirmed^='DIVB:']")).toHaveCount(1);
  const rows = panel(page, text("ui.supplement.saved.rows"));
  await expect(inState(rows, "used")).toHaveCount(2);
  await rowOf(rows).first().getByRole("button", { name: text("ui.supplement.saved.turn_off") }).click();
  await expect(inState(rows, "disabled")).toHaveCount(1);
  await expect(inState(rows, "disabled")).toContainText(text("ui.supplement.state.disabled"));
  await inState(rows, "used").getByRole("button", { name: text("ui.supplement.saved.delete_row") }).click();
  await expect(rowOf(rows)).toHaveCount(1);
  await rowOf(rows).getByRole("button", { name: text("ui.supplement.saved.turn_on") }).click();
  await expect(inState(rows, "used")).toHaveCount(1);

  await imports.getByRole("button", { name: text("ui.supplement.saved.delete_import") }).click();
  const confirm = page.getByRole("dialog");
  await expect(confirm).toContainText(text("ui.supplement.saved.delete_title"));
  await expect(confirm).toContainText(fill(text("ui.supplement.saved.delete_body"), { rows: 1, none: 1 }).split("{{time}}")[1]);
  await confirm.getByRole("button", { name: text("ui.supplement.saved.delete_confirm") }).click();
  await expect(rows).toContainText(text("ui.supplement.saved.no_rows"));
  await expect(imports).toContainText(text("ui.supplement.saved.no_imports"));

  // The switch is saved on the server; calculations then read Yahoo's dividends only.
  const use = page.getByRole("switch");
  await expect(use).toHaveAttribute("aria-checked", "true");
  await use.click();
  await expect(use).toHaveAttribute("aria-checked", "false");
  expect((await (await page.request.get("/api/v1/supplements/dividends/setting")).json()).used).toBe(false);
  await page.reload();
  await expect(page.getByRole("switch")).toHaveAttribute("aria-checked", "false");
  await page.getByRole("switch").click();
  await expect(page.getByRole("switch")).toHaveAttribute("aria-checked", "true");

  // Nothing is left of it: both gaps are open again.
  await page.goto("/data/supplement");
  await expect(filter("suspected_missing").locator("span").last()).toHaveText("1");
  await expect(filter("supplemented").locator("span").last()).toHaveText("0");
});

test("the dividends prompt is filled with small requests", async ({ page, text }) => {
  // Runs after the flow above in the same worker, so DIVA is ticked again. Like the index dates
  // tab, a request names filters and flips, not the ticked gaps.
  const filled: { size: number; status: number; body: Record<string, unknown> }[] = [];
  const large: string[] = [];
  page.on("response", (response) => {
    if (response.status() === 413) large.push(response.url());
    if (!response.url().endsWith("/supplements/dividends/prompt/filled")) return;
    const sent = response.request().postData() ?? "";
    filled.push({ size: Buffer.byteLength(sent), status: response.status(), body: JSON.parse(sent) });
  });
  await page.goto("/data/supplement");
  const prompt = panel(page, text("ui.supplement.prompt.title"));
  const chosen = prompt.locator("[data-prompt-chosen]");
  const filledText = prompt.locator("[data-filled-prompt]");
  const gaps = panel(page, text("ui.supplement.gaps.title"));
  await expect(filledText).toContainText("DIVA (SYNTHETIC DIVA)");
  // Both ticked is every gap; unticking DIVA then flips one from it.
  await rowOf(gaps, "DIVB:").getByRole("checkbox").check();
  await expect(chosen).toHaveText(fill(text("ui.supplement.prompt.chosen_other"), { count: 2, missing: 5 }));
  await expect(filledText).toContainText("DIVB (SYNTHETIC DIVB)");
  await rowOf(gaps, "DIVA:").getByRole("checkbox").uncheck();
  await expect(chosen).toHaveText(fill(text("ui.supplement.prompt.chosen_one"), { count: 1, missing: 3 }));
  await expect(filledText).not.toContainText("DIVA (SYNTHETIC DIVA)");

  expect(large).toEqual([]);
  expect(filled.length).toBeGreaterThanOrEqual(3);
  for (const request of filled) {
    expect(request.status).toBe(200);
    expect(request.size).toBeLessThan(1024);
    expect(request.body).not.toHaveProperty("gaps");
    expect((request.body.flipped as string[]).length).toBeLessThanOrEqual(1);
  }
  // Only the one gap unticked by hand was sent as an id.
  expect(filled.at(-1)?.body).toMatchObject({ base: "all", flipped: [expect.stringMatching(/^DIVA:/)] });
});

/** Saved rows shown without writing any: the layout check runs beside the flow above. */
async function savedFixture(page: Page) {
  const row = (id: string, state: string, uncertain = false) => ({
    id, import_id: "synthetic-import", symbol: "DIVA", ex_date: "2025-10-09", amount: 0.5,
    adjusted_amount: 0.25, currency: "USD", pay_date: "2025-11-14", kind: "regular",
    source: "SYNTHETIC investor relations", url: "https://example.com/diva", uncertain,
    note: uncertain ? "SYNTHETIC record date" : null, enabled: state !== "disabled",
    created_at: sample.clock, state,
  });
  await page.route("**/api/v1/supplements/dividends/rows", (route) => route.fulfill({ json: {
    used: true, counts: { used: 2, covered_by_yahoo: 1, disabled: 1 },
    rows: [row("a", "used"), row("b", "used", true), row("c", "covered_by_yahoo"), row("d", "disabled")],
  } }));
  await page.route("**/api/v1/supplements/dividends/imports", (route) => route.fulfill({ json: [{
    id: "synthetic-import", kind: "dividends", language: "zh", created_at: sample.clock,
    counts: { new: 4, same: 1, conflict: 1, rejected: 1, none: 0 },
    rows: { dividend_supplement: 4, supplement_none: 0 },
  }] }));
}

test("the dividends steps and what is saved fit every window", async ({ page, text }, info) => {
  test.setTimeout(120_000);
  await page.goto("/data/supplement");
  // Every status is shown: the flow test may be saving these gaps at the same time.
  const gaps = panel(page, text("ui.supplement.gaps.title"));
  for (const status of ["supplemented", "confirmed_none"]) await gaps.locator(`[data-status-filter=${status}]`).click();
  await expect(rowOf(gaps)).toHaveCount(2);
  const paste = panel(page, text("ui.supplement.paste.title"));
  await paste.getByRole("textbox").fill(sample.supplement_answer);
  await paste.getByRole("button", { name: text("ui.supplement.paste.check") }).click();
  await expect(panel(page, text("ui.supplement.preview.title")).locator("tbody tr").first()).toBeVisible();
  await translated(page);
  expect(await problemsByWindow(page)).toEqual({});
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.screenshot({ path: path.join(output, `supplement-${info.project.name}.png`), fullPage: true });

  await savedFixture(page);
  await kinds(page, text).getByRole("radio", { name: text("ui.supplement.kind_tab.saved") }).click();
  await expect(rowOf(panel(page, text("ui.supplement.saved.rows")))).toHaveCount(4);
  await translated(page);
  expect(await problemsByWindow(page)).toEqual({});
});

test("linked codes narrow the gap list until show all", async ({ page, text }) => {
  // Runs after the flow above in the same worker, so both gaps are open again.
  await page.goto("/data/supplement?symbols=diva,NOPE");
  const gaps = panel(page, text("ui.supplement.gaps.title"));
  const diva = rowOf(gaps, "DIVA:");
  const divb = rowOf(gaps, "DIVB:");
  const tag = gaps.locator("[data-symbol-filter]");
  await expect(tag).toContainText(fill(text("ui.supplement.gaps.by_symbols_other"), { codes: "DIVA, NOPE", count: 2 }));
  await expect(tag).toContainText(fill(text("ui.supplement.gaps.without_gaps_one"), { count: 1 }));
  await expect(diva.getByRole("checkbox")).toBeChecked();
  await expect(rowOf(gaps)).toHaveCount(1);
  // The filters count only the linked codes, as the server gives them.
  const filter = (status: string) => gaps.getByRole("button", { name: new RegExp(`^${text(`ui.supplement.gap.${status}`)}`) });
  for (const [status, count] of [["suspected_missing", 1], ["possible_suspension", 0], ["supplemented", 0], ["confirmed_none", 0]] as const)
    await expect(filter(status).locator("span").last()).toHaveText(String(count));
  await expect(filter("possible_suspension")).toHaveAttribute("aria-pressed", "true");
  const chosen = panel(page, text("ui.supplement.prompt.title")).locator("[data-prompt-chosen]");
  await expect(chosen).toHaveText(fill(text("ui.supplement.prompt.chosen_one"), { count: 1, missing: 2 }));

  await tag.getByRole("button", { name: text("ui.supplement.gaps.show_all") }).click();
  await expect(page).toHaveURL(/\/data\/supplement\??$/);
  await expect(tag).toHaveCount(0);
  await expect(divb).toHaveCount(1);
  await expect(divb.getByRole("checkbox")).not.toBeChecked();
  await expect(diva.getByRole("checkbox")).toBeChecked();
  await expect(filter("possible_suspension").locator("span").last()).toHaveText("1");

  await page.goBack();
  await expect(page).toHaveURL(/\?symbols=diva,NOPE$/);
  await expect(tag).toBeVisible();
  await expect(divb).toHaveCount(0);
  await expect(diva.getByRole("checkbox")).toBeChecked();
});

test("many linked codes are named by the first, all of them on hover", async ({ page, text }) => {
  await page.goto("/data/supplement?symbols=DIVA,DIVB,SYNTHA,SYNTHB,SYNTHC,SYNTHD,SYNTHE,SYNTHF");
  const tag = panel(page, text("ui.supplement.gaps.title")).locator("[data-symbol-filter]");
  await expect(tag).toContainText(fill(text("ui.supplement.gaps.without_gaps_other"), { count: 6 }));
  await expect(tag.locator("span[title]")).toHaveAttribute("title", /DIVA.+SYNTHF$/);
  await translated(page);
});
