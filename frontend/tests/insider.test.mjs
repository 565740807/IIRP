import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { codeKey, leadOwner, lineTrade, primarySummary, readableCase, side } = await load("lib/insider.ts");
const { readFeedWithRetry } = await load("feedRecovery.ts");

test("only Table I purchases and sales have a side", () => {
  assert.equal(side({ table: "I", code: "P" }), "buy");
  assert.equal(side({ table: "I", code: "S" }), "sell");
  assert.equal(side({ table: "II", code: "S" }), null);
  assert.equal(side({ table: "I", code: "M" }), null);
});

test("a line leads with a purchase or sale before larger other actions", () => {
  const summaries = [{ table: "I", code: "M", rows: 9 }, { table: "I", code: "S", rows: 1 }];
  assert.equal(primarySummary(summaries).code, "S");
  assert.equal(primarySummary([{ table: "I", code: "A", rows: 1 }, { table: "I", code: "F", rows: 3 }]).code, "F");
  assert.equal(codeKey({ code: "g" }), "ui.code.G");
  assert.equal(codeKey({ code: "?" }), "ui.code.other");
});

test("all-capital SEC titles become readable; acronyms and mixed case stay", () => {
  assert.equal(readableCase("PRESIDENT AND CEO"), "President and CEO");
  assert.equal(readableCase("EVP & CHIEF FINANCIAL OFFICER"), "EVP & Chief Financial Officer");
  assert.equal(readableCase("GIC Private Ltd"), "GIC Private Ltd");
  assert.equal(readableCase("Chief Sci Ofcr, Ophthalmology"), "Chief Sci Ofcr, Ophthalmology");
  // A one-word company name, or one that is its code, keeps its capitals.
  assert.equal(readableCase("IBM", "IBM"), "IBM");
  assert.equal(readableCase("NVIDIA", "NVDA"), "NVIDIA");
  assert.equal(readableCase("APPLE INC", "AAPL"), "Apple Inc");
  assert.equal(readableCase("DIRECTOR"), "Director");
});

test("fund names keep dotted abbreviations, Roman numerals and bracketed acronyms", () => {
  assert.equal(readableCase("LAKE PARTNERS VI, L.P."), "Lake Partners VI, L.P.");
  assert.equal(readableCase("SLTA V (GP), L.L.C."), "Slta V (GP), L.L.C.");
  assert.equal(readableCase("FUND VIII (CAYMAN) L.P."), "Fund VIII (Cayman) L.P.");
  assert.equal(readableCase("U.S. BANCORP"), "U.S. Bancorp");
  assert.equal(readableCase("PARTNERS X, L.L.C"), "Partners X, L.L.C");
  assert.equal(readableCase("CAPITAL IX LTD"), "Capital IX Ltd");
  assert.equal(readableCase("JOHN A. SMITH"), "John A. Smith");
  assert.equal(readableCase("GROUP (RETIRED)"), "Group (Retired)");
});

test("a joint filing row leads with this page's person, else the first filer", () => {
  const owners = [{ id: "1" }, { id: "2" }, { id: "3" }];
  assert.deepEqual(leadOwner(owners), { lead: owners[0], others: [owners[1], owners[2]] });
  assert.deepEqual(leadOwner(owners, "3"), { lead: owners[2], others: [owners[0], owners[1]] });
  assert.deepEqual(leadOwner(owners, "9"), { lead: owners[0], others: [owners[1], owners[2]] });
  assert.deepEqual(leadOwner([owners[1]], "2"), { lead: owners[1], others: [] });
  assert.deepEqual(leadOwner([]), { lead: undefined, others: [] });
});

test("a 503 feed read is retried twice, other errors are not", async () => {
  let calls = 0;
  const busy = Object.assign(new Error("busy"), { status: 503 });
  await assert.rejects(readFeedWithRetry(async () => { calls += 1; throw busy; }, () => true), /busy/);
  assert.equal(calls, 3);
  calls = 0;
  await assert.rejects(readFeedWithRetry(async () => { calls += 1; throw Object.assign(new Error("gone"), { status: 409 }); }, () => true));
  assert.equal(calls, 1);
  assert.equal(await readFeedWithRetry(async () => "page", () => false), undefined, "a read for a closed view is dropped");
});

test("an insider's line stands for the largest of the trades it sums up", () => {
  const what = { table: "I", code: "S", security_title: "Common", currency: null };
  const row = (id, amount, more = {}) => ({ id, ...what, transaction_date: "2026-12-01", owner_ids: ["1", "2"], amount, shares: "10", ...more });
  const trader = { owners: [{ id: "2" }, { id: "1" }], transaction_date: "2026-12-01", summary: [{ ...what, rows: 3 }] };
  const others = [row("day", "900", { transaction_date: "2026-12-02" }), row("person", "900", { owner_ids: ["1"] }), row("code", "900", { code: "F" })];
  assert.equal(lineTrade([row("a", "5"), row("b", "70"), row("c", null), ...others], trader).id, "b");
  // Without prices the one with the most shares.
  assert.equal(lineTrade([row("a", null), row("b", null, { shares: "500" })], trader).id, "b");
  assert.equal(lineTrade(others, trader), null);
  assert.equal(lineTrade([row("a", "5")], { ...trader, summary: [] }), null);
});
