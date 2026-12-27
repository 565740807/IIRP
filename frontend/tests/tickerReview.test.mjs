import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";
import { readFileSync } from "node:fs";

const { outputFiles } = buildSync({
  stdin: { contents: 'export { TickerReview } from "./components/analysis/TickerReview"; export { requireTickers, requireReferences } from "./lib/tickerReview"; export { QueryClient } from "@tanstack/react-query"; export { client } from "./lib/api-client"; export { initialize, default as i18n } from "./i18n"; export { createElement } from "react"; export { renderToStaticMarkup } from "react-dom/server";', resolveDir: fileURLToPath(new URL("../src", import.meta.url)), loader: "ts" },
  bundle: true, write: false, platform: "node", format: "esm",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  banner: { js: `import { createRequire } from "node:module"; const require = createRequire(${JSON.stringify(fileURLToPath(import.meta.url))});` },
});
const { TickerReview, requireTickers, requireReferences, QueryClient, client, initialize, i18n, createElement: h, renderToStaticMarkup: render } = await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);
await initialize();

for (const language of ["en", "zh"]) {
  test(`${language}: review names parsed tickers and distinguishes unknown codes from known missing prices`, async () => {
    const text = JSON.parse(readFileSync(new URL(`../src/locales/${language}/translation.json`, import.meta.url), "utf8"));
    i18n.addResourceBundle(language, "translation", text);
    await i18n.changeLanguage(language);
    await i18n.loadNamespaces(["analysis", "translation"]);
    const data = { valid: false, items: [
      { symbol: "ME", status: "unknown", message: JSON.stringify({ code: "analysis.tickers.unknown", params: { symbol: "ME" } }) },
      { symbol: "TA", status: "no_data", message: JSON.stringify({ code: "analysis.tickers.no_data", params: { symbol: "TA" } }) },
    ], suggestions: [{ parts: "me ta", symbol: "META", replacement: "META", blocking: true }] };
    const html = render(h(TickerReview, { text: "me ta", review: { data }, onCorrect() {} }));
    assert.ok(html.includes("text-table"));
    assert.ok(html.includes(i18n.t("ui.analysis.tickers.suggest", { symbol: "META", parts: "me ta" })));
    assert.ok(html.includes(i18n.t("ui.analysis.tickers.separate")));
    assert.match(html, /data-ticker-status="unknown"/);
    assert.match(html, /data-ticker-status="no_data"/);
    assert.ok(!html.includes("ui.analysis"));
    assert.equal(render(h(TickerReview, { text: "", review: {} })), "");
  });
}

test("action checks reuse a local response; an invalid review blocks the next command", async context => {
  const query = new QueryClient();
  const calls = [];
  context.mock.method(client, "POST", async (route, options) => {
    calls.push(route);
    assert.equal(route, "/api/v1/tickers/check");
    const { text } = options.body;
    return { data: { valid: text === "META", items: text === "META" ? [{ symbol: "META", status: "needs_prices" }] : [], suggestions: [] }, response: new Response() };
  });
  assert.equal((await requireTickers(query, "META")).valid, true);
  assert.equal((await requireTickers(query, "META")).valid, true);
  assert.equal(calls.length, 1);
  let commands = 0;
  await assert.rejects(async () => { await requireTickers(query, "UNKNOWN"); commands++; });
  assert.equal(commands, 0);
  assert.equal(calls.length, 2);
  query.clear();
});


test("runnable ticker details collapse while blocking errors remain visible", () => {
  const data = { valid: true, items: Array.from({ length: 20 }, (_, i) => ({ symbol: `S${i}`, status: "ready", message: `S${i}` })), suggestions: [] };
  const html = render(h(TickerReview, { text: "S0", review: { data } }));
  assert.match(html, /<details/);
  assert.doesNotMatch(html, /<details[^>]*open/);
  assert.equal((html.match(/<summary/g) ?? []).length, 1);
  const optional = render(h(TickerReview, { text: "V Z", review: { data: { ...data, suggestions: [{ symbol: "VZ", parts: "V Z", replacement: "VZ", blocking: false }] } }, onCorrect() {} }));
  assert.ok(optional.includes(i18n.t("ui.analysis.tickers.optional")));
  assert.ok(!optional.includes(i18n.t("ui.analysis.tickers.separate")));
});

