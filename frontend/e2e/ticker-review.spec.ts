import { test, expect, output, editConditions } from "./fixtures";
import path from "node:path";

for (const kind of ["monthly", "interval"]) {
  test(`${kind}: local review blocks invalid and empty symbols and corrects IME syllables`, async ({ page, text }, info) => {
    const commands: string[][] = [];
    page.on("request", request => {
      if (request.method() === "POST" && new URL(request.url()).pathname === "/api/v1/analyses") commands.push(request.postDataJSON().tickers);
    });
    await page.goto(`/analysis/${kind}`);
    const input = page.getByRole("textbox", { name: text("ui.analysis.form.tickers"), exact: true });
    const review = page.locator("[data-ticker-review]");
    for (const [symbol, status] of [["BAD/FORMAT", "invalid"], ["NODATA", "no_data"]]) {
      await input.fill(symbol);
      await input.press("Tab");
      await expect(review.locator(`[data-ticker-status=${status}]`)).toBeVisible();
      await page.getByRole("button", { name: text("ui.analysis.form.run"), exact: true }).click();
      await expect(review.locator(`[data-ticker-status=${status}]`)).toBeVisible();
      expect(commands).toEqual([]);
    }
    for (const [syllables, symbol] of [["nfl x", "NFLX"], ["me ta", "META"]]) {
      await input.fill(syllables);
      await page.getByRole("button", { name: text("ui.analysis.form.run"), exact: true }).click();
      const suggestion = review.getByRole("button").filter({ hasText: symbol });
      await expect(suggestion).toBeVisible();
      expect(commands).toEqual([]);
      await expect(review).toContainText(text("ui.analysis.tickers.separate"));

      if (kind === "monthly" && symbol === "META") {
        for (const width of [1366, 1440, 1920]) {
          await page.setViewportSize({ width, height: 900 });
          expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
          if (width === 1440) await page.screenshot({ path: path.join(output, `ticker-review-${info.project.name}-1440.png`) });
        }
      }
      await suggestion.click();
      await expect(input).toHaveValue(symbol);
    }
    const submitted = page.waitForResponse(response => new URL(response.url()).pathname === "/api/v1/analyses" && response.request().method() === "POST");
    await page.getByRole("button", { name: text("ui.analysis.form.run"), exact: true }).click();
    expect((await submitted).status()).toBe(202);
    expect(commands).toEqual([["META"]]);
  });
}

test("a review in flight cannot submit replacement input and composition Enter does not run", async ({ page, text }) => {
  let release: (() => void) | undefined;
  let commands = 0;
  let checks = 0;
  page.on("request", request => {
    if (request.method() === "POST" && new URL(request.url()).pathname === "/api/v1/analyses") commands++;
  });
  await page.route("**/api/v1/tickers/check", async route => {
    checks++;
    if (route.request().postDataJSON().text === "DEMO") await new Promise<void>(resolve => { release = resolve; });
    await route.continue();
  });
  await page.goto("/analysis/monthly");
  const input = page.getByRole("textbox", { name: text("ui.analysis.form.tickers"), exact: true });
  await input.fill("DEMO");
  await input.dispatchEvent("keydown", { key: "Enter", isComposing: true });
  expect(commands).toBe(0);
  expect(checks).toBe(0);
  await page.getByRole("button", { name: text("ui.analysis.form.run"), exact: true }).click();
  await expect.poll(() => !!release).toBe(true);
  await input.fill("ZZZUNKNOWN");
  const oldResponse = page.waitForResponse(response => response.url().endsWith("/api/v1/tickers/check") && response.request().postDataJSON().text === "DEMO");
  release!();
  await oldResponse;
  await input.press("Tab");
  await expect(page.locator("[data-ticker-status=unknown]")).toHaveCount(1);
  expect(commands).toBe(0);
});

