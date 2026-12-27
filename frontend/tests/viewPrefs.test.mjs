import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import { load } from "./load.mjs";

const prefs = await load("lib/viewPrefs.ts");
const { choiceFrom, withChoice } = await load("lib/urlChoice.ts");
const { activeSection } = await load("lib/sectionNav.ts");

function memory() {
  const values = new Map();
  return {
    getItem: (key) => (values.has(key) ? values.get(key) : null),
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: (key) => values.delete(key),
    values,
  };
}

test("column choices are remembered per table and only where they differ from the defaults", () => {
  const store = memory();
  const hidden = ["ownership", "plan"];
  assert.deepEqual(prefs.readColumnChoices("trades", store), {});
  prefs.writeColumnChoices("trades", { plan: true, amount: false, ownership: false }, hidden, store);
  assert.deepEqual(prefs.readColumnChoices("trades", store), { plan: true, amount: false });
  assert.deepEqual(prefs.readColumnChoices("other", store), {});
  const visibility = prefs.columnVisibility(["amount", "plan", "ownership", "price"], hidden, prefs.readColumnChoices("trades", store));
  assert.deepEqual(visibility, { amount: false, plan: true, ownership: false, price: true });
  // Back to the defaults: nothing is stored any more.
  prefs.writeColumnChoices("trades", { plan: false, amount: true }, hidden, store);
  assert.equal(store.values.has(prefs.columnsKey("trades")), false);
});

test("unreadable or missing storage falls back to the defaults", () => {
  const store = memory();
  store.setItem(prefs.columnsKey("trades"), "{not json");
  assert.deepEqual(prefs.readColumnChoices("trades", store), {});
  store.setItem(prefs.columnsKey("trades"), JSON.stringify({ plan: "yes", amount: false }));
  assert.deepEqual(prefs.readColumnChoices("trades", store), { amount: false });
  assert.deepEqual(prefs.readColumnChoices("trades", null), {});
  assert.equal(prefs.readFold("details", false, null), false);
});

test("folded sections are remembered and the default is not stored", () => {
  const store = memory();
  assert.equal(prefs.readFold("analysis.details", false, store), false);
  prefs.writeFold("analysis.details", true, false, store);
  assert.equal(prefs.readFold("analysis.details", false, store), true);
  prefs.writeFold("analysis.details", false, false, store);
  assert.equal(store.values.size, 0);
  prefs.writeFold("analysis.box", false, true, store);
  assert.equal(prefs.readFold("analysis.box", true, store), false);
});

test("a tab or focus/all choice round-trips through the link and the default keeps it short", () => {
  const tabs = ["cluster_buys", "cluster_sales", "large_buys"];
  let params = new URLSearchParams("days=30");
  assert.equal(choiceFrom(params, "tab", tabs, "cluster_buys"), "cluster_buys");
  params = withChoice(params, "tab", "large_buys", "cluster_buys");
  assert.equal(params.toString(), "days=30&tab=large_buys");
  assert.equal(choiceFrom(params, "tab", tabs, "cluster_buys"), "large_buys");
  params = withChoice(params, "tab", "cluster_buys", "cluster_buys");
  assert.equal(params.toString(), "days=30");
  assert.equal(choiceFrom(new URLSearchParams("tab=pie"), "tab", tabs, "cluster_buys"), "cluster_buys");
  const rows = withChoice(new URLSearchParams("range=10t"), "rows", "all", "focus");
  assert.equal(rows.toString(), "range=10t&rows=all");
  assert.equal(choiceFrom(rows, "rows", ["focus", "all"], "focus"), "all");
});

test("the contents bar highlights the section being read", () => {
  const sections = [{ id: "summary", top: 120 }, { id: "heat", top: 600 }, { id: "ranking", top: 1400 }];
  assert.equal(activeSection(sections, 130), "summary");
  assert.equal(activeSection(sections, 50), "summary");
  assert.equal(activeSection(sections, 600), "heat");
  assert.equal(activeSection(sections, 1399), "heat");
  assert.equal(activeSection(sections, 2000), "ranking");
  assert.equal(activeSection(sections, 130, true), "ranking");
  assert.equal(activeSection([], 0), null);
});

