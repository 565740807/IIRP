import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { nearestPath, bindPathPointer } = await load("lib/pathPointer.ts");
const {
  visibleEventPaths, legendPaths, legendPathChange, chartPathChange, pathParams, withParams,
  eventPathStyle, eventPathTooltip, testI18n,
} = await load("lib/eventPaths.ts", true);

test("nearest paths use stable ties and skip missing and nonfinite observations", () => {
  const paths = [{ id: "a", values: [1, null, NaN] }, { id: "b", values: [3, 4] }];
  assert.equal(nearestPath(paths, 0, 2).id, "a");
  assert.equal(nearestPath(paths, 0, 2.1).id, "b");
  assert.equal(nearestPath(paths, 1, 0).id, "b");
  assert.equal(nearestPath(paths, 2, 0), null);
  assert.equal(nearestPath(paths, 8, 0), null);
  assert.equal(nearestPath(paths, 0, NaN), null);
});

test("plot pointer resolves background, names reference lines and clears on blank clicks", () => {
  const handlers = {}, moves = [], clicks = [];
  let leaves = 0;
  const chart = { getZr: () => ({ on: (name, handler) => handlers[name] = handler, off: name => delete handlers[name] }),
    containPixel: (_, [x, y]) => x >= 0 && x <= 100 && y >= 0 && y <= 100,
    convertFromPixel: (_, [x, y]) => [x / 10, y], convertToPixel: (_, point) => point };
  const off = bindPathPointer(chart, [{ id: "a", values: [20, null] }], [{ id: "median", values: [50, 50] }], 2,
    (...args) => moves.push(args), id => clicks.push(id), () => leaves++);
  handlers.mousemove({ offsetX: 0, offsetY: 70 });
  assert.equal(moves.at(-1)[0], "a");
  handlers.mousemove({ offsetX: 0, offsetY: 51 });
  assert.equal(moves.at(-1)[0], "median");
  handlers.click({ offsetX: 0, offsetY: 21 });
  handlers.click({ offsetX: 0, offsetY: 95 });
  handlers.click({ offsetX: -1, offsetY: 20 });
  assert.deepEqual(clicks, ["a", null, null]);
  assert.equal(leaves, 1);
  off(); assert.deepEqual(handlers, {});
});

const rows = Array.from({ length: 10 }, (_, i) => ({ id: String(i), date: `2025-${String(i + 1).padStart(2, "0")}-01`, windows: { reaction: { value: i % 2 ? ".1" : "-.1" } } }));
test("default latest four, latest eight, all, direction, explicit selection and removal", () => {
  const show = (limit = 4, direction = "", selected = [], hidden = [], only = false) => visibleEventPaths(rows, limit, direction, selected, hidden, only).map(row => row.id);
  assert.deepEqual(show(), ["6", "7", "8", "9"]);
  assert.equal(show(8).length, 8); assert.equal(show(Infinity).length, 10);
  assert.deepEqual(show(4, "up"), ["3", "5", "7", "9"]);
  assert.deepEqual(show(4, "down", ["0"], [], true), ["0"]);
  assert.deepEqual(show(4, "", ["0", "9"], [], true), ["0", "9"]);
  assert.equal(show(4, "", ["0"]).includes("0"), true);
  assert.equal(show(4, "", [], ["9"]).includes("9"), false);
  assert.deepEqual(show(4, "", [], [], true), []);
});

