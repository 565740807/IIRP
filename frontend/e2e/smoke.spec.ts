import {
  test, expect, sample, translated, homeRows, output, navLink, openSettings, pageTitle, everyPage,
  sectionTab, openData,
} from "./fixtures";
import { topicLink } from "./stock-page";
import path from "node:path";

// The full route and interaction suite runs in both languages and all three clocks.
test("top navigation pages and analysis tabs", async ({ page, text }) => {
  await page.goto("/");
  await homeRows(page);
  await translated(page);
  const links = await page.locator("[data-scroll-header] nav a").evaluateAll(nodes => nodes.map(node => ({
    href: node.getAttribute("href")!, label: (node as HTMLElement).innerText.trim(),
  })));
  for (const { href, label } of links) {
    await page.locator(`[data-scroll-header] nav a[href="${href}"]`).click();
    await expect.poll(() => new URL(page.url()).pathname).toBe(new URL(href, "http://localhost").pathname);
    // A section's page is headed by its section's name; home has its own.
    await expect(pageTitle(page)).toHaveText(href === "/" ? text("ui.home.title") : label);
    if (href === "/") await homeRows(page);
    else if (href === "/sectors" || href === "/insiders/latest") await expect(page.locator("main [data-list] [data-row-id]").first()).toBeVisible();
    else if (href === "/insiders")
      await expect(page.locator("main table:visible").first()).toBeVisible();
    else if (href.startsWith("/analysis"))
      await expect(page.locator("main input").first()).toBeVisible();
    await translated(page);
  }
  await openData(page);
  await expect(pageTitle(page)).toHaveText(text("ui.page.data"));
  await page.locator("[data-subject=tasks]").click();
  await page.locator("#data-tasks").getByRole("radio", { name: text("ui.data.category.history"), exact: true }).click();
  await expect(page.locator("#data-tasks").getByRole("grid")).toBeVisible();
  await translated(page);
  await page.goto("/analysis/calendar");
  for (const kind of ["monthly", "interval", "earnings", "events"]) {
    await sectionTab(page, kind).click();
    await expect(page).toHaveURL(new RegExp(`/analysis/${kind}`));
    await expect(sectionTab(page, kind)).toHaveAttribute("aria-current", "page");
    await expect(pageTitle(page)).toHaveText(text("ui.nav.research"));
    await expect(page.locator("main input:visible, main textarea:visible").first()).toBeVisible();
    await translated(page);
  }
});

test("every page and page tab shows text, not message keys", async ({ page }) => {
  test.setTimeout(60_000);
  const hrefs = await everyPage(page);
  test.setTimeout(60_000 + hrefs.length * 8_000);
  // Labels a tab borrows from another page's dictionary appear only once its data has loaded.
  const loaded = async () => {
    await expect(page.locator("main [data-slot=skeleton]:visible")).toHaveCount(0);
    await translated(page);
  };
  for (const href of hrefs) {
    await page.goto(href);
    await expect(page.locator("main").first()).toBeVisible();
    await loaded();
    // The Insider overview's lists are choices of one switch rather than tabs.
    const tabs = page.locator(href === "/insiders" ? "main [data-slot=segmented] [role=radio]" : "main [role=tab]");
    for (let index = 0; index < await tabs.count(); index++) {
      await tabs.nth(index).click();
      await expect(tabs.nth(index)).toHaveAttribute(href === "/insiders" ? "aria-checked" : "aria-selected", "true");
      await loaded();
    }
  }
});

test("searching a ticker stored locally offers its monthly analysis", async ({ page, text }) => {
  await page.goto("/");
  await homeRows(page);
  await page.getByRole("combobox", { name: text("ui.search.placeholder") }).fill("demo");
  await page.getByRole("option", { name: text("ui.search.analysis").replace("{{ticker}}", "DEMO") }).click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/analysis/monthly");
  await expect(page.getByRole("textbox", { name: text("ui.analysis.form.tickers") })).toHaveValue("DEMO");
});

