import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { linkedValue, withChoice, withLinked } = await load("lib/urlChoice.ts");
const { menuTarget } = await load("lib/menuKeys.ts");

test("a default the link states stays while the browser remembers another choice", () => {
  // Remembered 90 days, link days=30: the link keeps 30 so the remembered value cannot take over.
  assert.equal(linkedValue("30", "30", "90"), "30");
  // Nothing remembered, or the default remembered: the plain link leaves the default out.
  assert.equal(linkedValue("30", "30", null), null);
  assert.equal(linkedValue("30", "30", "30"), null);
  assert.equal(linkedValue("30", "30"), null);
  // Any other value is always written.
  assert.equal(linkedValue("90", "30", null), "90");
  assert.equal(linkedValue("7", "30", "90"), "7");
  const link = new URLSearchParams("days=30&tab=large_buys");
  assert.equal(withLinked(link, "days", linkedValue("30", "30", "90")).toString(), "days=30&tab=large_buys");
  assert.equal(withLinked(link, "days", linkedValue("30", "30", null)).toString(), "tab=large_buys");
  assert.equal(withLinked(new URLSearchParams(), "index", "sp500").toString(), "index=sp500");
});

test("old home links drop the default type and order", () => {
  const old = new URLSearchParams("index=all&filter=focus&order=accepted");
  const tidy = withChoice(withChoice(old, "filter", "focus", "focus"), "order", "accepted", "accepted");
  assert.equal(tidy.toString(), "index=all");
  const chosen = withChoice(withChoice(old, "filter", "all", "focus"), "order", "transaction", "accepted");
  assert.equal(chosen.toString(), "index=all&filter=all&order=transaction");
});

test("arrow keys step through a facet's choices and wrap; Home and End jump", () => {
  assert.equal(menuTarget("ArrowDown", 0, 3), 1);
  assert.equal(menuTarget("ArrowDown", 2, 3), 0);
  assert.equal(menuTarget("ArrowUp", 0, 3), 2);
  assert.equal(menuTarget("ArrowRight", 1, 3), 2);
  assert.equal(menuTarget("ArrowLeft", 1, 3), 0);
  assert.equal(menuTarget("Home", 2, 3), 0);
  assert.equal(menuTarget("End", 0, 3), 2);
  // From outside the choices the first step lands on an end.
  assert.equal(menuTarget("ArrowDown", -1, 3), 0);
  assert.equal(menuTarget("ArrowUp", -1, 3), 2);
  assert.equal(menuTarget("Enter", 1, 3), null);
  assert.equal(menuTarget("ArrowDown", -1, 0), null);
});