test("earnings and custom tooltip show only the identified event and exact server observations", async () => {
  const point = { offset: 1, n: 7, median: ".0234", q25: "-.02", q75: ".04", benchmark_median: ".01", sector_median: ".015" };
  const result = { path: [point, { ...point, offset: 2 }], sector: { symbol: "XLK" } };
  const row = { name: 'Earnings <unsafe>', date: "2026-07-30", fiscal_year: 2026, fiscal_quarter: 3, session: "after_close", windows: { reaction: { value: ".01" } }, path: [{ offset: 2, value: "-.0567" }, { offset: 1, value: ".0123" }] };
  const palette = { up: "#005ccc", down: "#b24500", ink: "#111111", muted: "#666666" };
  for (const language of ["en", "zh"]) {
    await testI18n.changeLanguage(language);
    const tip = eventPathTooltip(result, row, 0, null, "^GSPC", true, true, "median-7", palette);
    // The event's rising value is drawn in the up color, and the falling window end in the down color.
    assert.match(tip, /color:#005ccc;font-weight:600;">\+1\.23%/); assert.match(tip, /color:#b24500;">−5\.67%/);
    assert.match(tip, /FY2026 Q3/); assert.match(tip, /Earnings &lt;unsafe&gt;/);
    assert.match(tip, /1\.23%/); assert.match(tip, /5\.67%/); assert.match(tip, /2\.34%/); assert.match(tip, /XLK/);
    assert.match(tip, new RegExp(testI18n.t("ui.events.session.after_close")));
    const custom = eventPathTooltip(result, { ...row, name: "Product launch", fiscal_year: null, fiscal_quarter: null, path: [] }, 0, null, "^GSPC", false, false, "median-7", palette);
    assert.match(custom, /Product launch/); assert.doesNotMatch(custom, /FY2026|XLK|S&P/); assert.match(custom, /—/);
    assert.match(eventPathTooltip(result, undefined, 0, "XLK", null, false, true, "median-7", palette), /^<div[^>]*>XLK<\/div>/);
  }
});

test("the legend names the newest paths and every chosen one, and counts the earlier rest", () => {
  const names = (chosen, size) => {
    const { listed, rest } = legendPaths(rows, chosen, size);
    return [listed.map(row => row.id), rest];
  };
  assert.deepEqual(names([], 3), [["9", "8", "7"], 7]);
  assert.deepEqual(names(["0"], 3), [["9", "8", "7", "0"], 6]);
  assert.deepEqual(names([], Infinity), [["9", "8", "7", "6", "5", "4", "3", "2", "1", "0"], 0]);
  assert.deepEqual(names([], 12), [names([], Infinity)[0], 0]);
});

test("a second legend click takes the path out of the selection and unpins it", () => {
  const first = legendPathChange("a", ["b"], "b");
  assert.deepEqual(first, { path_id: ["b", "a"], path_active: "a" });
  const second = legendPathChange("a", first.path_id, first.path_active);
  assert.deepEqual(second, { path_id: ["b"], path_active: null });
  // Removing a path that is not pinned keeps the pinned one.
  assert.deepEqual(legendPathChange("b", ["b", "a"], "a"), { path_id: ["a"], path_active: "a" });
});

test("chart clicks add and pin an unchosen path, then remove its pinned line", () => {
  const first = chartPathChange("a", ["b"], "b");
  assert.deepEqual(first, { path_id: ["b", "a"], path_active: "a" });
  assert.deepEqual(chartPathChange("a", first.path_id, first.path_active),
    { path_id: ["b"], path_active: null });
});

test("chart clicks pin a chosen path without changing selection", () => {
  const chosen = ["a", "b"];
  for (const active of ["b", null]) {
    const change = chartPathChange("a", chosen, active);
    assert.deepEqual(change, { path_active: "a" });
    const state = { path_id: chosen, ...change };
    assert.deepEqual(state.path_id, ["a", "b"]);
    assert.deepEqual(chartPathChange("a", state.path_id, state.path_active),
      { path_id: ["b"], path_active: null });
  }
  assert.deepEqual(chosen, ["a", "b"]);
});

test("legend clicks applied one after another to the address keep every choice", () => {
  let search = new URLSearchParams("a=1&path_hide=c&path_limit=all");
  for (const id of ["a", "b", "c", "a"]) {
    const { chosen, hidden, active } = pathParams(search);
    search = withParams(search, {
      ...legendPathChange(id, chosen, active), path_hide: hidden.filter(item => item !== id),
    });
  }
  assert.equal(search.toString(), "a=1&path_limit=all&path_id=b&path_id=c&path_active=c");
  assert.deepEqual(pathParams(search), { chosen: ["b", "c"], hidden: [], active: "c" });
  assert.equal(withParams(search, { path_id: null, path_active: null }).toString(), "a=1&path_limit=all");
});

test("the tooltip names the fiscal quarter once and chart sentences agree in number", async () => {
  const point = { offset: 0, n: 1, median: ".01", q25: "0", q75: ".02" };
  const row = {
    name: "FY2026 Q2 earnings", date: "2026-04-30", fiscal_year: 2026, fiscal_quarter: 2,
    session: "after_close", windows: { reaction: { value: ".01" } },
    path: [{ offset: 0, value: ".01" }],
  };
  const palette = { up: "#005ccc", down: "#b24500", ink: "#111111", muted: "#666666" };
  await testI18n.changeLanguage("en");
  const tip = eventPathTooltip({ path: [point] }, row, 0, null, null, false, false, "median",
    palette);
  assert.equal(tip.match(/FY2026 Q2/g).length, 1);
  const t = testI18n.t.bind(testI18n);
  assert.match(t("ui.chart.events", { up: 0, count: 1, median: "+1%" }), /of 1 event,/);
  assert.match(t("ui.chart.events", { up: 2, count: 3, median: "+1%" }), /of 3 events,/);
  assert.match(t("ui.chart.path_end", { offset: "R+5", median: "+1%", count: 1 }),
    /^R\+5: median .*\(1 event\)$/);
  assert.match(t("ui.chart.years", { up: 1, count: 1, median: "+1%" }), /of 1 year,/);
  assert.match(t("ui.chart.more_paths", { count: 20 }), /20/);
  await testI18n.changeLanguage("zh");
  assert.match(t("ui.chart.events", { up: 0, count: 1, median: "+1%" }), /0\/1/);
  assert.match(t("ui.chart.path_end", { offset: "R+5", median: "+1%", count: 1 }), /1/);
});


test("all chosen paths stay readable when one is pinned or hovered", () => {
  const chosen = ["a", "b", "c"];
  for (const active of ["c", "other", null]) {
    for (const id of chosen) {
      const { lineStyle, z } = eventPathStyle(id, chosen, active);
      assert.ok(lineStyle.opacity >= 0.5, `${id} stays visible while ${active} is active`);
      assert.ok(lineStyle.width >= 2);
      assert.ok(z > 2);
    }
    assert.equal(eventPathStyle("unselected", chosen, active).lineStyle.opacity, 0.1);
  }
  assert.ok(eventPathStyle("c", chosen, "c").lineStyle.width >
    eventPathStyle("a", chosen, "c").lineStyle.width);
  assert.ok(eventPathStyle("other", chosen, "other").lineStyle.opacity >= 0.5);
});

test("clearing pins and selections restores the corresponding path emphasis", () => {
  const change = legendPathChange("b", ["a", "b"], "b");
  assert.ok(eventPathStyle("a", change.path_id, change.path_active).lineStyle.opacity >= 0.5);
  assert.equal(eventPathStyle("b", change.path_id, change.path_active).lineStyle.opacity, 0.1);
  assert.ok(eventPathStyle("b", [], null).lineStyle.opacity >= 0.5);
  assert.equal(eventPathStyle("b", [], null).lineStyle.width, 1);
});

test("a path without a reaction yet is neither up nor down", async () => {
  const { pathColor } = await load("lib/eventPaths.ts");
  const colors = { up: "blue", down: "orange", none: "gray" };
  const color = (value) => pathColor({ windows: { reaction: { value } } }, colors);
  assert.deepEqual(["0.01", "0", "-0.01", null, undefined].map(color), ["blue", "blue", "orange", "gray", "gray"]);
});
