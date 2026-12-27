import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { groupMarks, groupSize, markMode, periodOf } = await load("components/insider/markDensity");

/** Weekday sessions from ``start``, ``count`` of them. */
function sessions(start, count) {
  const days = [];
  const day = new Date(`${start}T00:00:00Z`);
  while (days.length < count) {
    if (day.getUTCDay() % 6) days.push(day.toISOString().slice(0, 10));
    day.setUTCDate(day.getUTCDate() + 1);
  }
  return days;
}
const mark = (date, side = "sell", id = `${side}-${date}`) =>
  ({ id, date, price: 10, side, size: 10, label: id });
// Drawn marks the way the chart counts them: a mark per trade, or a group per side and period.
const drawn = (markers, dates, width) => {
  const mode = markMode(new Set(markers.map((item) => item.date)).size, dates.length, width);
  const count = mode === "trade" ? markers.length
    : groupMarks(markers, mode, dates, width / dates.length).length;
  return { mode, count };
};

test("a few trades over six months keep a triangle each", () => {
  const dates = sessions("2026-04-01", 126);
  const markers = [dates[10], dates[40], dates[41], dates[90]].map((day) => mark(day));
  assert.deepEqual(drawn(markers, dates, 760), { mode: "trade", count: 4 });
  // Two trades on each of 18 sessions still leave most candles clear.
  const some = dates.filter((_, at) => at % 7 === 0)
    .flatMap((day) => [mark(day), mark(day, "sell", `${day}b`)]);
  assert.deepEqual(drawn(some, dates, 600), { mode: "trade", count: 36 });
});

test("a sale every session merges by week over six months and by month over five years", () => {
  const half = sessions("2026-04-01", 126);
  const daily = drawn(half.map((day) => mark(day)), half, 760);
  assert.equal(daily.mode, "week");
  assert.ok(daily.count <= 27 && daily.count < half.length);
  const five = sessions("2021-10-01", 1260);
  const long = drawn(five.map((day) => mark(day)), five, 760);
  assert.equal(long.mode, "month");
  assert.ok(long.count <= 61);
  // Zoomed in to three weeks the candles are wide again: a triangle per trade.
  const first = (count) => {
    const dates = half.slice(0, count);
    return drawn(dates.map((day) => mark(day)), dates, 760);
  };
  assert.equal(first(15).mode, "trade");
  // Between, a mark per side and day.
  assert.equal(first(50).mode, "day");
});

test("groups keep the sides apart and sit mid-period", () => {
  const dates = sessions("2026-10-05", 10);
  const markers = [mark(dates[0]), mark(dates[0], "sell", "second"), mark(dates[3], "buy"),
    mark(dates[6])];
  const groups = groupMarks(markers, "week", dates, 4);
  const ids = (group) => group.members.map((item) => item.id);
  assert.deepEqual(groups.map((group) => [group.side, group.date, ids(group)]), [
    ["sell", "2026-10-07", ["sell-2026-10-05", "second"]],
    ["buy", "2026-10-07", ["buy-2026-10-08"]],
    ["sell", "2026-10-14", ["sell-2026-10-13"]],
  ]);
  assert.equal(groups[0].slot, 20);
  assert.equal(periodOf("2026-10-11", "week"), "2026-10-05");
  assert.equal(periodOf("2026-10-11", "month"), "2026-10");
});

test("a merged mark grows with its trades within its period", () => {
  assert.equal(groupSize(1, 20), 7);
  assert.ok(groupSize(4, 20) > groupSize(2, 20));
  assert.equal(groupSize(64, 20), 14);
  assert.equal(groupSize(64, 9), 7);
});
