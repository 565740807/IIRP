import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { askedFrom, nowShownAs, sameResult, stillAt } = await load("lib/askedFrom.ts");
const at = (path) => { globalThis.window = { location: new URL(path, "http://127.0.0.1") }; };

test("a request opens its result only where it was asked", () => {
  at("/analysis/monthly?id=a&m=3");
  const from = askedFrom();
  assert.equal(stillAt(from), true);
  at("/analysis/monthly?id=a&m=4&t=TEST");
  assert.equal(stillAt(from), true);
  for (const elsewhere of ["/analysis/monthly?id=b", "/analysis/interval?id=a", "/"]) {
    at(elsewhere);
    assert.equal(stillAt(from), false, elsewhere);
  }
  assert.equal(stillAt(undefined), false);
});

test("a result fetched again by itself is the same place, also twice", () => {
  at("/analysis/earnings?a=1");
  const from = askedFrom();
  nowShownAs("1", "2");
  nowShownAs("2", "3");
  at("/analysis/earnings?a=3");
  assert.equal(stillAt(from), true);
  at("/analysis/earnings?a=4");
  assert.equal(stillAt(from), false);
});

test("an id that comes back does not go round in circles", () => {
  nowShownAs("x", "y");
  nowShownAs("y", "x");
  nowShownAs("x", "x");
  assert.equal(sameResult("x", "y"), true);
  assert.equal(sameResult("x", "z"), false);
});
