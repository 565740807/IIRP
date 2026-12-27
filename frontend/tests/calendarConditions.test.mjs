import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

const store = new Map();
globalThis.localStorage = {
  getItem: (key) => (store.has(key) ? store.get(key) : null),
  setItem: (key, value) => store.set(key, String(value)),
  removeItem: (key) => store.delete(key),
};
const { outputFiles } = buildSync({
  stdin: {
    contents: 'export { comingFirst, differsFrom, saveCalendarConditions, savedCalendarConditions, sortOf } from "./lib/calendarEvents";',
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)),
    loader: "ts",
  },
  bundle: true, write: false, platform: "node", format: "esm",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  loader: { ".json": "json" },
});
const { comingFirst, differsFrom, saveCalendarConditions, savedCalendarConditions, sortOf } =
  await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);

test("the calendar page keeps its last conditions beside the monthly and interval pages'", () => {
  assert.equal(savedCalendarConditions(), null);
  saveCalendarConditions({ tickers: ["QQQ", "XLK"], sort: "up", by: "XLK" });
  assert.deepEqual(JSON.parse(store.get("iirp.analysis.conditions.calendar")),
    { tickers: ["QQQ", "XLK"], sort: "up", by: "XLK" });
  assert.deepEqual(savedCalendarConditions(), { tickers: ["QQQ", "XLK"], sort: "up", by: "XLK" });
  store.set("iirp.analysis.conditions.calendar", JSON.stringify({ tickers: ["SPY"], sort: "nonsense" }));
  assert.deepEqual(savedCalendarConditions(), { tickers: ["SPY"], sort: "vol", by: null });
  for (const broken of ["{", "null", JSON.stringify({ tickers: [] }), JSON.stringify({ tickers: [1] })]) {
    store.set("iirp.analysis.conditions.calendar", broken);
    assert.equal(savedCalendarConditions(), null, broken);
  }
});

test("a link without an order shows what begins next; the running windows lead", () => {
  assert.equal(sortOf(null), "next");
  assert.equal(sortOf("nonsense"), "next");
  assert.equal(sortOf("vol"), "vol");
  const event = (key, start, running = false) => ({ key, next: start && { start, running } });
  assert.deepEqual(comingFirst([event("none"), event("late", "2026-12-22"), event("soon", "2026-10-12"),
    event("now", "2026-05-01", true), event("month", "2026-10-01", true)]).map(({ key }) => key),
  ["now", "month", "soon", "late", "none"]);
});

test("restoring is offered only when it would change what the page shows", () => {
  const shown = { tickers: ["SPY", "QQQ", "^GSPC"], sort: "vol", by: "SPY" };
  assert.equal(differsFrom({ tickers: ["SPY", "QQQ", "^GSPC"], sort: "vol", by: null }, shown), false);
  assert.equal(differsFrom({ tickers: ["SPY", "QQQ", "^GSPC"], sort: "vol", by: "SPY" }, shown), false);
  assert.equal(differsFrom({ tickers: ["QQQ"], sort: "vol", by: null }, shown), true);
  assert.equal(differsFrom({ tickers: ["SPY", "QQQ", "^GSPC"], sort: "up", by: null }, shown), true);
  assert.equal(differsFrom({ tickers: ["SPY", "QQQ", "^GSPC"], sort: "vol", by: "QQQ" }, shown), true);
});
