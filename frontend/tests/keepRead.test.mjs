import assert from "node:assert/strict";
import test from "node:test";
import { load } from "./load.mjs";

const { keepAcross } = await load("lib/keepRead");
const last = (...queryKey) => ({ queryKey });

test("the last answer stays while only what may change has changed", () => {
  const keep = keepAcross(["insider-bars", "TEST", "2026-04-09", "v2"], 2, 3);
  assert.equal(keep("bars", last("insider-bars", "TEST", "2025-10-09", "v1")), "bars");
  assert.equal(keep("bars", last("insider-bars", "DEMO", "2026-04-09", "v2")), undefined);
  assert.equal(keep(undefined, undefined), undefined);
});

test("a part nobody named is about something else, also one added to the key later", () => {
  assert.equal(keepAcross(["bars", "TEST", "1d"], 2)("bars", last("bars", "TEST", "1w", "adjusted")), undefined);
  assert.equal(keepAcross(["bars", undefined, "1d"], 2)("bars", last("bars", "TEST", "1d")), undefined);
  assert.equal(keepAcross(["state", "down"])(1, last("state", "down")), 1);
});

test("places count from the end too, after a shared start of the key", () => {
  const keep = keepAcross(["company", "a1", "trades", "page", { side: "buy" }, "c2"], -2, -1);
  assert.equal(keep("rows", last("company", "a1", "trades", "page", {}, null)), "rows");
  assert.equal(keep("rows", last("company", "a2", "trades", "page", {}, null)), undefined);
});

test("a filter in the key keeps the answer across its named fields only", () => {
  const keep = keepAcross(["reports", { person: "p1", limit: 50, cursor: "c" }], "cursor", "direction");
  assert.equal(keep("rows", last("reports", { person: "p1", limit: 50, direction: "buy" })), "rows");
  assert.equal(keep("rows", last("reports", { person: "p2", limit: 50, cursor: "c" })), undefined);
  assert.equal(keep("rows", last("reports", { limit: 50, cursor: "c" })), undefined);
});