test("custom references check once, return canonical codes, allow unknown, and skip system references", async context => {
  const query = new QueryClient();
  const calls = [];
  context.mock.method(client, "POST", async (route, options) => {
    calls.push(options.body);
    const { text } = options.body;
    return { data: { valid: text !== "NODATA", items: [{ symbol: text === "ALIAS" ? "CANON" : text, status: text === "ARKK" ? "unknown" : "needs_prices" }], suggestions: [] }, response: new Response() };
  });
  assert.deepEqual(await requireReferences(query, "^GSPC", "auto"), { benchmark: "^GSPC", sector_benchmark: "auto" });
  await requireReferences(query, "^NDX", "industry_group");
  assert.equal(calls.length, 0);
  assert.deepEqual(await requireReferences(query, "ALIAS", "ARKK"), { benchmark: "CANON", sector_benchmark: "ARKK" });
  await requireReferences(query, "ALIAS", "ARKK");
  assert.equal(calls.length, 2);
  await assert.rejects(requireReferences(query, "NODATA", null));
  await requireTickers(query, "ARKK", 1000);
  assert.equal(calls.at(-1).limit, 1000);
  query.clear();
});


test("checking reuses the parsed line so blur does not move the next button", () => {
  const parsed = render(h(TickerReview, { text: "DEMO", review: {} }));
  const pending = render(h(TickerReview, { text: "DEMO", review: { pending: true } }));
  assert.equal((parsed.match(/<p /g) ?? []).length, 1);
  assert.equal((pending.match(/<p /g) ?? []).length, 1);
  assert.ok(pending.includes(i18n.t("ui.analysis.tickers.checking")));
});


for (const language of ["en", "zh"]) for (const count of [1, 20]) for (const status of ["ready", "unknown", "mixed"]) {
  test(`${language}: ${count} ${status} tickers share a collapsed summary with first-run guidance`, async () => {
    await i18n.changeLanguage(language);
    const items = Array.from({ length: count }, (_, i) => ({ symbol: `NEW${i}`, status: status === "mixed" ? (i % 2 ? "ready" : "unknown") : status, message: `NEW${i}` }));
    const html = render(h(TickerReview, { text: "NEW0", review: { data: { valid: true, items, suggestions: [] } } }));
    assert.equal((html.match(/<summary/g) ?? []).length, 1);
    assert.doesNotMatch(html, /<details[^>]*open/);
    assert.equal((html.match(/data-ticker-status=/g) ?? []).length, count);
    const unknown = items.filter(item => item.status === "unknown").length;
    const key = unknown === count ? "first_use" : unknown ? "mixed" : "summary";
    assert.ok(html.includes(i18n.t(`ui.analysis.tickers.${key}`, { count, unknown })));
    assert.doesNotMatch(html, /ui\.analysis/);
  });
}


test("en: one checked ticker reads in the singular; every summary renders its count", async () => {
  const one = (status) => [{ symbol: "AAPL", status, message: "AAPL" }];
  const summary = (items) => render(h(TickerReview, { text: "AAPL", review: { data: { valid: true, items, suggestions: [] } } }));
  await i18n.changeLanguage("en");
  assert.match(summary(one("ready")), /<summary[^>]*>1 ticker checked ·/);
  assert.match(summary(one("unknown")), /<summary[^>]*>1 new · fetch on run</);
  const two = [...one("ready"), { symbol: "MSFT", status: "unknown", message: "MSFT" }];
  assert.match(summary(two), /<summary[^>]*>2 checked · 1 new</);
  assert.match(summary([...one("ready"), { symbol: "MSFT", status: "ready", message: "MSFT" }]), /<summary[^>]*>2 tickers checked ·/);
  await i18n.changeLanguage("zh");
  assert.match(summary(one("ready")), /<summary[^>]*>已检查 1 只代码 ·/);
});
