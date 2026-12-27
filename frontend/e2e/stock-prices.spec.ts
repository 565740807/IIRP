import { expect, test } from "./fixtures";
import { problemsByWindow } from "./layout";

const PRICES = "/companies/0000000123?tab=market";

test("a stock's prices read another span and draw a line, beside the quote behind the price", async ({ page, text }) => {
  const starts: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname === "/api/v1/insider/bars") starts.push(url.searchParams.get("start_date")!);
  });
  await page.goto(PRICES);
  const view = page.getByTestId("stock-market");
  await expect(view.locator("canvas").first()).toBeVisible();
  await expect(view.locator("[data-market-since]")).toHaveCount(1);
  await expect(page.locator("#stock-quote")).toContainText(text("ui.entity.stock.quote.fetched"));
  const year = starts.at(-1)!;
  await view.getByRole("radio", { name: text("ui.entity.overview.span.5y") }).click();
  await expect.poll(() => starts.at(-1)! < year).toBe(true);
  await view.getByRole("radio", { name: text("ui.entity.stock.kind.line") }).click();
  await expect(view.locator("canvas").first()).toBeVisible();
});

test("a stock's prices hold together in every window", async ({ page }) => {
  await page.goto(PRICES);
  await expect(page.getByTestId("stock-market").locator("canvas").first()).toBeVisible();
  expect(await problemsByWindow(page, "[data-layout=study]")).toEqual({});
});
