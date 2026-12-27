import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const strip = await load("components/home/IndexStrip.tsx");

test("the index tiles take one row while each has its room, else as few rows as hold them", () => {
  assert.equal(strip.rowLength(8, 1684), 8);
  assert.equal(strip.rowLength(8, 1094), 8);
  assert.equal(strip.rowLength(8, 900), 4);
  assert.equal(strip.rowLength(13, 1094), 7);
  assert.equal(strip.rowLength(1, 300), 1);
  assert.equal(strip.rowLength(3, 90), 1);
});
