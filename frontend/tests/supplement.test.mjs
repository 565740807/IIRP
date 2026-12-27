import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { load } from "./load.mjs";

const {
  CHANGE_STATUSES, DEFAULT_CHANGES_SHOWN, DEFAULT_SHOWN, GAP_STATUSES, INDEX_ROW_STATES, ROW_STATES,
  changeFilters, changeLabel, changeQuery, chosenGaps, defaultSelection, gapFilters, gapLabel, gapTone,
  kindOf, linkedSymbols, previewCounts, previewLabel, previewTone, rowCounts, rowLabel, rowTone,
  sameLabel, shownGaps, statusCounts, symbolTag, withoutSymbols, RULE_TICKS, tickedIds, ticksOf,
} = await load("lib/supplement.ts");

const gap = (id, status) => ({ id, symbol: id.split(":")[0], status });
const gaps = [
  gap("ACN:2025-07-10", "suspected_missing"), gap("AON:2025-08-01", "suspected_missing"),
  gap("CCL:2020-02-20", "possible_suspension"), gap("CB:2025-06-13", "supplemented"),
  gap("DAL:2025-10-16", "confirmed_none"),
];

test("only the gaps the server calls likely missing are ticked at first", () => {
  assert.deepEqual([...defaultSelection(gaps)], ["ACN:2025-07-10", "AON:2025-08-01"]);
  assert.deepEqual([...defaultSelection([])], []);
});

test("open gaps are listed at first; filled and confirmed ones are folded", () => {
  assert.deepEqual(DEFAULT_SHOWN, ["suspected_missing", "possible_suspension"]);
  assert.deepEqual(shownGaps(gaps, DEFAULT_SHOWN).map((item) => item.id),
    ["ACN:2025-07-10", "AON:2025-08-01", "CCL:2020-02-20"]);
  assert.deepEqual(shownGaps(gaps, ["supplemented"]).map((item) => item.id), ["CB:2025-06-13"]);
});

test("the prompt names ticked gaps that are shown, in the server's order", () => {
  const ticked = new Set(["DAL:2025-10-16", "CCL:2020-02-20", "ACN:2025-07-10"]);
  assert.deepEqual(chosenGaps(gaps, ticked, DEFAULT_SHOWN), ["ACN:2025-07-10", "CCL:2020-02-20"]);
  assert.deepEqual(chosenGaps(gaps, ticked, GAP_STATUSES),
    ["ACN:2025-07-10", "CCL:2020-02-20", "DAL:2025-10-16"]);
  assert.deepEqual(chosenGaps(gaps, new Set(), GAP_STATUSES), []);
});

test("filter and preview counts are the server's, in a fixed order", () => {
  const summary = { gaps: 5, missing: 9, symbols: 5, by_status: {
    suspected_missing: { gaps: 80, missing: 199, symbols: 56 },
    possible_suspension: { gaps: 41, missing: 251, symbols: 36 },
    supplemented: { gaps: 0, missing: 0, symbols: 0 },
  } };
  assert.deepEqual(gapFilters(summary, DEFAULT_SHOWN), [
    { status: "suspected_missing", count: 80, on: true },
    { status: "possible_suspension", count: 41, on: true },
    { status: "supplemented", count: 0, on: false },
    { status: "confirmed_none", count: 0, on: false },
  ]);
  assert.deepEqual(previewCounts({ new: 18, same: 1, conflict: 2, rejected: 1, none: 0 }), [
    { status: "new", count: 18 }, { status: "same", count: 1 }, { status: "conflict", count: 2 },
    { status: "rejected", count: 1 }, { status: "none", count: 0 },
  ]);
  assert.deepEqual(rowCounts({ used: 18, disabled: 2 }), [
    { state: "used", count: 18 }, { state: "covered_by_yahoo", count: 0 },
    { state: "not_a_session", count: 0 }, { state: "disabled", count: 2 },
  ]);
});

test("every status has a label in both languages and no tone is red or green", () => {
  const en = JSON.parse(readFileSync(new URL("../src/locales/en/translation.json", import.meta.url), "utf8"));
  const zh = JSON.parse(readFileSync(new URL("../src/locales/zh/translation.json", import.meta.url), "utf8"));
  const keys = [...GAP_STATUSES.map(gapLabel), ...ROW_STATES.map(rowLabel),
    ...["new", "same", "conflict", "rejected", "none"].map(previewLabel)];
  for (const key of keys) assert.ok(en[key] && zh[key], key);
  assert.equal(new Set(keys.map((key) => en[key])).size, keys.length);
  assert.deepEqual(["new", "same", "conflict", "rejected", "none"].map(previewTone),
    ["strong", "neutral", "warn", "neutral", "neutral"]);
});