test("earnings dates review unknown input before creating a source batch", async ({ page, text }) => {
  let commands = 0;
  page.on("request", request => {
    if (request.method() === "POST" && new URL(request.url()).pathname === "/api/v1/events/earnings-dates") commands++;
  });
  await page.route("**/assets/analysis-*.js", async route => {
    await new Promise(resolve => setTimeout(resolve, 600));
    await route.continue();
  });
  await page.goto("/analysis/earnings");
  await expect(page.locator("[data-ticker-review]:visible")).toContainText(text("ui.analysis.tickers.parsed").replace("{{symbols}}", "AAPL"));
  const input = page.getByLabel(text("ui.events.dates.symbol"), { exact: true });
  await input.fill("NODATA");
  await input.press("Tab");
  await expect(page.locator("[data-ticker-status=no_data]")).toBeVisible();
  await page.getByRole("button", { name: text("ui.events.dates.fetch"), exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("NODATA");
  expect(commands).toBe(0);
  await input.fill("nfl x");
  await input.press("Tab");
  await page.locator("[data-ticker-review]").getByRole("button").filter({ hasText: "NFLX" }).click();
  await expect(input).toHaveValue("NFLX");
});

test("event prompts suggest a joined code and pasted no-data tickers cannot start analysis", async ({ page, text }) => {
  let commands = 0;
  page.on("request", request => {
    if (request.method() === "POST" && new URL(request.url()).pathname === "/api/v1/events/sets") commands++;
  });
  await page.route("**/assets/analysis-*.js", async route => {
    await new Promise(resolve => setTimeout(resolve, 600));
    await route.continue();
  });
  await page.goto("/analysis/events");
  await page.getByText(text("ui.events.step.prompt"), { exact: true }).click();
  const input = page.getByLabel(text("ui.analysis.form.tickers"), { exact: true });
  await input.fill("me ta");
  await input.press("Tab");
  await page.locator("[data-ticker-review]").getByRole("button").filter({ hasText: "META" }).click();
  await expect(input).toHaveValue("META");
  await page.getByText(text("ui.events.step.paste"), { exact: true }).click();
  for (const [symbol, status] of [["NODATA", "no_data"]]) {
    await page.getByLabel(text("ui.events.paste.label"), { exact: true }).fill(JSON.stringify({ events: [{ ticker: symbol, date: "2024-01-10", session: "during", name: "SYNTHETIC" }] }));
    const run = page.getByRole("button", { name: text("ui.events.paste.save_analyze"), exact: true });
    await expect(run).toBeEnabled();
    await run.click();
    await expect(page.locator(`[data-ticker-status=${status}]`)).toBeVisible();
    expect(commands).toBe(0);
  }
});


for (const symbols of [["ARKK"], ["V", "Z"]]) {
  test(`first-use ${symbols.join(" ")} runs once and keeps separate tickers`, async ({ page, text }, info) => {
    const checks: string[] = [];
    const commands: string[][] = [];
    page.on("request", request => {
      if (request.method() !== "POST") return;
      const pathname = new URL(request.url()).pathname;
      if (pathname === "/api/v1/tickers/check") checks.push(request.postDataJSON().text);
      if (pathname === "/api/v1/analyses") commands.push(request.postDataJSON().tickers);
    });
    await page.goto("/analysis/monthly");
    const input = page.getByRole("textbox", { name: text("ui.analysis.form.tickers"), exact: true });
    await input.fill(symbols.join(" "));
    const review = page.locator("[data-ticker-review]");
    await input.press("Tab");
    if (symbols.length > 1)
      await expect(review.getByRole("button").filter({ hasText: "VZ" })).toBeVisible();
    else await expect(review.locator("[data-ticker-status=unknown]")).toHaveCount(1);
    await page.setViewportSize({ width: 1440, height: 900 });
    const response = page.waitForResponse(r => new URL(r.url()).pathname === "/api/v1/analyses" && r.request().method() === "POST");
    await page.getByRole("button", { name: text("ui.analysis.form.run"), exact: true }).click();
    expect((await response).status()).toBe(202);
    expect(commands).toEqual([symbols]);
    expect(checks).toEqual([symbols.join(" ")]);
    // The result's summary keeps the tickers apart as they were run.
    await expect(page.locator("[data-summary-item=tickers]")).toHaveValue(symbols.join(", "));
    await page.screenshot({ path: path.join(output, `first-use-${symbols.join("-")}-${info.project.name}-1440.png`) });
  });
}

for (const status of ["known", "unknown", "mixed"]) for (const count of [1, 20]) test(`${count} ${status} tickers keep the run button in the first viewport`, async ({ page, text }, info) => {
  await page.goto("/analysis/monthly");
  const input = page.getByRole("textbox", { name: text("ui.analysis.form.tickers"), exact: true });
  await input.fill(Array.from({ length: count }, (_, i) => status === "known" || status === "mixed" && i % 2 ? `READY${i}` : `FIRSTRUN${i}`).join(", "));
  // Use locally identified fixtures, with no prices needed to review the input.
  await input.press("Tab");
  await expect(page.locator("[data-ticker-review] details")).toBeVisible();
  const unknown = status === "known" ? 0 : status === "unknown" ? count : Math.ceil(count / 2);
  await expect(page.locator("[data-ticker-status=unknown]")).toHaveCount(unknown);
  await expect(page.locator("[data-ticker-status=needs_prices]")).toHaveCount(count - unknown);
  const run = page.getByRole("button", { name: text("ui.analysis.form.run"), exact: true });
  for (const width of [1366, 1440, 1920]) {
    await page.setViewportSize({ width, height: 900 });
    await page.evaluate(() => window.scrollTo(0, 0));
    const box = await run.boundingBox();
    expect(box!.y + box!.height).toBeLessThanOrEqual(900);
    const summary = await page.locator("[data-ticker-review] summary").boundingBox();
    expect(summary!.height).toBeLessThanOrEqual(32);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: path.join(output, `${count}-${status}-tickers-${info.project.name}-${width}.png`) });
  }
  await expect(page.locator("[data-ticker-review] details")).not.toHaveAttribute("open", "");
  await page.locator("[data-ticker-review] summary").click();
  await expect(page.locator("[data-ticker-review] details [data-ticker-status]")).toHaveCount(count);
});

