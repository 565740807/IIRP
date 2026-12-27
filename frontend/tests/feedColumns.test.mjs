import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { WITH_WINDOWS, feedColumns, lineColumns, tableWidth } = await load("lib/feedColumns.ts");
const prefs = await load("lib/viewPrefs.ts");

const shown = (columns) => ["filed", "before", "after", "shares", "compare"].filter((id) => columns[id]);

test("a list with room for them stands in columns; a narrower one puts the rest under each line", () => {
  const wide = feedColumns(99, {});
  assert.equal(wide.table, true);
  assert.deepEqual(shown(wide), ["filed", "before", "after"]);
  // Every column of the table has its place in the lines' grid.
  assert.equal(lineColumns(wide).split(" ").length, 1 + 7);
  const edge = tableWidth(wide);
  assert.equal(feedColumns(edge, {}).table, true);
  assert.equal(feedColumns(edge - 0.1, {}).table, false);
  // More columns need more room.
  assert.equal(feedColumns(edge, { shares: true }).table, false);
  assert.equal(feedColumns(edge - 5, { before: false }).table, true);
});

test("a narrow list leaves out the changes before and after until they are asked for", () => {
  assert.deepEqual(shown(feedColumns(WITH_WINDOWS, {})), ["filed", "before", "after"]);
  assert.deepEqual(shown(feedColumns(WITH_WINDOWS - 1, {})), ["filed"]);
  // Before the list is measured every default part is shown.
  assert.deepEqual(feedColumns(null, {}),
    { shares: false, compare: false, filed: true, before: true, after: true, table: false });
});

test("a reader's own choice wins over the width's default", () => {
  assert.deepEqual(shown(feedColumns(26, { before: true })), ["filed", "before"]);
  assert.deepEqual(shown(feedColumns(99, { before: false, shares: true })), ["filed", "after", "shares"]);
  assert.deepEqual(shown(feedColumns(26, { filed: false })), []);
});

test("a choice for a width-dependent column is remembered even when it equals the default", () => {
  const values = new Map();
  const store = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: (key) => values.delete(key),
  };
  prefs.writeColumnChoices("home.feed", { filed: true, shares: false }, ["shares", "compare"],
    store, ["filed", "before", "after"]);
  assert.deepEqual(prefs.readColumnChoices("home.feed", store), { filed: true });
});
