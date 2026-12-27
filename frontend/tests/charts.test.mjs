import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const [ticks, unit, read, bars, spark, range, box] = await Promise.all(["lib/chartTicks.ts",
  "lib/chartUnit.ts", "lib/chartRead.ts", "components/ui/bars.tsx",
  "components/ui/sparkline.tsx", "components/ui/range-bar.tsx", "components/ui/box-bar.tsx"]
  .map((entry) => load(entry)));

/** Weekdays from a date, as the charts' sessions. */
function weekdays(from, count) {
  const days = [];
  for (const day = new Date(`${from}T00:00:00Z`); days.length < count; day.setUTCDate(day.getUTCDate() + 1))
    if (day.getUTCDay() % 6) days.push(day.toISOString().slice(0, 10));
  return days;
}
const named = (days, width) => days.filter((_, index) => ticks.dayTick(days, index, days.length, width))
  .map((day) => ticks.dayTickText(day, days.length));

test("a date axis names the finest periods that fit: days, months, quarters, years", () => {
  assert.equal(named(weekdays("2026-11-23", 21), 400).length, 4);
  assert.deepEqual(named(weekdays("2025-10-06", 126), 400), ["Nov", "Dec", "2026", "Feb", "Mar"]);
  const years = weekdays("2022-06-01", 1100);
  assert.deepEqual(named(years, 400), ["2023", "2024", "2025", "2026"]);
  assert.deepEqual(named(years, 900).slice(0, 4), ["Jul", "Oct", "2023", "Apr"]);
});

test("an axis of offsets names whole steps, with zero among them", () => {
  const offsets = Array.from({ length: 71 }, (_, index) => index - 10);
  const axis = ticks.axisTicks(offsets, () => 400);
  assert.deepEqual(offsets.filter((_, index) => axis.interval(index)), [-10, 0, 10, 20, 30, 40, 50, 60]);
  assert.equal(axis.formatter("-10"), "−10");
});

test("an axis of a few weeks names its first and last day and some between", () => {
  const named = (count, width) => {
    const days = Array.from({ length: count }, (_, index) => `2027-03-${String(index + 1).padStart(2, "0")}`);
    const axis = ticks.axisTicks(days, () => width);
    return days.flatMap((_, index) => axis.interval(index) ? [index] : []);
  };
  assert.deepEqual(named(1, 600), [0]);
  assert.deepEqual(named(6, 600), [0, 1, 2, 3, 4, 5]);
  assert.deepEqual(named(20, 600), [0, 3, 6, 10, 13, 16, 19]);
  assert.deepEqual(named(20, 130), [0, 10, 19]);
});

test("each unit writes its numbers, and an axis enough decimals to tell its ticks apart", () => {
  assert.equal(unit.unitFormat("ratio")(-0.0123), "−1.23%");
  assert.equal(unit.unitFormat("percent")(1.234, 1), "+1.2%");
  assert.equal(unit.unitFormat("level")(1.5), "1.50");
  assert.equal(unit.unitFormat("count")(1240), "1,240");
  assert.deepEqual([["ratio", 0.01], ["ratio", 0.005], ["percent", 5], ["percent", 0.5], ["level", 0.1]]
    .map(([name, step]) => unit.unitDigits(name, step)), [0, 1, 0, 1, 1]);
});

test("a number that is not there is never zero", () => {
  assert.deepEqual([null, undefined, "", "x", "0", 0, "1.5"].map(unit.known),
    [null, null, null, null, 0, 0, 1.5]);
});

test("a tap picks the nearest mark within a fingertip", () => {
  const marks = [{ id: "a", x: 10, y: 10 }, { id: "b", x: 30, y: 10 }];
  assert.equal(read.nearestMark(marks, 22, 12).id, "b");
  assert.equal(read.nearestMark(marks, 80, 10), null);
});

test("bars reach half the track from a middle zero, the whole from the left, never past it", () => {
  assert.equal(bars.barLength(-0.02, 0.04, "center"), 25);
  assert.equal(bars.barLength(3, 4, "start"), 75);
  assert.equal(bars.barLength(9, 4, "center"), 50);
  assert.equal(bars.barLength(0, 0, "center"), 0);
});

test("a sparkline keeps inside its box, flat in the middle and empty with one price", () => {
  assert.equal(spark.sparkPoints([1, 3, 2], 24), "0.0,22.0 50.0,2.0 100.0,12.0");
  assert.equal(spark.sparkPoints([5, 5], 24), "0.0,12.0 100.0,12.0");
  assert.equal(spark.sparkPoints([5], 24), "");
});

test("a value beyond a range stays at its edge, and a range without width puts it in the middle", () => {
  assert.deepEqual([90, 94, 100, 106, 200].map((value) => range.placeIn(value, 94, 106)), [0, 0, 0.5, 1, 1]);
  assert.equal(range.placeIn(5, 5, 5), 0.5);
});

test("rows of boxes share an axis from the lowest to the highest end with zero in it", () => {
  const row = (low, high) => ({ low, q1: low, median: low, q3: high, high });
  assert.deepEqual(box.boxDomain([row(0.02, 0.1), row(0.05, 0.3)]), [0, 0.3]);
  assert.deepEqual(box.boxDomain([row(-0.2, -0.1), row(null, null)]), [-0.2, 0]);
});

test("an axis of month ends over ten years names the years, not a month of each", () => {
  const ends = Array.from({ length: 130 }, (_, index) =>
    new Date(Date.UTC(2016, index + 1, 0)).toISOString().slice(0, 10));
  const { interval, formatter } = ticks.axisTicks(ends, () => 700);
  assert.deepEqual(ends.filter((_, index) => interval(index)).map(formatter),
    ["2017", "2018", "2019", "2020", "2021", "2022", "2023", "2024", "2025", "2026"]);
});