test("company, person, transaction and market details", async ({ page, text }) => {
  for (const [href, key] of [
    ["/companies/0000000123", "company"], ["/people/0000000456", "person"],
    [`/transactions/${sample.transaction}`, "transaction"], ["/market/%5EGSPC", "market"],
  ]) {
    await page.goto(href);
    // A stock's and an instrument's page are titled with their own names, a trade's with its company,
    // a person's with theirs.
    if (key === "company" || key === "market") await expect(page.locator("[data-entity-head] h1")).toHaveText(/\S/);
    else await expect(pageTitle(page)).toHaveText(key === "transaction" || key === "person" ? /\S/ : text(`ui.page.${key}`));
    await expect(page.locator("main canvas:visible").first()).toBeVisible();
    if (key === "company") await expect(page.locator("main table:visible").first()).toBeVisible();
    if (key === "person") await expect(page.locator("main [data-list] [data-row-id]").first()).toBeVisible();
    await translated(page);
  }
});

test("detail pages show their path; \"/\" focuses the search outside text fields", async ({
  page, text,
}) => {
  const crumbs = page.getByRole("navigation", { name: text("ui.page_header.breadcrumbs") });
  await page.goto("/");
  await homeRows(page);
  await page.locator('main a[href="/companies/0000000123"]').first().click();
  // A stock's page has one step back: to the page it was opened from.
  const back = page.locator("[data-page-back]");
  await expect(back).toHaveText(text("ui.page.home"));
  await page.locator("main").click({ position: { x: 4, y: 4 } });
  await page.keyboard.press("/");
  await expect(page.getByRole("combobox", { name: text("ui.search.placeholder") })).toBeFocused();
  await page.keyboard.press("Escape");
  await back.click();
  await expect.poll(() => new URL(page.url()).pathname).toBe("/");

  await page.goto(`/transactions/${sample.transaction}`);
  // Opened by its address, a trade leads to its company.
  await expect(page.locator("[data-page-back]")).toHaveText(/\S/);
  await expect(page.locator("[data-page-back]")).toHaveAttribute("href", /^\/companies\/\d{10}$/);
  // Inside a text field "/" is typed, not taken by the shortcut.
  const search = page.getByRole("combobox", { name: text("ui.search.placeholder") });
  await search.click();
  await page.keyboard.type("de/");
  await expect(search).toHaveValue("de/");
});

