import { test, expect } from "./fixtures";

// The Settings & data page's list: a read that fails is not "no tasks", and a page not yet read is
// not turned again.

const DOWN = "The database is down";  // ui-text-ok: synthetic server answer

test.describe("tasks that cannot be read", () => {
  test.use({ expectedApiFailures: [{ path: "/api/v1/batches", status: 503 }] });
  test("the task list says why instead of no tasks", async ({ page, text }) => {
    await page.route(/\/api\/v1\/batches\?/, (route) => route.fulfill({ status: 503, json: { detail: DOWN } }));
    await page.goto("/data?category=history");
    await expect(page.getByText(DOWN).first()).toBeVisible();
    await expect(page.getByText(text("ui.data.empty.history"))).toHaveCount(0);
  });
});

// The last page read can still be in flight when the navigation buttons change.
test.describe(() => {
  test.use({ routeTeardown: "ignoreErrors" });

  test("older tasks are asked for once a page", async ({ page, text }) => {
    let release = () => {};
    const held = new Promise<void>((resolve) => { release = resolve; });
    await page.route(/\/api\/v1\/batches\?/, async (route) => {
      const cursor = new URL(route.request().url()).searchParams.get("cursor");
      if (cursor) await held;
      const response = await route.fetch({ url: route.request().url().replace(/cursor=[^&]*/, "cursor=") });
      const body = await response.json();
      if (page.isClosed()) return;
      return route.fulfill({ response, json: { ...body, next_cursor: cursor ? null : "p2" } });
    });
    await page.goto("/data?category=all");
    const older = page.getByRole("button", { name: text("ui.data.older"), exact: true });
    await older.click();
    await expect(older).toBeDisabled();
    release();
    await page.getByRole("button", { name: text("ui.data.newer"), exact: true }).click();
    await expect(page.getByRole("button", { name: text("ui.data.newer"), exact: true })).toBeDisabled();
  });
});
