import { test, expect, translated } from "./fixtures";
import { tradeList } from "./stock-page";

// RORG's old issuer (CIK 160) filed its trade before the company was reorganized under
// CIK 170; the new issuer has no filings of its own.
const OLD = "0000000160";
const NEW = "0000000170";

test("the old issuer's page opens the successor's, which marks the predecessor's filing", async ({ page, text }) => {
  await page.goto("/insiders");
  await page.goto(`/companies/${OLD}?tab=insider&range=10t`);
  await expect(page).toHaveURL(new RegExp(`/companies/${NEW}\\?tab=insider&range=10t$`));
  // One code in the header (the predecessor's), beside the successor's name.
  await expect(page.locator("main [data-stock-code]")).toHaveText(["RORG"]);
  await expect(page.locator("main").getByText("SYNTHETIC Reorganized Holdings").first()).toBeVisible();
  const table = tradeList(page);
  const mark = table.locator("[data-predecessor]").first();
  await expect(mark).toHaveText(text("ui.trades.predecessor"));
  await expect(mark).toHaveAttribute("title", /CIK 160/);
  // The old page's entry was replaced: back returns to the page before it.
  await page.goBack();
  await expect(page).toHaveURL(/\/insiders$/);
});

test("a search for the historical code opens the successor and says so", async ({ page, text }) => {
  await page.goto("/insiders?q=RORG");
  const historical = text("ui.lookup.historical").replace("{{name}}", "SYNTHETIC Reorganized Holdings");
  // Both issuers are found by the code and both open the successor; only the old one says so.
  const results = page.locator(`a[href="/companies/${NEW}"]`).filter({ hasText: "RORG" });
  await expect(results).toHaveCount(2);
  await expect(results.filter({ hasText: historical })).toHaveCount(1);
  await expect(page.locator(`a[href="/companies/${OLD}"]`)).toHaveCount(0);
  await results.filter({ hasText: historical }).click();
  await expect(page).toHaveURL(new RegExp(`/companies/${NEW}`));
});

test("the predecessor filing mark and the historical code note fit on one line", async ({ page, text }) => {
  await page.goto(`/companies/${NEW}?tab=insider&range=10t`);
  const mark = page.locator("[data-predecessor]").first();
  await expect(mark).toHaveText(text("ui.trades.predecessor"));
  const box = await mark.boundingBox();
  expect(box!.height).toBeLessThan(24);
  await translated(page);

  await page.goto("/insiders?q=RORG");
  const note = page.getByText(text("ui.lookup.historical").replace("{{name}}", "SYNTHETIC Reorganized Holdings"));
  await expect(note).toBeVisible();
  // The note is clipped to its column, never wrapped onto a second line.
  const line = await note.evaluate(element => [element.scrollHeight, parseFloat(getComputedStyle(element).lineHeight)]);
  expect(line[0]).toBeLessThanOrEqual(line[1] * 1.5);
  await translated(page);
});