test("the side panel's sort is remembered; the default and unknown values read as custom", () => {
  const store = memory();
  assert.equal(prefs.readRailSort(store), "custom");
  prefs.writeRailSort("change", store);
  assert.equal(prefs.readRailSort(store), "change");
  prefs.writeRailSort("custom", store);
  assert.equal(store.values.has(prefs.railSortKey), false);
  store.setItem(prefs.railSortKey, "{not json");
  assert.equal(prefs.readRailSort(store), "custom");
  const deny = () => { throw new Error("denied"); };
  const broken = { getItem: deny, setItem: deny, removeItem: deny };
  assert.equal(prefs.readRailSort(broken), "custom");
  prefs.writeRailSort("change", broken);
  assert.equal(prefs.readRailSort(null), "custom");
});

test("the side panel's sector filter is remembered; all and unusable values read as all", () => {
  const store = memory();
  assert.equal(prefs.readRailSector(store), null);
  prefs.writeRailSector("information_technology", store);
  assert.equal(prefs.readRailSector(store), "information_technology");
  prefs.writeRailSector(null, store);
  assert.equal(store.values.has(prefs.railSectorKey), false);
  for (const saved of ["{not json", "42", "\"\""]) {
    store.setItem(prefs.railSectorKey, saved);
    assert.equal(prefs.readRailSector(store), null);
  }
  const deny = () => { throw new Error("denied"); };
  const broken = { getItem: deny, setItem: deny, removeItem: deny };
  assert.equal(prefs.readRailSector(broken), null);
  prefs.writeRailSector("energy", broken);
  assert.equal(prefs.readRailSector(null), null);
});

test("the side panel is beside a wide page until put away, which is remembered", () => {
  const store = memory();
  assert.equal(prefs.readRailCollapsed(store), false);
  prefs.writeRailCollapsed(true, store);
  assert.equal(prefs.readRailCollapsed(store), true);
  prefs.writeRailCollapsed(false, store);
  assert.equal(prefs.readRailCollapsed(store), false);
  for (const saved of ["{not json", "\"yes\"", "1"]) {
    store.setItem(prefs.railCollapsedKey, saved);
    assert.equal(prefs.readRailCollapsed(store), false);
  }
  // A storage that throws, or none, reads as not put away.
  const deny = () => { throw new Error("denied"); };
  const broken = { getItem: deny, setItem: deny, removeItem: deny };
  prefs.writeRailCollapsed(true, broken);
  assert.equal(prefs.readRailCollapsed(broken), false);
  assert.equal(prefs.readRailCollapsed(null), false);
});

test("what is read follows the same rule as the style of a compact window", () => {
  const css = fs.readFileSync(new URL("../src/index.css", import.meta.url), "utf8");
  assert.ok(css.includes(`@media ${prefs.COMPACT} { @slot; }`));
});

test("[ toggles the side panel unless typed into a field or pressed with a modifier", () => {
  const press = (extra = {}) => ({ key: "[", altKey: false, ctrlKey: false, metaKey: false,
    shiftKey: false, target: { tagName: "BODY", isContentEditable: false }, ...extra });
  assert.equal(prefs.togglesRail(press()), true);
  assert.equal(prefs.togglesRail(press({ target: { tagName: "A" } })), true);
  assert.equal(prefs.togglesRail(press({ target: null })), true);
  assert.equal(prefs.togglesRail(press({ key: "]" })), false);
  for (const tagName of ["INPUT", "TEXTAREA", "SELECT"]) {
    assert.equal(prefs.togglesRail(press({ target: { tagName } })), false, tagName);
  }
  assert.equal(prefs.togglesRail(press({ target: { tagName: "DIV", isContentEditable: true } })),
    false);
  for (const key of ["altKey", "ctrlKey", "metaKey", "shiftKey"]) {
    assert.equal(prefs.togglesRail(press({ [key]: true })), false, key);
  }
  assert.equal(prefs.togglesRail(press({ isComposing: true })), false);
  assert.equal(prefs.togglesRail(press({ defaultPrevented: true })), false);
});
