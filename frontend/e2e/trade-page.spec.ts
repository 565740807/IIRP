import type { Page } from "@playwright/test";
import { test, expect, sample, translated } from "./fixtures";
import { problemsByWindow } from "./layout";

const PAGE = `/transactions/${sample.transaction}`;
const NOTE = "The price is a weighted average of several sales at prices from $20.10 to $21.05, inclusive.";

/** The sample trade by three joint filers, with a footnote and an amendment to decide on. */
async function crowded(page: Page) {
  await page.route(`**/api/v1/transactions/${sample.transaction}?*`, async route => {
    const response = await route.fetch();
    const body = await response.json();
    const row = body.data.transaction;
    row.owners = ["One", "Two", "Three"].map((name, index) => ({ ...row.owners[0], id: String(9001 + index).padStart(10, "0"),
      name: `Synthetic Family Partnership Number ${name}`, roles: ["Executive Vice President, General Counsel and Secretary"] }));
    row.footnotes = [{ id: "F1", text: NOTE }];
    row.amendments = [{ id: "synthetic", action: "UNCONFIRMED_ADD", original_event_id: null }];
    await route.fulfill({ response, json: body });
  });
}

for (const touch of [false, true]) {
  test.describe(touch ? "for fingers" : "with a mouse", () => {
    test.use({ hasTouch: touch, isMobile: touch });
    test(`a trade's page fits every window, ${touch ? "for fingers" : "with a mouse"}`, async ({ page, text }) => {
      await crowded(page);
      await page.goto(PAGE);
      await expect(page.locator("main canvas:visible").first()).toBeVisible();
      await expect(page.getByText(NOTE)).toBeVisible();
      await page.locator("[data-amendment]").getByRole("button", { name: text("ui.amendment.open") }).click();
      await expect(page.getByLabel(text("ui.amendment.evidence"))).toBeVisible();
      await translated(page);
      expect(await problemsByWindow(page, "main")).toEqual({});
    });
  });
}

test("the other rows of a filing are read when they are asked for", async ({ page, text }) => {
  const asked: URL[] = [];
  let accession = "";
  await page.route(/\/api\/v1\/companies\/\d{10}\?.*date_basis=accepted/, async route => {
    asked.push(new URL(route.request().url()));
    const response = await route.fetch();
    const body = await response.json();
    const [row] = (await (await page.request.get(`/api/v1/companies/0000000123?limit=5`)).json()).data.items;
    body.data.items = [{ ...row, id: "same", accession, code: "M" }, { ...row, id: "elsewhere", accession: "other" }];
    body.data.next_cursor = null;
    await route.fulfill({ response, json: body });
  });
  const read = page.waitForResponse(response => response.url().includes(`/transactions/${sample.transaction}?`));
  await page.goto(PAGE);
  accession = (await (await read).json()).data.transaction.accession;
  await expect(page.locator("[data-same-filing]")).toBeVisible();
  expect(asked).toEqual([]);
  await page.locator("[data-same-filing]").click();
  const rows = page.getByRole("table", { name: text("ui.detail.same_filing.title") }).locator("tbody tr");
  await expect(rows).toHaveCount(1);
  await expect(rows.locator("a")).toHaveAttribute("href", "/transactions/same");
  expect(asked[0].searchParams.get("start_date")).toBe(asked[0].searchParams.get("end_date"));
});