for (const [kind, sector] of [["monthly", false], ["monthly", true], ["events", false], ["events", true]] as const) {
  test(`${kind} ${sector ? "sector" : "market"}: custom benchmarks check locally and no-data blocks submission`, async ({ page, text }, info) => {
    const commands: string[] = [];
    const checks: string[] = [];
    page.on("request", request => {
      if (request.method() !== "POST") return;
      const p = new URL(request.url()).pathname;
      if (p === "/api/v1/tickers/check") checks.push(request.postDataJSON().text);
      if (["/api/v1/analyses", "/api/v1/events/sets"].includes(p)) commands.push(p);
    });
    await page.goto(`/analysis/${kind}`);
    if (kind === "monthly") await page.getByRole("textbox", { name: text("ui.analysis.form.tickers"), exact: true }).fill("AAPL");
    else {
      await page.getByText(text("ui.events.step.paste"), { exact: true }).click();
      await page.getByLabel(text("ui.events.paste.label"), { exact: true }).fill(JSON.stringify({ events: [{ ticker: "ARKK", date: "2024-01-10", session: "during", name: "SYNTHETIC" }] }));
    }
    const other = page.getByRole("textbox", { name: text(sector ? "ui.analysis.form.sector_other" : "ui.analysis.form.benchmark_other"), exact: true });
    const run = page.getByRole("button", { name: text(kind === "monthly" ? "ui.analysis.form.run" : "ui.events.paste.save_analyze"), exact: true });
    await other.fill("NODATA");
    await other.press("Tab");
    await expect(page.locator("[data-ticker-status=no_data]")).toBeVisible();
    const blocked = page.getByRole("alert").or(page.getByText(text("ui.analysis.tickers.blocked"), { exact: false }));
    await run.click();
    await expect(blocked.first()).toBeVisible();
    expect(commands).toEqual([]);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.screenshot({ path: path.join(output, `custom-benchmark-${kind}-${sector ? "sector" : "market"}-${info.project.name}-1440.png`) });
    await other.fill("TLT");
    await expect(blocked).toHaveCount(0);
    await other.press("Tab");
    await expect(page.locator("[data-ticker-status=unknown]").filter({ hasText: "TLT" })).toHaveCount(1);
    await expect(blocked).toHaveCount(0);
    await page.screenshot({ path: path.join(output, `corrected-benchmark-${kind}-${sector ? "sector" : "market"}-${info.project.name}-1440.png`) });
    const submitted = page.waitForResponse(r => new URL(r.url()).pathname === (kind === "monthly" ? "/api/v1/analyses" : "/api/v1/events/sets") && r.request().method() === "POST");
    await run.click();
    expect((await submitted).status()).toBeLessThan(300);
    expect(commands).toHaveLength(1);
    expect(checks.filter(code => code === "NODATA")).toHaveLength(1);
    expect(checks.filter(code => code === "TLT")).toHaveLength(1);
    expect(checks).not.toContain("^GSPC");
  });
}

