import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { withToday } = await load("lib/todayCandle.ts");
const bars = [{ date: "2026-10-12" }, { date: "2026-10-13" }];
const candle = { date: "2026-10-14", open: "1", high: "2", low: "0.5", close: "1.5", complete: true, state: "intraday" };

test("the session candle follows the saved bars only when it is newer", () => {
  assert.deepEqual(withToday(bars, candle), { dates: ["2026-10-12", "2026-10-13", "2026-10-14"], shown: candle });
  // Once the daily bar of that session is saved, the candle is not drawn again.
  assert.deepEqual(withToday([...bars, { date: "2026-10-14" }], candle).shown, null);
  assert.deepEqual(withToday(bars, null), { dates: ["2026-10-12", "2026-10-13"], shown: null });
});
