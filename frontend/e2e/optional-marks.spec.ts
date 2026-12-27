import fs from "node:fs";
import { test, expect, homeRows } from "./fixtures";

const root = new URL("../src/features/", import.meta.url);
const installed = fs.existsSync(root) && fs.readdirSync(root).some(name =>
  fs.existsSync(new URL(`${name}/index.tsx`, root)));

test("without optional modules the rail makes no mark reads and shows no current badge",
  async ({ page }) => {
  test.skip(installed, "Runs against the public snapshot, with optional modules removed");
  const reads: string[] = [];
  page.on("request", request => {
    if (/\/api\/v1\/[^/]+\/marks\b/.test(request.url())) reads.push(request.url());
  });
  await page.goto("/");
  await homeRows(page);
  await expect(page.locator("[data-watchlist-rail] [data-watch-row]").first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  expect(reads).toEqual([]);
  await expect(page.locator("[data-watch-mark=current]")).toHaveCount(0);
});
