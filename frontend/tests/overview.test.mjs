import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

const { outputFiles } = buildSync({
  stdin: { resolveDir: fileURLToPath(new URL("../src", import.meta.url)), loader: "tsx", contents: `
    export { entityTabs, overviewCards } from "./lib/entityExtensions";
    export { createChartState } from "./lib/entityChart";
    export {
      dayPoints, layerSeries, levelLabels, pointsText, trackMarks,
    } from "./components/insider/chartLayers";
  ` },
  bundle: true, write: false, platform: "node", format: "esm",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  banner: { js: `import { createRequire } from "node:module"; const require = createRequire(${JSON.stringify(fileURLToPath(new URL("../package.json", import.meta.url)))});` },
});
const overview = await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);

const card = (id, order) => ({ id, order, node: null });

test("the features' cards come in order, whichever feature gives them", () => {
  const cards = overview.overviewCards([
    { overview: [card("late", 20), card("second", 10)] }, {}, { overview: [card("early", 5)] }]);
  assert.deepEqual(cards.map((item) => item.id), ["early", "second", "late"]);
});

test("a card taking an own block's anchor or another card's fails visibly", () => {
  assert.throws(() => overview.overviewCards([{ overview: [card("chart", 10)] }]),
    /registration_conflict:overview:chart/);
  assert.throws(() => overview.overviewCards([{ overview: [card("mine", 10)] },
    { overview: [card("mine", 20)] }]), /registration_conflict:overview:mine/);
});

test("the features' tabs come in order; a key taken twice or by the page itself fails", () => {
  const tab = (key, order) => ({ key, label: key, order, view: null });
  assert.deepEqual(overview.entityTabs([{ tabs: [tab("news", 40), tab("plain")] }, {},
    { tabs: [tab("shapes", 30)] }]).map((item) => item.key), ["shapes", "news", "plain"]);
  assert.throws(() => overview.entityTabs([{ tabs: [tab("insider")] }]), /conflict:tab:insider/);
  assert.throws(() => overview.entityTabs([{ tabs: [tab("news")] }, { tabs: [tab("news")] }]),
    /conflict:tab:news/);
});

test("the chart widens to a day outside its span, never narrows, and tells only of changes", () => {
  const chart = overview.createChartState();
  let told = 0;
  const stop = chart.subscribe(() => { told += 1; });
  const back = (days) => new Date(Date.now() - days * 86_400_000).toISOString().slice(0, 10);
  chart.reach(back(20));
  assert.deepEqual([chart.get().span, told], ["6m", 0]);
  chart.reach(back(250));
  assert.deepEqual([chart.get().span, told], ["1y", 1]);
  chart.reach(back(4000), ["1m", "3m", "6m", "1y"]);
  assert.deepEqual([chart.get().span, told], ["1y", 1]);
  const lines = [{ date: back(1), label: "x" }];
  chart.draw("a", { lines });
  assert.equal(chart.get().drawings.get("a").lines, lines);
  chart.draw("a", null);
  chart.draw("gone", null);
  assert.deepEqual([chart.get().drawings.size, told], [0, 3]);
  stop();
});

test("chart layers keep what falls on the chart's sessions and drop what does not", () => {
  const dates = ["2026-01-05", "2026-01-06", "2026-01-08"];
  const ink = { up: "blue", down: "orange", neutral: "grey" };
  const [series] = overview.layerSeries([{
    id: "lines", tone: "up",
    segments: [
      { start: { date: "2026-01-05", price: 10 }, end: { date: "2026-01-07", price: 12 } },
      { start: { date: "2026-01-01", price: 9 }, end: { date: "2026-01-06", price: 11 } },
      { start: { date: "2026-01-06", price: 11 }, end: { date: "2026-01-09", price: 13 } },
    ],
    levels: [{ price: 15, label: "top" }],
    areas: [
      { start: "2026-01-06", end: "2026-01-08" },
      { start: "2026-01-06", end: "2026-01-12" },
    ],
  }], dates, ink, 12);
  assert.equal(series.markLine.lineStyle.color, "blue");
  // A day off the sessions sits on the next one.
  assert.deepEqual(series.markLine.data.slice(0, -1),
    [[{ coord: ["2026-01-05", 10] }, { coord: ["2026-01-08", 12] }]]);
  assert.equal(series.markLine.data.at(-1).yAxis, 15);
  assert.deepEqual(series.markArea.data, [[{ xAxis: "2026-01-06" }, { xAxis: "2026-01-08" }]]);
  assert.equal(overview.layerSeries([{ id: "plain" }], [], ink, 12)[0].markLine.lineStyle.color,
    "grey");
});

