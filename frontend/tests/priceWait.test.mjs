import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const {
  PRICE_WAIT_MS, SLOW_PRICE_POLL_MS, advancePriceWait, followUpInterval, waitLeft,
} = await load("lib/priceWait.ts");

test("a wait for quotes or prices runs out after the limit", () => {
  assert.equal(waitLeft(1_000, 1_000), PRICE_WAIT_MS);
  assert.equal(waitLeft(1_000, 1_000 + PRICE_WAIT_MS - 1), 1);
  assert.equal(waitLeft(1_000, 1_000 + PRICE_WAIT_MS), 0);
  assert.equal(waitLeft(1_000, 1_000 + 10 * PRICE_WAIT_MS), 0);
});

test("pages re-read quickly only while a wait lasts", () => {
  assert.equal(followUpInterval(true, false, 3000, 60_000), 3000);
  // Stalled windows continue with a controlled slow re-read.
  assert.equal(followUpInterval(true, true, 3000, 60_000), 60_000);
  assert.equal(followUpInterval(true, true, 3000, SLOW_PRICE_POLL_MS), 30_000);
  assert.equal(followUpInterval(false, false, 3000, false), false);
  assert.equal(followUpInterval(false, false, 3000, 60_000), 60_000);
});

test("only price progress resets the stall deadline within the same query", () => {
  const initial = advancePriceWait(null, true, "DEMO|5", 0, 1000);
  assert.equal(advancePriceWait(initial, true, "DEMO|5", 0, 100_000), initial);
  const progressed = advancePriceWait(initial, true, "DEMO|5", 1, 100_000);
  assert.equal(waitLeft(progressed.since, 150_000), 70_000);
  assert.equal(advancePriceWait(progressed, true, "DEMO|5", 0, 200_000), progressed);
  assert.equal(waitLeft(progressed.since, 220_000), 0);
});

test("a new ticker set, window size or filter starts a fresh wait", () => {
  const expired = advancePriceWait(null, true, "DEMO|5", 0, 0);
  for (const scope of ["OTHER|5", "DEMO|10", "DEMO|5|buys"]) {
    const next = advancePriceWait(expired, true, scope, 0, 150_000);
    assert.equal(waitLeft(next.since, 150_000), PRICE_WAIT_MS);
  }
  assert.equal(advancePriceWait(expired, false, "DEMO|5", 0, 150_000), null);
  const resumed = advancePriceWait(null, true, "DEMO|5", 0, 160_000);
  assert.equal(resumed.since, 160_000);
});

const { trackStockWaits, restartStockWaits } = await load("lib/priceWait.ts");
const stock = (symbol, status) => ({
  symbol, waiting: status === "fetching", ready: status === "ready",
});

test("visible stocks changing keep each waiting stock's clock", () => {
  const clocks = new Map();
  assert.equal(trackStockWaits(clocks, 5, [stock("A", "fetching")], 0), PRICE_WAIT_MS);
  // Scrolling adds B and later drops A; A's wait still counts from the start.
  trackStockWaits(clocks, 5, [stock("A", "fetching"), stock("B", "fetching")], 60_000);
  assert.equal(trackStockWaits(clocks, 5, [stock("B", "fetching")], 90_000), 180_000);
  assert.equal(trackStockWaits(clocks, 5, [stock("A", "fetching")], 130_000), PRICE_WAIT_MS);
  // The stall holds only once every shown stock has waited the full limit.
  const both = [stock("A", "fetching"), stock("B", "fetching")];
  assert.equal(trackStockWaits(clocks, 5, both, 130_000), 180_000);
  assert.equal(trackStockWaits(clocks, 5, [], 130_000), null);
  // Another n waits separately.
  assert.equal(trackStockWaits(clocks, 10, [stock("A", "fetching")], 130_000), 250_000);
});

test("a stock becoming ready restarts the others; a failure does not", () => {
  const clocks = new Map();
  trackStockWaits(clocks, 5, [stock("A", "fetching"), stock("B", "fetching")], 0);
  assert.equal(trackStockWaits(clocks, 5, [stock("A", "unavailable")], 100_000), null);
  assert.equal(trackStockWaits(clocks, 5, [stock("B", "fetching")], 100_000), PRICE_WAIT_MS);
  trackStockWaits(clocks, 5, [stock("C", "fetching")], 100_000);
  // B seen ready, here without C, is progress for C.
  trackStockWaits(clocks, 5, [stock("B", "ready")], 150_000);
  assert.equal(trackStockWaits(clocks, 5, [stock("C", "fetching")], 200_000), 270_000);
  // Repeated ready responses are not new progress.
  trackStockWaits(clocks, 5, [stock("B", "ready")], 260_000);
  assert.equal(trackStockWaits(clocks, 5, [stock("C", "fetching")], 260_000), 270_000);
  restartStockWaits(clocks, 5, ["C"], 300_000);
  assert.equal(trackStockWaits(clocks, 5, [stock("C", "fetching")], 300_000), 420_000);
});
