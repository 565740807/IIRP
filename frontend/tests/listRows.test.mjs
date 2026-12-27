import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { fitColumns, listLines, nextSort, rowTarget, sortRows } = await load("lib/listRows.ts");
const { anchorOf } = await load("lib/virtualRows.ts");

const ids = (columns) => columns.map(({ id }) => id).join(" ");

test("a narrower list drops its columns by priority, the rightmost first, and keeps their order", () => {
  const columns = [
    { id: "name", min: 100, priority: 0 }, { id: "note", min: 100, priority: 3 },
    { id: "day", min: 50, priority: 1 }, { id: "side", min: 50, priority: 1 },
    { id: "value", min: 80, priority: 0 },
  ];
  const at = (width) => ids(fitColumns(columns, width, 10));
  assert.equal(at(420), "name note day side value");
  assert.equal(at(419), "name day side value");
  assert.equal(at(309), "name day value");
  assert.equal(at(249), "name value");
  assert.equal(at(10), "name value"); // these always stay
});

test("a small column of low priority does not slip in where a more important one has no room", () => {
  const columns = [{ id: "a", min: 100, priority: 0 }, { id: "b", min: 200, priority: 1 },
    { id: "c", min: 20, priority: 2 }];
  assert.equal(ids(fitColumns(columns, 200, 10)), "a");
});

test("rows without a value stay last in either direction, equal ones keep their order", () => {
  const rows = [{ n: 1, v: 2 }, { n: 2, v: null }, { n: 3, v: 10 }, { n: 4, v: 2 }, { n: 5, v: NaN }];
  const order = (desc) => sortRows(rows, ({ v }) => v, desc).map(({ n }) => n).join("");
  assert.equal(order(true), "31425");
  assert.equal(order(false), "14325");
  const names = [{ v: "b10" }, { v: "B9" }, { v: "" }, { v: "a" }];
  assert.deepEqual(sortRows(names, ({ v }) => v, false).map(({ v }) => v), ["a", "B9", "b10", ""]);
});

test("a column's head sorts one way, the other way, then back to where the list started", () => {
  const start = { id: "date", desc: true };
  const once = nextSort(start, "name", "asc", start);
  assert.deepEqual(once, { id: "name", desc: false });
  const twice = nextSort(once, "name", "asc", start);
  assert.deepEqual(twice, { id: "name", desc: true });
  assert.deepEqual(nextSort(twice, "name", "asc", start), start);
  assert.equal(nextSort({ id: "name", desc: true }, "name", "asc", null), null);
  // The column the list starts with only turns round.
  assert.deepEqual(nextSort(start, "date", "desc", start), { id: "date", desc: false });
  assert.deepEqual(nextSort({ id: "date", desc: false }, "date", "desc", start), start);
});

test("the keys move within the list and start at its first row", () => {
  assert.equal(rowTarget("ArrowDown", -1, 5, 3), 0);
  assert.equal(rowTarget("ArrowUp", -1, 5, 3), 0);
  assert.equal(rowTarget("ArrowDown", 4, 5, 3), 4);
  assert.equal(rowTarget("PageDown", 0, 5, 3), 3);
  assert.equal(rowTarget("PageUp", 1, 5, 3), 0);
  assert.equal(rowTarget("End", 0, 5, 3), 4);
  assert.equal(rowTarget("Home", 4, 5, 3), 0);
  assert.equal(rowTarget("a", 1, 5, 3), null);
  assert.equal(rowTarget("ArrowDown", -1, 0, 3), null);
});

test("groups keep the order the rows came in, sorted within; the keys pass over folded ones", () => {
  const came = [{ id: "1", g: "x", v: 1 }, { id: "2", g: "y", v: 9 }, { id: "3", g: "x", v: 5 }];
  const sorted = sortRows(came, ({ v }) => v, true);
  const lines = listLines(sorted, ({ id }) => id,
    { of: ({ g }) => g, order: came, open: (key) => key === "x", foot: true });
  assert.deepEqual(lines.drawn, ["head\tx", "3", "1", "foot\tx", "head\ty"]);
  assert.deepEqual(lines.ids, ["3", "1"]);
  assert.equal(lines.places.get("1"), 1);
  assert.deepEqual(lines.groups.get("head\ty").rows.map(({ id }) => id), ["2"]);
  assert.deepEqual(listLines(came, ({ id }) => id).drawn, ["1", "2", "3"]);
});

test("rows that change above hold the chosen row in view, else the first one that is left", () => {
  const places = ["a", "b", "c", "d"].map((id, at) => ({ id, start: at * 40, end: at * 40 + 40 }));
  const all = new Set(["a", "b", "c", "d"]);
  assert.equal(anchorOf(places, all, "c", 50, 130).id, "c");
  assert.equal(anchorOf(places, all, "a", 50, 130).id, "b"); // the chosen row is out of view
  assert.equal(anchorOf(places, new Set(["d", "c"]), null, 50, 130).id, "c");
  assert.equal(anchorOf(places, new Set(["a"]), null, 50, 130), null);
});