test("level labels closer than a row share one line on the higher level", () => {
  const ink = { up: "blue", down: "orange", neutral: "grey" };
  // Ten pixels per dollar, $200 at the top of the plot.
  const y = (price) => (200 - price) * 10;
  const layers = [
    { id: "high", tone: "up", levels: [{ price: 193.78, label: "High $193.78" }] },
    { id: "low", tone: "down", levels: [{ price: 193.41, label: "Close $193.41" },
      { price: 190, label: "Low $190" }, { price: 191, label: "" }] },
  ];
  const labels = overview.levelLabels(layers, y, 16, ink);
  assert.deepEqual(labels, [
    [{ text: "High $193.78 · Close $193.41", color: "grey" }],
    [null, { text: "Low $190", color: "orange" }, null],
  ]);
  const [top, bottom] = overview.layerSeries(layers, ["2026-01-05"], ink, 12, labels);
  assert.equal(top.markLine.data[0].label.formatter(), "High $193.78 · Close $193.41");
  assert.deepEqual(bottom.markLine.data[0].label, { show: false });
  // Lines stay where they are; only their labels move.
  assert.deepEqual(bottom.markLine.data.map((line) => line.yAxis), [193.41, 190, 191]);
  // A run of one ink keeps it.
  const same = [{ id: "a", tone: "up", levels: [{ price: 10, label: "A" }, { price: 10.1, label: "B" }] }];
  assert.deepEqual(overview.levelLabels(same, y, 16, ink), [[null, { text: "B · A", color: "blue" }]]);
});

test("level labels a row or more apart keep their own lines", () => {
  const ink = { up: "blue", down: "orange", neutral: "grey" };
  const layers = [{ id: "levels", tone: "down", levels: [{ price: 10, label: "Low $10" },
    { price: 12, label: "High $12" }] }];
  assert.deepEqual(overview.levelLabels(layers, (price) => (20 - price) * 8, 16, ink), [[
    { text: "Low $10", color: "orange" }, { text: "High $12", color: "orange" },
  ]]);
  // Before the price axis is laid out every label is drawn as given.
  assert.deepEqual(overview.levelLabels(layers, () => Number.NaN, 16, ink), [[
    { text: "Low $10", color: "orange" }, { text: "High $12", color: "orange" },
  ]]);
  assert.equal(overview.layerSeries(layers, [], ink, 12)[0].markLine.data[1].label.formatter, "{b}");
});

const SESSIONS = ["2026-10-05", "2026-10-06", "2026-10-07", "2026-10-08", "2026-10-09"];
const point = (date, shape, label, tone = "neutral") => ({ date, shape, tone, label });

test("date points sit on their own sessions; days off the sessions or out of range are not drawn", () => {
  const marks = overview.trackMarks([{ id: "a", points: [
    point("2026-10-06", "square", "On a session", "ok"),
    // A Saturday is not moved to the next session: the feature decides the session.
    point("2026-10-10", "square", "Weekend"),
    point("2026-10-04", "dot", "Before the first"),
    point("2026-10-12", "dot", "After the last"),
    point("2026-10-09", "dot", "Last session"),
  ] }], SESSIONS);
  assert.deepEqual(marks.map((mark) => [mark.date, mark.shape, mark.tone]),
    [["2026-10-06", "square", "ok"], ["2026-10-09", "dot", "neutral"]]);
});

test("one mark per day and shape, from any layer; the day's hover lists every point", () => {
  const layers = [
    { id: "a", points: [point("2026-10-07", "dot", "First"), point("2026-10-07", "dot", "Second"),
      point("2026-10-07", "diamond", "Release", "warn")] },
    { id: "b", points: [point("2026-10-07", "square", "Filing <b>", "ok"),
      point("2026-10-07", "dot", "Third", "ok"), point("2026-10-08", "dot", "Next day")] },
  ];
  const marks = overview.trackMarks(layers, SESSIONS);
  // By day, then square, diamond, dot; a shared mark takes its first point's ink.
  assert.deepEqual(marks.map((mark) => [mark.date, mark.shape, mark.tone, mark.points.length]), [
    ["2026-10-07", "square", "ok", 1], ["2026-10-07", "diamond", "warn", 1],
    ["2026-10-07", "dot", "neutral", 3], ["2026-10-08", "dot", "neutral", 1],
  ]);
  const day = overview.dayPoints(marks, "2026-10-07");
  assert.deepEqual(day.map(({ layer, point }) => [layer, point.label]),
    [[1, "Filing <b>"], [0, "Release"], [0, "First"], [0, "Second"], [1, "Third"]]);
  const text = overview.pointsText("Marked on Oct 7", day, { ok: "#007078", warn: "#58437a", neutral: "#9a9fa5" });
  assert.ok(text.startsWith("Marked on Oct 7<span"));
  assert.ok(text.includes(`color:#007078">■</span> Filing &lt;b&gt;`));
  assert.ok(text.includes("◆</span> Release") && text.includes("●</span> Third"));
  assert.ok(text.includes("text-overflow:ellipsis"));
});

test("without a point drawn there is no track", () => {
  assert.deepEqual(overview.trackMarks([], SESSIONS), []);
  assert.deepEqual(overview.trackMarks([{ id: "levels", levels: [{ price: 1 }] }], SESSIONS), []);
  assert.deepEqual(overview.trackMarks([{ id: "off", points: [point("2026-10-10", "dot", "Sat")] }],
    SESSIONS), []);
  assert.deepEqual(overview.trackMarks([{ id: "a", points: [point("2026-10-06", "dot", "x")] }], []),
    []);
});
