import type { Page, Route } from "@playwright/test";
import { test, expect, sample } from "./fixtures";

const panel = (page: Page, title: string) => page.getByRole("region", { name: title, exact: true });

/** The page's own switch of kinds; the saved view has one more, of the kinds alone. */
const kinds = (page: Page, text: (key: string) => string) => page.getByRole("radiogroup", { name: text("ui.supplement.kinds") });

/** Requests to ``pattern`` that wait for the test's own answer. */
async function held(page: Page, pattern: string, method = "POST") {
  const routes: Route[] = [];
  await page.route(pattern, (route) => {
    if (route.request().method() !== method) return route.fallback();
    routes.push(route);
  });
  return routes;
}

for (const kind of ["dividends", "index_dates"]) {
  test(`${kind}: a preview belongs to the text in the box`, async ({ page, text }) => {
    const checks = await held(page, `**/api/v1/supplements/${kind}/validate`);
    await page.goto(`/data/supplement${kind === "dividends" ? "" : "?kind=index_dates"}`);
    const paste = panel(page, text("ui.supplement.paste.title"));
    const box = paste.getByRole("textbox");
    const answer = kind === "dividends" ? sample.supplement_answer : sample.index_answer;
    await box.fill(answer);
    await paste.getByRole("button", { name: text("ui.supplement.paste.check") }).click();
    await expect.poll(() => checks.length).toBe(1);
    await box.fill(`${answer}\n`);
    await checks[0].continue();
    await expect(paste.getByRole("button", { name: text("ui.supplement.paste.check") })).toBeEnabled();
    await page.waitForTimeout(200);
    // The answer was about the text before the edit: nothing of it is shown, nor could be saved.
    await expect(page.locator("tbody tr[data-preview]")).toHaveCount(0);
  });
}

test("the pasted answer stays while another tab is open", async ({ page, text }) => {
  await page.goto("/data/supplement");
  const box = panel(page, text("ui.supplement.paste.title")).getByRole("textbox");
  await box.fill("an answer not checked yet");
  await kinds(page, text).getByRole("radio", { name: text("ui.supplement.kind_tab.saved"), exact: true }).click();
  await expect(box).toHaveCount(0);
  await kinds(page, text).getByRole("radio", { name: new RegExp(`^${text("ui.supplement.kind_tab.dividends")}`) }).click();
  await expect(box).toHaveValue("an answer not checked yet");
});

test("switching one kind on is not shown on the other", async ({ page, text }) => {
  // Answered here: the settings are shared with the other tests, which switch them meanwhile.
  const saves = await held(page, "**/api/v1/supplements/dividends/setting", "PUT");
  const kept = await (await page.request.get("/api/v1/supplements/index_dates/setting")).json();
  const other = { ...kept, used: true };
  await page.route("**/api/v1/supplements/index_dates/setting", (route) => route.fulfill({ json: other }));
  await page.goto("/data/supplement");
  const toggle = page.getByRole("switch");
  await expect(toggle).toBeEnabled();
  const own = await (await page.request.get("/api/v1/supplements/dividends/setting")).json();
  await toggle.click();
  await expect.poll(() => saves.length).toBe(1);
  const read = page.waitForResponse((response) =>
    new URL(response.url()).pathname === "/api/v1/supplements/index_dates/setting");
  await kinds(page, text).getByRole("radio", { name: new RegExp(`^${text("ui.supplement.kind_tab.index_dates")}`) }).click();
  await read;
  await page.waitForTimeout(200);
  await expect(toggle).toHaveAttribute("aria-checked", String(other.used));
  await saves[0].fulfill({ json: { ...own, used: !other.used } });
  await page.waitForTimeout(300);
  await expect(toggle).toHaveAttribute("aria-checked", String(other.used));
});

test("an answer pasted while the last one is being saved stays", async ({ page, text }) => {
  // Answered here: nothing is saved in the data the other tests share.
  const saves = await held(page, "**/api/v1/supplements/dividends/imports");
  await page.goto("/data/supplement");
  const paste = panel(page, text("ui.supplement.paste.title"));
  const box = paste.getByRole("textbox");
  await box.fill(sample.supplement_answer);
  await paste.getByRole("button", { name: text("ui.supplement.paste.check") }).click();
  const preview = panel(page, text("ui.supplement.preview.title"));
  await expect(preview.locator("tbody tr[data-preview='new']").first()).toBeVisible();
  await preview.getByRole("button").filter({ hasText: /\d/ }).last().click();
  await expect.poll(() => saves.length).toBe(1);
  await box.fill("the next answer");
  await saves[0].fulfill({ status: 201, json: { import_id: 1, saved: 2, replaced: 0, none: 0 } });
  await page.waitForTimeout(300);
  await expect(box).toHaveValue("the next answer");
});
