import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const reading = await load("components/insider/chartReading.ts");

const saved = [{ date: "2026-12-17", low: "9", high: "12", close: "10" },
  { date: "2026-12-18", low: "9", high: "12", close: null }, { date: "2026-12-21", low: "8", high: "10", close: "9" }];

test("the session not yet saved is read last and marked provisional", () => {
  const today = { date: "2026-12-22", state: "intraday", complete: false, close: "11" };
  const reads = reading.readings(saved, today);
  assert.deepEqual(reads.map((item) => item.provisional), [false, false, false, true]);
  assert.deepEqual([reads[3].open, reads[3].close, reads[1].close], [null, 11, null]);
  assert.equal(reading.trendTone(reads), "up");
  assert.equal(reading.trendTone(reading.readings(saved, null)), "down");
  assert.equal(reading.trendTone([]), "up");
});

test("a line's last dot sits on the last close and is hollow while provisional", () => {
  const reads = reading.readings([...saved, { date: "2026-12-22", close: null }], null);
  const { markPoint } = reading.lineOf(reads, "#111111", "#ffffff");
  assert.deepEqual(markPoint.data, [{ coord: [2, 9] }]);
  assert.equal(markPoint.itemStyle.color, "#111111");
  const now = reading.readings(saved, { date: "2026-12-22", close: "11" });
  assert.equal(reading.lineOf(now, "#111111", "#ffffff").markPoint.itemStyle.color, "#ffffff");
  assert.equal(reading.lineOf([], "#111111", "#ffffff").markPoint, undefined);
});

test("levels near the prices stay in view, one that would flatten them does not", () => {
  const { data } = reading.reachOf(reading.readings(saved, null), [15, 17, 5, 3]);
  assert.deepEqual(data, [[2, 15], [2, 5]]);
});

test("without volumes there is no volume axis", () => {
  assert.equal(reading.volumeOf(reading.readings(saved, null), { muted: "#666a71" }, 1), null);
});