test("twenty-one event tickers save, analyze and rerun", async ({ page, text }, info) => {
  await page.goto("/analysis/events");
  await page.getByText(text("ui.events.step.paste"), { exact: true }).click();
  const codes = Array.from({ length: 21 }, (_, i) => `EVENT${i}`);
  await page.getByLabel(text("ui.events.paste.label"), { exact: true }).fill(JSON.stringify({ events: codes.map(ticker => ({ ticker, date: "2024-01-10", session: "during", name: "SYNTHETIC EVENT" })) }));
  const run = page.getByRole("button", { name: text("ui.events.paste.save_analyze"), exact: true });
  await expect(run).toBeEnabled();
  const saved = page.waitForResponse(r => new URL(r.url()).pathname === "/api/v1/events/sets" && r.request().method() === "POST");
  await run.click();
  const response = await saved;
  expect(response.status()).toBeLessThan(300);
  const created = await response.json();
  expect(created.set.tickers).toHaveLength(21);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.screenshot({ path: path.join(output, `twenty-one-events-${info.project.name}-1440.png`) });
  const rerun = page.waitForResponse(r => r.url().endsWith(`/events/sets/${created.set.id}/analyses`) && r.request().method() === "POST");
  await editConditions(page);
  await page.getByRole("button", { name: text("ui.events.saved.analyze").replace("{{n}}", "5"), exact: true }).click();
  expect((await rerun).status()).toBeLessThan(300);
});


test("events: a saved set and the analysis shown clear a blocked benchmark when it is reset", async ({ page, text }) => {
  const commands: string[] = [];
  page.on("request", request => {
    const p = new URL(request.url()).pathname;
    if (request.method() === "POST" && /\/events\/(sets\/[^/]+\/analyses|analyses\/[^/]+\/variant)$/.test(p)) commands.push(p);
  });
  await page.goto("/analysis/events");
  await page.getByText(text("ui.events.step.paste"), { exact: true }).click();
  await page.getByLabel(text("ui.events.paste.label"), { exact: true }).fill(JSON.stringify({ events: [{ ticker: "ARKK", date: "2024-01-10", session: "during", name: "SYNTHETIC" }] }));
  const save = page.getByRole("button", { name: text("ui.events.paste.save_analyze"), exact: true });
  await expect(save).toBeEnabled();
  const saved = page.waitForResponse(r => new URL(r.url()).pathname === "/api/v1/events/sets" && r.request().method() === "POST");
  await save.click();
  expect((await saved).status()).toBeLessThan(300);
  await expect(page).toHaveURL(/[?&]a=/);
  await editConditions(page);
  const rerun = page.getByRole("button", { name: text("ui.events.saved.analyze").replace("{{n}}", "5"), exact: true });
  await expect(rerun).toBeVisible();
  const other = page.getByRole("textbox", { name: text("ui.analysis.form.benchmark_other"), exact: true });
  await other.fill("NODATA");
  await other.press("Tab");
  await rerun.click();
  const blocked = page.getByText(text("ui.analysis.tickers.blocked"), { exact: false });
  await expect(blocked.first()).toBeVisible();
  expect(commands).toEqual([]);
  await page.getByRole("radiogroup", { name: text("ui.analysis.form.benchmark"), exact: true }).getByRole("radio").nth(0).check();
  await expect(blocked).toHaveCount(0);
  expect(commands).toEqual([]);
  const response = page.waitForResponse(r => /\/events\/sets\/[^/]+\/analyses$/.test(new URL(r.url()).pathname) && r.request().method() === "POST");
  await rerun.click();
  expect((await response).status()).toBeLessThan(300);
  expect(commands).toHaveLength(1);
});

