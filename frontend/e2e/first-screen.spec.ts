import { test, expect, homeRows } from "./fixtures";

for (const item of [
  { page: "/", primary: "/api/v1/feed" },
  { page: "/insiders/latest", primary: "/api/v1/feed" },
  { page: "/insiders", primary: "/api/v1/insider/overview" },
]) {
  test(`${item.page}: auxiliary reads wait for primary data and the visible board`,
    async ({ page }) => {
    const auxiliary: string[] = [];
    let releasePage = () => {};
    let releaseBoard = () => {};
    const heldPage = new Promise<void>((resolve) => { releasePage = resolve; });
    const heldBoard = new Promise<void>((resolve) => { releaseBoard = resolve; });
    let primaryHeld = false;
    let boardHeld = false;
    await page.route((url) => url.pathname === item.primary, async (route) => {
      primaryHeld = true;
      await heldPage;
      await route.continue();
    });
    await page.route("**/api/v1/watchlist/board", async (route) => {
      boardHeld = true;
      await heldBoard;
      await route.continue();
    });
    page.on("request", (request) => {
      const path = new URL(request.url()).pathname;
      if (path === "/api/v1/system/health" || path.endsWith("/watchlist-signals"))
        auxiliary.push(path);
    });
    try {
      await page.goto(item.page);
      await expect.poll(() => primaryHeld && boardHeld).toBe(true);
      expect(auxiliary).toEqual([]);
      releasePage();
      if (item.page === "/") await homeRows(page);
      else await expect(page.locator("main [data-row-id]").first()).toBeVisible();
      expect(auxiliary).toEqual([]);
      releaseBoard();
      await expect(page.locator("[data-watch-row]").first()).toBeVisible();
      await expect.poll(() => auxiliary.includes("/api/v1/system/health")).toBe(true);
    } finally {
      releasePage();
      releaseBoard();
    }
  });
}

test("a narrow home page does not wait for a hidden board", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  let health = 0;
  page.on("request", (request) => {
    if (new URL(request.url()).pathname === "/api/v1/system/health") health += 1;
  });
  await page.goto("/");
  await homeRows(page);
  await expect.poll(() => health).toBe(1);
});

test("a failed primary read still releases the health check",
  async ({ page, expectedApiFailures }) => {
  expectedApiFailures.push({ path: "/api/v1/feed", status: 503 });
  let health = 0;
  await page.route("**/api/v1/feed?**", (route) => route.fulfill({ status: 503,
    json: { detail: { code: "http.database_timeout", params: {} } } }));
  page.on("request", (request) => {
    if (new URL(request.url()).pathname === "/api/v1/system/health") health += 1;
  });
  await page.goto("/");
  await expect.poll(() => health).toBe(1);
});

test("on any other page the shell's own reads wait for the page's first ones", async ({ page }) => {
  const shell: string[] = [];
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  // TEST is unwatched. Opening a watched company writes a seen mark and invalidates batches.
  let company = false;
  await page.route(/\/api\/v1\/companies\/0000000125\?/, async (route) => {
    company = true;
    await held;
    await route.continue();
  });
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (["/api/v1/system/health", "/api/v1/batches"].includes(url.pathname)
      || url.pathname.endsWith("/watchlist-signals")) shell.push(url.pathname);
  });
  try {
    await page.goto("/companies/0000000125");
    await expect.poll(() => company).toBe(true);
    expect(shell).toEqual([]);
    release();
    await expect(page.locator("main canvas:visible").first()).toBeVisible();
    await expect.poll(() => shell.includes("/api/v1/batches")
      && shell.includes("/api/v1/system/health")).toBe(true);
    // The ask as the page opens started nothing, so the tasks are not read a second time.
    await page.waitForLoadState("networkidle");
    expect(shell.filter((path) => path === "/api/v1/batches")).toHaveLength(1);
  } finally {
    release();
  }
});

test("the insiders' topic reads the candles once", async ({ page }) => {
  let candles = 0;
  page.on("request", (request) => {
    if (new URL(request.url()).pathname === "/api/v1/insider/bars") candles += 1;
  });
  await page.goto("/companies/0000000123?tab=insider");
  await expect(page.locator("#chart canvas:visible").first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  expect(candles).toBe(1);
});
