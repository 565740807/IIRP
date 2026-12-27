import { test, expect } from "./fixtures";

/**
 * Two presses in tasks right after each other, as a double click on a busy page: the button is
 * disabled before the second is heard, without waiting for a timer.
 */
test("a second press right after the first sends nothing more", async ({ page, text }) => {
  let sent = 0;
  let answer = () => {};
  const answered = new Promise<void>((resolve) => { answer = resolve; });
  await page.route("**/api/v1/index-constituents/refresh", async (route) => {
    sent += 1;
    await answered;
    await route.fulfill({ json: await (await page.request.get("/api/v1/index-constituents")).json() });
  });
  await page.goto("/data?tab=automatic");
  const update = page.locator("#data-index-lists")
    .getByRole("button", { name: new RegExp(`${text("ui.index_lists.update_now")}|${text("ui.index_lists.updating")}`) });
  await expect(update).toBeEnabled();
  await update.evaluate((button: HTMLButtonElement) => new Promise<void>((done) => {
    const tasks = new MessageChannel();
    tasks.port1.onmessage = () => { button.click(); done(); };
    button.click();
    tasks.port2.postMessage(null);
  }));
  await expect(update).toBeDisabled();
  await expect.poll(() => sent).toBe(1);
  answer();
  await expect(update).toBeEnabled();
  expect(sent).toBe(1);
});