test("pasted aliases that resolve to one event are flagged before saving, in pasted order", async ({ page, text }) => {
  let saves = 0;
  page.on("request", request => {
    if (request.method() === "POST" && new URL(request.url()).pathname === "/api/v1/events/sets") saves++;
  });
  await page.goto("/analysis/events");
  await page.getByText(text("ui.events.step.paste"), { exact: true }).click();
  const event = { date: "2024-01-10", session: "during", name: "SYNTHETIC" };
  await page.getByLabel(text("ui.events.paste.label"), { exact: true }).fill(JSON.stringify({ events: [
    { ...event, ticker: "ARKK", date: "2024-03-10" }, { ...event, ticker: "BRK-B" }, { ...event, ticker: "BRK.B" },
  ] }));
  const issue = page.getByRole("alert").locator("li");
  await expect(issue).toHaveCount(1);
  await expect(issue).toContainText(text("ui.ai.item").replace("{{index}}", "3"));
  const message = text("events.input.duplicate_event_alias").replace("{{other}}", "2").replace("{{alias}}", "BRK.B").replace("{{ticker}}", "BRK-B");
  await expect(issue).toContainText(message);
  await expect(page.getByRole("button", { name: text("ui.events.paste.save_analyze"), exact: true })).toBeDisabled();
  expect(saves).toBe(0);
});

for (const sector of [false, true]) for (const reset of ["system", "none"]) {
  test(`custom ${sector ? "sector" : "market"} error clears when switching to ${reset}`, async ({ page, text }) => {
    const checks: string[] = [];
    page.on("request", r => { if (r.method() === "POST" && r.url().endsWith("/tickers/check")) checks.push(r.postDataJSON().text); });
    await page.goto("/analysis/monthly");
    await page.getByRole("textbox", { name: text("ui.analysis.form.tickers"), exact: true }).fill("AAPL");
    await page.getByRole("textbox", { name: text(sector ? "ui.analysis.form.sector_other" : "ui.analysis.form.benchmark_other"), exact: true }).fill("NODATA");
    const run = page.getByRole("button", { name: text("ui.analysis.form.run"), exact: true });
    await run.click();
    await expect(page.getByRole("alert")).toBeVisible();
    const group = page.getByRole("radiogroup", { name: text(sector ? "ui.analysis.form.sector_benchmark" : "ui.analysis.form.benchmark"), exact: true });
    await group.getByRole("radio").nth(reset === "system" ? 0 : 2).check();
    await expect(page.getByRole("alert")).toHaveCount(0);
    const response = page.waitForResponse(r => r.url().endsWith("/api/v1/analyses") && r.request().method() === "POST");
    await run.click();
    expect((await response).status()).toBe(202);
    expect(checks).toEqual(["AAPL", "NODATA"]);
  });
}

test("a stale custom-reference failure cannot replace corrected input", async ({ page, text }) => {
  let release: (() => void) | undefined;
  await page.route("**/api/v1/tickers/check", async route => {
    if (route.request().postDataJSON().text === "NODATA") await new Promise<void>(resolve => { release = resolve; });
    await route.continue();
  });
  await page.goto("/analysis/monthly");
  await page.getByRole("textbox", { name: text("ui.analysis.form.tickers"), exact: true }).fill("AAPL");
  const other = page.getByRole("textbox", { name: text("ui.analysis.form.benchmark_other"), exact: true });
  await other.fill("NODATA");
  const run = page.getByRole("button", { name: text("ui.analysis.form.run"), exact: true });
  await run.click();
  await expect.poll(() => !!release).toBe(true);
  await other.fill("TLT");
  const stale = page.waitForResponse(r => r.url().endsWith("/tickers/check") && r.request().postDataJSON().text === "NODATA");
  release!();
  await stale;
  await other.press("Tab");
  // AAPL is not in the fixtures, so the stock review also reads unknown; only the
  // reference review shows whether TLT's own check replaced the stale result.
  const reference = page.locator("[data-ticker-review]").filter({ hasText: "TLT" });
  await expect(reference.locator("[data-ticker-status]")).toHaveAttribute("data-ticker-status", "unknown");
  await expect(page.locator("[data-ticker-status=no_data]")).toHaveCount(0);
  await expect(page.getByRole("alert")).toHaveCount(0);
  const response = page.waitForResponse(r => r.url().endsWith("/api/v1/analyses") && r.request().method() === "POST");
  await run.click();
  expect((await response).status()).toBe(202);
});
