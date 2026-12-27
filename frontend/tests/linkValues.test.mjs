import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { eventFilters, unfiltered } = await load("lib/events.ts");
const { isDay, parseRange } = await load("lib/insiderPrefs.ts");
const { tickersOf } = await load("lib/calendarEvents.ts");
const filters = (link) => JSON.parse(JSON.stringify(eventFilters(new URLSearchParams(link))));

test("an event filter the server would refuse counts as none", () => {
  assert.deepEqual(filters("years=5&q=3&session=during&direction=up&macro=exclude&daily_n=10"), {
    daily_n: 10, quarter: 3, recent_years: 5, session: "during", direction: "up", exclude_macro: true });
  for (const link of ["years=50", "years=0", "years=abc", "years=2.5", "q=9", "q=1e0", "session=noon",
    "direction=x", "daily_n=7", "macro=1", ""]) {
    assert.deepEqual(filters(link), { daily_n: 5 }, link);
    assert.equal(unfiltered(eventFilters(new URLSearchParams(link))), true);
  }
  assert.equal(unfiltered(eventFilters(new URLSearchParams("daily_n=3"))), false);
  assert.equal(unfiltered(eventFilters(new URLSearchParams("q=2"))), false);
});

test("a custom range takes calendar days only", () => {
  for (const day of ["2026-02-28", "2028-02-29", "1999-12-31"]) assert.equal(isDay(day), true, day);
  for (const day of ["2026-13-40", "2026-02-30", "0002-05-01", "0202-05-01", "2026-5-1", ""])
    assert.equal(isDay(day), false, day);
  assert.equal(parseRange("2026-02-30..2026-03-01"), null);
});

test("codes separated by spaces or commas are each their own", () => {
  assert.deepEqual(tickersOf("spy QQQ，iwm, spy"), ["SPY", "QQQ", "IWM"]);
  assert.deepEqual(tickersOf(" , "), tickersOf(null));
});
