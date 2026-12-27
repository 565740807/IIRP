import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { searchAnalysisHref } = await load("lib/navigation.ts");
const { parseTickers } = await load("lib/analysis.ts");

/** What the analysis page reads from the link on opening. */
const opened = (href) => parseTickers(new URL(href, "http://localhost").searchParams.get("tickers") ?? "");

test("the search's analysis link names the ticker in the parameter the analysis page reads", () => {
  assert.equal(searchAnalysisHref("nvda"), "/analysis/monthly?tickers=NVDA");
  assert.deepEqual(opened(searchAnalysisHref("nvda")), ["NVDA"]);
});

test("tickers with punctuation survive the link", () => {
  for (const term of ["BRK.B", "^GSPC", "ES=F", "brk-b"]) {
    assert.deepEqual(opened(searchAnalysisHref(term)), [term.toUpperCase()]);
  }
});

test("a detail page's first breadcrumb returns to the section page that opened it", async () => {
  const { originPage } = await load("lib/navigation.ts");
  const state = { from: "/insiders?q=demo", fromState: { tab: "sells" } };
  const insiders = { to: "/insiders?q=demo", pathname: "/insiders", state: { tab: "sells" } };
  assert.deepEqual(originPage(state), insiders);
  const analysis = originPage({ from: "/analysis/monthly?tickers=NVDA" });
  assert.equal(analysis?.pathname, "/analysis/monthly");
  // Opened directly, from an outside link or from detail pages opened directly: Insider.
  const company = { from: "/companies/0000000123" };
  const elsewhere = [company, { from: "/transactions/9", fromState: company }, { from: "//x.com" }];
  for (const opened of [null, {}, ...elsewhere]) assert.equal(originPage(opened), null);
});

test("detail pages opened from detail pages keep the section page at the start", async () => {
  const { originPage, sourcePage } = await load("lib/navigation.ts");
  const home = { from: "/", fromState: { scroll: 3 } };
  const company = { from: "/companies/0000000123?rows=all", fromState: home };
  const trade = { from: "/transactions/9", fromState: company };
  assert.deepEqual(originPage(company), { to: "/", pathname: "/", state: { scroll: 3 } });
  assert.deepEqual(originPage(trade), originPage(company));
  // The page just before keeps its link parameters and its own way back.
  const before = { to: "/companies/0000000123?rows=all", pathname: "/companies/0000000123" };
  assert.deepEqual(sourcePage(company), { ...before, state: home });
  assert.equal(sourcePage({}), null);
});