test("the code filter tag names the server's codes and clears to every gap", () => {
  const en = JSON.parse(readFileSync(new URL("../src/locales/en/translation.json", import.meta.url), "utf8"));
  const zh = JSON.parse(readFileSync(new URL("../src/locales/zh/translation.json", import.meta.url), "utf8"));
  const fill = (template, values) =>
    Object.entries(values).reduce((text, [key, value]) => text.split(`{{${key}}}`).join(String(value)), template);
  const many = { symbols: ["ACN", "ALLE", "BRK-B", "CB", "DAL", "NOPE"], without_gaps: ["NOPE"] };
  const tag = symbolTag(many, zh["format.list_separator"]);
  assert.deepEqual(tag, { codes: "ACN、ALLE、BRK-B、CB…", all: "ACN、ALLE、BRK-B、CB、DAL、NOPE", count: 6, without: 1 });
  assert.equal(fill(zh["ui.supplement.gaps.by_symbols_other"], tag), "按代码筛选：ACN、ALLE、BRK-B、CB…（6 只）");
  assert.equal(fill(zh["ui.supplement.gaps.without_gaps_other"], { count: 1 }), "其中 1 只没有缺口");
  assert.equal(zh["ui.supplement.gaps.show_all"], "显示全部");
  const two = symbolTag({ symbols: ["ACN", "ALLE"], without_gaps: [] }, en["format.list_separator"]);
  assert.deepEqual(two, { codes: "ACN, ALLE", all: "ACN, ALLE", count: 2, without: 0 });
  assert.equal(fill(en["ui.supplement.gaps.by_symbols_other"], two), "Filtered by code: ACN, ALLE (2 stocks)");
  assert.ok(en["ui.supplement.gaps.by_symbols_one"] && en["ui.supplement.gaps.without_gaps_one"]);
  assert.equal(en["ui.supplement.gaps.show_all"], "Show all");

  // The link's text goes to the server as written; "show all" keeps the other parameters.
  assert.equal(linkedSymbols(new URLSearchParams("symbols=acn,brk.b")), "acn,brk.b");
  assert.equal(linkedSymbols(new URLSearchParams("symbols=%20")), null);
  assert.equal(linkedSymbols(new URLSearchParams("view=saved")), null);
  assert.equal(withoutSymbols(new URLSearchParams("symbols=ACN&view=saved")).toString(), "view=saved");
});

// Index changes: ids are the membership interval and the action, as the server gives them.
const change = (id, status) => ({ id, ticker: id.split(":")[0], status });
const changes = [
  change("ABC:add", "missing"), change("DEF:remove", "missing"), change("GHI:add", "filled"),
];

test("only index changes without an announcement day are listed and ticked at first", () => {
  assert.deepEqual(DEFAULT_CHANGES_SHOWN, ["missing"]);
  assert.deepEqual([...defaultSelection(changes, "missing")], ["ABC:add", "DEF:remove"]);
  assert.deepEqual(shownGaps(changes, DEFAULT_CHANGES_SHOWN).map((item) => item.id), ["ABC:add", "DEF:remove"]);
  const ticked = new Set(["GHI:add", "DEF:remove"]);
  assert.deepEqual(chosenGaps(changes, ticked, DEFAULT_CHANGES_SHOWN), ["DEF:remove"]);
  assert.deepEqual(chosenGaps(changes, ticked, CHANGE_STATUSES), ["DEF:remove", "GHI:add"]);
});

test("index change filters, preview and row counts are the server's", () => {
  const summary = { changes: 3, symbols: 3, by_status: {
    missing: { changes: 812, symbols: 640 }, filled: { changes: 4, symbols: 4 } } };
  assert.deepEqual(changeFilters(summary, ["missing"]), [
    { status: "missing", count: 812, on: true }, { status: "filled", count: 4, on: false },
  ]);
  assert.deepEqual(changeFilters({ ...summary, by_status: {} }, []).map((item) => item.count), [0, 0]);
  assert.deepEqual(statusCounts({ new: 1, same: 2, conflict: 3, rejected: 4 }), [
    { status: "new", count: 1 }, { status: "same", count: 2 }, { status: "conflict", count: 3 },
    { status: "rejected", count: 4 },
  ]);
  assert.deepEqual(rowCounts({ no_change: 1 }, INDEX_ROW_STATES), [
    { state: "used", count: 0 }, { state: "no_change", count: 1 }, { state: "disabled", count: 0 },
  ]);
});

