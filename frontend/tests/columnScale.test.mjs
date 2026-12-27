import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";
const { columnScale, nameStep, namedColumns } = await load("lib/columnScale.ts");
const order = (names) => [...names].sort((a, b) => a - b);

test("the scale always holds zero and gives places from the top", () => {
  const mixed = columnScale([0.2, null, -0.1]);
  assert.equal(mixed.at(0.2), 0);
  assert.equal(Math.round(mixed.at(-0.1)), 100);
  assert.ok(Math.abs(mixed.zero - 200 / 3) < 1e-9);
  assert.equal(columnScale([3, 8]).zero, 100);
  assert.equal(columnScale([-3]).zero, 0);
  // Nothing, or only zeros: no division by zero.
  assert.equal(columnScale([]).zero, 0);
  assert.equal(columnScale([0, null]).at(0), 0);
});

test("names thin out in narrow columns and the chosen one keeps its own", () => {
  assert.equal(nameStep(40, 30), 1);
  assert.equal(nameStep(12, 30), 3);
  assert.equal(nameStep(0, 30), 1);
  assert.deepEqual(order(namedColumns(5, 1)), [0, 1, 2, 3, 4]);
  assert.deepEqual(order(namedColumns(10, 3)), [0, 3, 6, 9]);
  // Column 4 is chosen: its neighbors 3 and 6 are too near.
  assert.deepEqual(order(namedColumns(10, 3, [4])), [0, 4, 9]);
  assert.deepEqual(order(namedColumns(3, 5, [7])), [0]);
});
