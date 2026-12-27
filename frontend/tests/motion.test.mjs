import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import { load } from "./load.mjs";

const { MOTION_MS, SETTLE, chartMotion, moving } = await load("lib/motion.ts");
const css = fs.readFileSync(new URL("../src/index.css", import.meta.url), "utf8");

test("motion and the charts move for as long, and along the same curve, as the styles", () => {
  const tokens = Object.fromEntries([...css.matchAll(/--motion-(\w+): (\d+)ms;/g)]
    .map(([, name, ms]) => [name, Number(ms)]));
  assert.deepEqual(tokens, { ...MOTION_MS });
  assert.deepEqual(/--motion-ease: cubic-bezier\(([^)]+)\);/.exec(css)[1].split(",").map(Number), [...SETTLE]);
});

test("motion counts in seconds, ECharts in milliseconds; reduced motion draws a chart at once", () => {
  assert.deepEqual(moving("panel"), { duration: 0.25, ease: [0.2, 0.8, 0.2, 1] });
  const chart = chartMotion("page");
  assert.equal(chart.animation, true);
  assert.equal(chart.animationDuration, 200);
  assert.equal(chart.animationEasing, "cubic-bezier(0.2,0.8,0.2,1)");
  assert.equal(chartMotion("page", true).animation, false);
  assert.equal(chartMotion("page", null).animation, true);
});
