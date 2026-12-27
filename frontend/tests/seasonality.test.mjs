import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { estimateKey, tightHeat, upCountOf } = await load("components/company/Seasonality");
const months = (n) => Array.from({ length: 12 }, () => ({ n }));

test("a wide heat writes each month's up count in full", () => {
  // About 530 pixels: 40 per month column.
  assert.equal(upCountOf(months(10), 530), null);
  // Not yet measured.
  assert.equal(upCountOf(months(10), 0), null);
});

test("a narrow heat writes the years up and gives their count once", () => {
  assert.equal(upCountOf(months(10), 400), 10);
  assert.equal(upCountOf(months(7), 400), 7);
  // A month without a complete year does not change the count the others are out of.
  assert.equal(upCountOf([{ n: 0 }, ...months(9).slice(1)], 400), 9);
  // Counts out of different years stay in full, however narrow.
  assert.equal(upCountOf([{ n: 9 }, ...months(10).slice(1)], 400), null);
  assert.equal(upCountOf(months(0), 400), null);
});

test("a heat narrower than a clear figure per month writes its figures tight", () => {
  // The year column takes 48 pixels; 25 per month keeps "−16" clear of its neighbors.
  assert.equal(tightHeat(48 + 12 * 28), false);
  assert.equal(tightHeat(48 + 12 * 28 - 1), true);
  assert.equal(tightHeat(300), true);
  // Not yet measured.
  assert.equal(tightHeat(0), false);
});

test("the month note names the peers' figure only when it is a point or more away", () => {
  const key = (up_chance, peer_up_chance, peer = "sector") =>
    estimateKey({ up_chance, peer_up_chance, peer });
  assert.equal(key(".5000", ".5000"), "ui.entity.overview.estimate_sector_same");
  assert.equal(key(".5099", ".5000"), "ui.entity.overview.estimate_sector_same");
  assert.equal(key(".4901", ".5000", "all"), "ui.entity.overview.estimate_all_same");
  // Exactly one point apart, either way, is apart; decimal steps are not lost to rounding.
  assert.equal(key(".57", ".56"), "ui.entity.overview.estimate_sector");
  assert.equal(key(".56", ".57"), "ui.entity.overview.estimate_sector");
  assert.equal(key(".6800", ".5700", "all"), "ui.entity.overview.estimate_all");
});
