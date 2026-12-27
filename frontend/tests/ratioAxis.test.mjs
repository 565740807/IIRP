import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { digitsOf, ratioAxis } = await load("lib/ratioAxis.ts");
const { formatSignedRatio } = await load("lib/format.ts");

/** The labels of the ticks the chart draws: every step from the lower bound to the upper. */
function labelsOf(values) {
  const axis = ratioAxis(values);
  const count = Math.round((axis.max - axis.min) / axis.interval);
  const ticks = Array.from({ length: count + 1 }, (_, index) => axis.min + index * axis.interval);
  return ticks.map((tick) => formatSignedRatio(tick, axis.digits));
}

const distinct = (labels) => assert.equal(new Set(labels).size, labels.length, labels.join(" "));

test("axis labels stay distinct from +1% to -1.5%", () => {
  const labels = labelsOf([0, 0.01, 0.004, -0.008, -0.015]);
  distinct(labels);
  assert.deepEqual(labels, ["−1.5%", "−1.0%", "−0.5%", "0.0%", "+0.5%", "+1.0%"]);
});

test("axis labels stay distinct within +-0.3%", () => {
  const labels = labelsOf([-0.003, 0.001, 0.003]);
  distinct(labels);
  assert.deepEqual(labels, ["−0.4%", "−0.2%", "0.0%", "+0.2%", "+0.4%"]);
});

test("axis labels stay distinct within +-20% and keep whole percents", () => {
  const labels = labelsOf([-0.2, 0.05, 0.2]);
  distinct(labels);
  assert.deepEqual(labels, ["−20%", "−10%", "0%", "+10%", "+20%"]);
});

test("decimals follow the step: whole from 1%, one below 1%, two below 0.1%", () => {
  assert.equal(digitsOf(0.1), 0);
  assert.equal(digitsOf(0.01), 0);
  assert.equal(digitsOf(0.005), 1);
  assert.equal(digitsOf(0.001), 1);
  assert.equal(digitsOf(0.0005), 2);
  assert.equal(digitsOf(0.0002), 2);
});

test("a flat or unknown curve still gets an axis, or none", () => {
  distinct(labelsOf([0, 0, 0]));
  assert.equal(ratioAxis([null, null]), null);
});