test("a trade opened from a company or person page keeps the way back", async ({ page, text }) => {
  const trade = page.locator('main :is(table, #insider) a[href^="/transactions/"]').first();
  await page.goto("/");
  await homeRows(page);
  await page.locator('main a[href="/companies/0000000123"]').first().click();
  const home = text("ui.page.home");
  const back = page.locator("[data-page-back]");
  await expect(back).toHaveText(home);
  // Every trade is in the insiders' topic; another topic keeps the way back.
  await topicLink(page, "insider").click();
  await expect(page).toHaveURL(/tab=insider/);
  await expect(back).toHaveText(home);
  const rows = page.getByRole("radiogroup", { name: text("ui.entity.rows_label") });
  await rows.getByRole("radio", { name: new RegExp(text("ui.entity.rows.all")) }).click();
  await expect(page).toHaveURL(/rows=all/);
  // Each independent URL setter must preserve the way back, including after a reload.
  await page.getByRole("group", { name: text("ui.range.label") })
    .getByRole("radio", { name: text("ui.range.ten_trades") }).click();
  await expect(page).toHaveURL(/range=10t/);
  await page.reload();
  await expect(back).toHaveText(home);
  await page.locator("main [data-n-picker]").first().click();
  await page.getByRole("group", { name: text("ui.window.n_label") })
    .getByRole("button", { name: "10", exact: true }).click();
  await page.keyboard.press("Escape");
  await expect(page).toHaveURL(/n=10/);
  await page.reload();
  await expect(back).toHaveText(home);
  const companyHref = new URL(page.url()).pathname + new URL(page.url()).search;
  await trade.click();
  await expect(back).toHaveText("DEMO");
  await page.locator("main [data-n-picker]").first().click();
  await page.getByRole("group", { name: text("ui.window.n_label") })
    .getByRole("button", { name: "20", exact: true }).click();
  await page.keyboard.press("Escape");
  await expect(page).toHaveURL(/n=20/);
  await page.reload();
  await expect(back).toHaveText("DEMO");
  // The way back returns to the page as it was left, still under home.
  await expect(back).toHaveAttribute("href", companyHref);
  await back.click();
  await expect.poll(() => new URL(page.url()).pathname + new URL(page.url()).search)
    .toBe(companyHref);
  await expect(back).toHaveText(home);

  // On a person's page the trade opens at the side, and from there its own page.
  await page.goto("/people/0000000456?rows=all");
  await page.locator("main [data-row-id]").first().locator("[data-column=amount]").click();
  await page.locator("[data-preview-sheet]").getByRole("link", { name: text("ui.detail.open_page"), exact: true }).click();
  await expect(page).toHaveURL(/\/transactions\//);
  await expect(page.locator("[data-trade-prices=candles]")).toBeVisible();
  await expect(back).toHaveText(/\S/);
  await back.click();
  await expect(page).toHaveURL(/\/people\/0000000456\?rows=all/);
});

test("a person's page waits for the name instead of showing a numeric CIK", async ({
  page, text,
}) => {
  let release!: () => void;
  let requested!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  const intercepted = new Promise<void>(resolve => { requested = resolve; });
  await page.route("**/api/v1/people/0000000456?*", async route => {
    requested();
    await pending;
    await route.continue();
  });
  const title = pageTitle(page);
  try {
    await page.goto("/people/0000000456");
    await intercepted;
    await expect(title).toHaveText("");
    await expect(title.locator("[data-slot=skeleton]")).toBeVisible();
  } finally {
    release();
  }
  await expect(title.locator("[data-slot=skeleton]")).toHaveCount(0);
  await expect(title).toHaveText(/\S/);
  await expect(title).not.toHaveText(/^\d+$/);
});

test("the local and SEC lookup hint fits at 1366 pixels", async ({ page, text }, info) => {
  await page.setViewportSize({ width: 1366, height: 900 });
  await page.goto("/insiders");
  const field = page.getByRole("textbox", { name: text("ui.lookup.placeholder") });
  await expect(field).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  const fit = await field.evaluate((node: HTMLInputElement) => {
    const style = getComputedStyle(node);
    const context = document.createElement("canvas").getContext("2d")!;
    context.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
    return {
      needed: Math.ceil(context.measureText(node.placeholder).width),
      room: Math.floor(node.clientWidth - parseFloat(style.paddingLeft)
        - parseFloat(style.paddingRight)),
    };
  });
  expect(fit.needed).toBeLessThanOrEqual(fit.room);
  await info.attach("lookup-hint-width", {
    body: JSON.stringify(fit), contentType: "application/json",
  });
  await page.screenshot({ path: path.join(output, `lookup-1366-${info.project.name}.png`) });
});

test("completed monthly and event results", async ({ page, text }) => {
  for (const [kind, id] of [["monthly", sample.monthly], ["events", sample.event_dates]]) {
    await page.goto(`/analysis/${kind}?${kind === "monthly" ? "id" : "a"}=${id}`);
    await expect(pageTitle(page)).toHaveText(text("ui.nav.research"));
    await expect(page.locator("main table:visible, main [data-list]:visible, main [data-box-chart]:visible").first()).toBeVisible();
    await expect(page.locator("main canvas:visible").first()).toBeVisible();
    await expect(page.locator("[data-page-contents]")).toBeVisible();
    await translated(page);
  }
});

test("dialogs, columns and URL preferences persist", async ({ page, text }) => {
  await page.goto("/");
  await homeRows(page);
  await openSettings(page, text);
  await expect(page.locator("[data-settings-shown]")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.locator("[data-feed-options]").click();
  const menu = page.locator("[data-feed-columns]");
  const hidden = menu.getByRole("checkbox", { checked: false }).first();
  const label = await hidden.locator("xpath=ancestor::label").innerText();
  await hidden.check();
  await page.keyboard.press("Escape");
  await page.reload();
  await homeRows(page);
  await page.locator("[data-feed-options]").click();
  await expect(menu.getByRole("checkbox", { name: label.trim(), exact: true })).toBeChecked();
  await page.keyboard.press("Escape");
  await navLink(page, "/insiders/latest").click();
  await sectionTab(page, "insiders").click();
  await page.getByRole("radio", { name: new RegExp(text("ui.overview.tab.large_buys")) }).click();
  await expect(page).toHaveURL(/tab=large_buys/);
  // The link carries only choices that differ from their defaults.
  await expect(page).not.toHaveURL(/days=|index=|role=/);
  await page.locator("[data-facet=sector]").click();
  await page.getByRole("menuitemradio", { name: text("ui.sectors.name.information_technology"), exact: true }).click();
  await expect(page).toHaveURL(/sector=information_technology/);
  await page.reload();
  await expect(page.getByRole("radio", { name: new RegExp(text("ui.overview.tab.large_buys")) })).toHaveAttribute("aria-checked", "true");
  await expect(page.locator("[data-facet=sector][data-changed]")).toBeVisible();
  await page.locator("[data-facet=days]").click();
  await page.getByRole("menuitemradio", { name: text("ui.overview.days").replace("{{count}}", "90"), exact: true }).click();
  await expect(page).toHaveURL(/days=90/);
  await page.locator("[data-facet=days]").click();
  await page.getByRole("menuitemradio", { name: text("ui.overview.days").replace("{{count}}", "30"), exact: true }).click();
  await expect(page).not.toHaveURL(/days=/);
  // What "More" holds is named below, with its own remove.
  await page.locator("[data-more-filters]").click();
  await page.getByRole("switch", { name: text("ui.overview.exclude_plans"), exact: true }).click();
  await page.keyboard.press("Escape");
  await page.locator("[data-filter-chip=exclude]").getByRole("button").click();
  await expect(page).not.toHaveURL(/exclude_plans/);
  await page.locator("[data-filter-reset]").click();
  await expect(page).not.toHaveURL(/sector=/);
  await expect(page.locator("[data-filter-chips]")).toHaveCount(0);
  await page.goto("/companies/0000000123?tab=insider");
  await page.locator("main").getByRole("radio", { name: new RegExp(text("ui.entity.rows.all")) }).click();
  await expect(page).toHaveURL(/rows=all/);
  await page.reload();
  await expect(page.locator("main table:visible").first()).toBeVisible();
  await page.locator("main").getByRole("radio", { name: new RegExp(text("ui.entity.rows.focus")) }).click();
  await expect(page).not.toHaveURL(/rows=all/);
  // n is one compact button; its choices, a custom value and the default open under it.
  await page.locator("main [data-n-picker]").click();
  await page.getByRole("group", { name: text("ui.window.n_label") }).getByRole("button", { name: "10", exact: true }).click();
  await expect(page).toHaveURL(/n=10/);
  await expect(page.locator("main [data-n-picker]")).toContainText("10");
  await page.locator("main [data-n-picker]").click();
  await page.getByRole("button", { name: text("ui.window.n_reset").replace("{{n}}", "5") }).click();
  await expect(page).not.toHaveURL(/n=10/);
  await page.goto(`/analysis/monthly?id=${sample.monthly}`);
  const contents = page.locator("[data-page-contents]");
  await expect(contents).toBeVisible();
  const destination = contents.getByRole("button").last();
  await destination.click();
  await expect(destination).toHaveAttribute("aria-current", "location");
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(100);
  await translated(page);
});

test("a link's stated filters win over remembered ones; stated defaults leave plain links", async ({ page, text }) => {
  const days = (count: number) => text("ui.overview.days").replace("{{count}}", String(count));
  await page.goto("/");
  await homeRows(page);
  await page.evaluate(() => {
    localStorage.setItem("iirp.insider.overview.days", "90");
    localStorage.setItem("iirp.insider.home.index", "sp500");
  });
  await page.goto("/insiders?days=30&tab=large_buys");
  await expect(page.locator("main [data-insider-stats]")).toBeVisible();
  await expect(page.locator("[data-facet=days]")).toContainText(days(30));
  await expect(page).toHaveURL(/days=30/);
  await expect(page.locator("[data-facet=days][data-changed]")).toHaveCount(0);
  // Without a stated value, the remembered one applies and enters the link.
  await page.goto("/insiders?tab=large_buys");
  await expect(page.locator("[data-facet=days]")).toContainText(days(90));
  await expect(page).toHaveURL(/days=90/);
  await page.goto("/?index=all&filter=focus&order=accepted");
  await homeRows(page);
  await expect.poll(() => new URL(page.url()).search).toBe("?index=all");
  await expect(page.locator("[data-filter-chip=index]")).toHaveCount(0);
  await page.evaluate(() => localStorage.removeItem("iirp.insider.home.index"));
  await page.goto("/?index=all&filter=focus&order=accepted");
  await homeRows(page);
  await expect.poll(() => new URL(page.url()).search).toBe("");
  // Facet choices open as a menu: arrow keys move, Enter chooses.
  await page.goto("/insiders?days=30");
  await expect(page.locator("main [data-insider-stats]")).toBeVisible();
  await page.locator("[data-facet=days]").focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("menuitemradio", { name: days(30), exact: true })).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(page.getByRole("menuitemradio", { name: days(90), exact: true })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("[data-facet=days]")).toContainText(days(90));
  await expect(page).toHaveURL(/days=90/);
});

test("event window label and picker fit one line", async ({ page, text }, info) => {
  for (const kind of ["earnings", "events"]) {
    await page.goto(`/analysis/${kind}`);
    const label = page.locator("main").getByText(text("ui.events.n_label"), { exact: true });
    await expect(label).toBeVisible();
    for (const width of [1366, 1440]) {
      await page.setViewportSize({ width, height: 1000 });
      await expect.poll(() => label.evaluate(node => {
        const line = node.parentElement!;
        const picker = line.querySelector("button[data-n-picker]")!;
        const rect = node.getBoundingClientRect();
        const button = picker.getBoundingClientRect();
        // One line of its own text, whatever the size of the body text.
        return rect.height < 2 * parseFloat(getComputedStyle(node).fontSize) && Math.abs(rect.y + rect.height / 2
          - button.y - button.height / 2) <= 2;
      })).toBe(true);
      await page.screenshot({
        path: path.join(output, `${kind}-window-${info.project.name}-${width}.png`),
      });
    }
  }
});

test("home quote states and price notes", async ({ page, text }) => {
  await page.goto("/");
  await homeRows(page);
  const status = (key: string) => text(`ui.overview.quote_status.${key}`).split("{{day}}")[0].trim();
  // The seeded SAMP quote is always due again; DEMO's is the last close only at the weekend.
  await expect(page.getByText(status("delayed")).first()).toBeVisible();
  const weekend = [0, 6].includes(new Date(sample.clock).getUTCDay());
  await expect(page.getByText(status("closed"))).toHaveCount(weekend ? 1 : 0);
  await page.locator("main [data-group-id] [data-current-price]").first().hover();
  await expect(page.locator("[data-slot=tooltip-content]").first()).toContainText(text("ui.overview.comparison_rule"));
  await translated(page);
});

test("watchlist stars and home filter", async ({ page, text }, info) => {
  await page.goto("/");
  await homeRows(page);
  await page.locator("[data-feed-options]").click();
  await page.getByRole("switch", { name: text("ui.watchlist.filter.label") }).click();
  await page.keyboard.press("Escape");
  await expect(page).toHaveURL(/watchlist=true/);
  await homeRows(page);
  // Parallel language projects own different watched-code writes.
  const existing = info.project.name === "en";
  const ticker = existing ? "DEMO" : "TEST";
  await page.goto(existing ? "/companies/0000000123" : "/companies/0000000125");
  const star = page.locator(`main [data-watch-star=${ticker}]`);
  await expect(star).toHaveAttribute("aria-pressed", String(existing));
  const change = async (watched: boolean) => {
    await Promise.all([page.waitForResponse(response => watched
      ? response.url().endsWith("/api/v1/watchlist") && response.request().method() === "POST"
      : response.url().endsWith(`/api/v1/watchlist/${ticker}`) && response.request().method() === "DELETE"), star.click()]);
    await expect(star).toHaveAttribute("aria-pressed", String(watched));
  };
  await change(!existing);
  await page.reload();
  await expect(star).toHaveAttribute("aria-pressed", String(!existing));
  await change(existing);
  await translated(page);
});

test("switch languages without showing message keys", async ({ page }, info) => {
  await page.goto("/");
  await homeRows(page);
  await page.evaluate(() => {
    (window as any).__untranslated = [];
    new MutationObserver(() => {
      const value = document.body.innerText.match(/\bui\.[a-z_]+(?:\.[a-z_]+)+/g);
      if (value) (window as any).__untranslated.push(...value);
    }).observe(document.body, { subtree: true, childList: true, characterData: true });
  });
  await page.getByRole("radio", { name: info.project.name === "en" ? "中文" : "English", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", info.project.name === "en" ? "zh-CN" : "en");
  await homeRows(page);
  await translated(page);
  expect(await page.evaluate(() => (window as any).__untranslated)).toEqual([]);
});

test("leaving Insider keeps the destination while its code and old results load", async ({ page, text }) => {
  let unblockCode!: () => void;
  let codeRequested!: () => void;
  const codeGate = new Promise<void>(resolve => { unblockCode = resolve; });
  const requested = new Promise<void>(resolve => { codeRequested = resolve; });
  let unblockResults!: () => void;
  let resultsRequested!: () => void;
  const resultGate = new Promise<void>(resolve => { unblockResults = resolve; });
  const oldResults = new Promise<void>(resolve => { resultsRequested = resolve; });
  await page.route(/\/assets\/Seasonal-[^/]+\.js$/, async route => {
    codeRequested();
    await codeGate;
    await route.continue();
  });
  await page.route("**/api/v1/watchlist", async route => {
    resultsRequested();
    await resultGate;
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), items: [] } });
  });
  try {
    await page.goto("/insiders?watchlist=true");
    await expect(pageTitle(page)).toHaveText(text("ui.nav.insiders"));
    await oldResults;
    await navLink(page, "/analysis/monthly").click();
    await requested;
    const completedResults = page.waitForResponse(response => response.url().endsWith("/api/v1/watchlist"));
    unblockResults();
    await completedResults;
    // The late empty list changes the effective filter and reruns default normalization.
    await expect(page.locator("[data-watch-filter]")).toBeDisabled();
    await expect(page).toHaveURL(/\/analysis\/monthly$/);
    unblockCode();
    await expect(pageTitle(page)).toHaveText(text("ui.nav.research"));
    await expect(page.locator("main h2").first()).toBeVisible();
    await expect(page).toHaveURL(/\/analysis\/monthly$/);
  } finally {
    unblockResults();
    unblockCode();
  }
  await translated(page);
});