test("the kind, index, change and year come from the link as written", () => {
  assert.equal(kindOf(new URLSearchParams("kind=index_dates&view=saved")), "index_dates");
  assert.equal(kindOf(new URLSearchParams("kind=other")), "dividends");
  assert.equal(kindOf(new URLSearchParams("")), "dividends");
  assert.deepEqual(changeQuery(new URLSearchParams("index=sp500&action=remove&year=2024")),
    { index: "sp500", action: "remove", year: 2024 });
  assert.deepEqual(changeQuery(new URLSearchParams("index=dow&action=join&year=x")), {});
  assert.deepEqual(changeQuery(new URLSearchParams("year=0")), {});
});

test("index labels exist in both languages and stay out of red and green", () => {
  const en = JSON.parse(readFileSync(new URL("../src/locales/en/translation.json", import.meta.url), "utf8"));
  const zh = JSON.parse(readFileSync(new URL("../src/locales/zh/translation.json", import.meta.url), "utf8"));
  const keys = [...CHANGE_STATUSES.map(changeLabel), ...INDEX_ROW_STATES.map(rowLabel), sameLabel("index_dates"),
    ...["sp500", "nasdaq100"].map((index) => `ui.supplement.index.name.${index}`),
    ...["add", "remove"].map((action) => `ui.supplement.index.action.${action}`),
    ...["effective", "observed"].map((kind) => `ui.supplement.index.date_kind.${kind}`),
    ...["pre", "intraday", "post", "unknown"].map((session) => `ui.supplement.index.session.${session}`)];
  for (const key of keys) assert.ok(en[key] && zh[key], key);
  assert.equal(zh[sameLabel("index_dates")], "与已存相同");
  assert.equal(sameLabel("dividends"), previewLabel("same"));
  for (const tone of [...CHANGE_STATUSES.map(gapTone), ...INDEX_ROW_STATES.map(rowTone)])
    assert.ok(["strong", "warn", "neutral"].includes(tone));
  assert.notEqual(gapTone("missing"), gapTone("filled"));
});

test("ticks are a base and flipped ids, never every ticked id", () => {
  // The rule ticks the open status; a click flips one id from it.
  assert.deepEqual([...tickedIds(gaps, RULE_TICKS, "suspected_missing")], ["ACN:2025-07-10", "AON:2025-08-01"]);
  const unticked = new Set(["ACN:2025-07-10"]);
  assert.deepEqual(ticksOf(gaps, unticked, "suspected_missing"), { base: "open", flipped: ["AON:2025-08-01"] });
  // Ticking every item, or none, sends no id at all, however long the list.
  const many = Array.from({ length: 700 }, (_, n) => change(`X${n}:add`, n % 7 ? "missing" : "filled"));
  const everyId = new Set(many.map((item) => item.id));
  assert.deepEqual(ticksOf(many, everyId, "missing"), { base: "all", flipped: [] });
  assert.deepEqual(ticksOf(many, new Set(), "missing", "all"), { base: "none", flipped: [] });
  assert.deepEqual(ticksOf(many, tickedIds(many, RULE_TICKS, "missing"), "missing", "none"), { base: "open", flipped: [] });
  // All but one: one flip from "all"; the ticks read back the same ids.
  const allButOne = new Set([...everyId].slice(1));
  const ticks = ticksOf(many, allButOne, "missing");
  assert.deepEqual(ticks, { base: "all", flipped: ["X0:add"] });
  assert.deepEqual(tickedIds(many, ticks, "missing"), allButOne);
});

test("the batch label and its rule read in both languages", () => {
  const en = JSON.parse(readFileSync(new URL("../src/locales/en/translation.json", import.meta.url), "utf8"));
  const zh = JSON.parse(readFileSync(new URL("../src/locales/zh/translation.json", import.meta.url), "utf8"));
  const fill = (template, values) => template.replace(/\{\{(\w+)(?:, number)?\}\}/g, (_, key) => String(values[key]));
  assert.equal(fill(zh["ui.supplement.prompt.batch"], { batch: 1, batches: 15 }), "第 1 批，共 15 批");
  assert.equal(fill(en["ui.supplement.prompt.batch"], { batch: 1, batches: 15 }), "Batch 1 of 15");
  assert.equal(fill(zh["ui.supplement.prompt.batch_rule"], { chosen: 725, size: 50 }),
    "共选 725 条，每批最多 50 条，让 AI 一次答完；保存后已补的不再出现在下一批。");
  assert.match(fill(en["ui.supplement.prompt.batch_rule"], { chosen: 725, size: 50 }), /^725 chosen, at most 50 per batch/);
  for (const key of ["previous", "next"]) assert.ok(en[`ui.supplement.prompt.${key}`] && zh[`ui.supplement.prompt.${key}`]);
  assert.match(zh["http.paste_too_large"], /重复粘贴/);
  assert.doesNotMatch(zh["http.request_too_large"], /粘贴/);
  assert.doesNotMatch(en["http.request_too_large"], /paste/);
});
