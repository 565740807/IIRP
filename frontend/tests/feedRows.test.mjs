import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { feedRows, rowTrades } = await load("lib/feedRows.ts");

const sale = (id, owners, more = {}) => ({ id, owner_ids: owners, transaction_date: "2026-12-18", table: "I", code: "S", currency: "USD", ...more });
const line = (id, owners, rows, more = {}) => ({ id, owners: owners.map((owner) => ({ id: owner, name: owner, roles: [] })),
  transaction_date: "2026-12-18", summary: [{ table: "I", code: "S", currency: "USD", rows }], rows, ...more });
const group = (more) => ({ id: "g", revision_id: "r", transactions: [], trader_groups: [], next_trader_cursor: null, ...more });

test("a group gives one row per filer and action; the last says when the server left some out", () => {
  const rows = feedRows([group({ trader_groups: [line("a", ["1"], 1), line("b", ["2"], 1)], next_trader_cursor: "g:20" })]);
  assert.deepEqual(rows.map(({ id, priceKey, more }) => [id, priceKey, more]), [["g:a", "r:a", false], ["g:b", "r:b", true]]);
});

test("a trade dated after its filing is marked on its row", () => {
  const anomaly = { transaction_date: "2026-12-18", accepted_date: "2026-12-01" };
  const [first, second] = feedRows([group({ transactions: [sale("t", ["1"], { date_anomaly: anomaly })],
    trader_groups: [line("a", ["1"], 1), line("b", ["1"], 1, { transaction_date: "2026-12-17" })] })]);
  assert.deepEqual(first.anomaly, anomaly);
  assert.equal(second.anomaly, undefined);
});

test("a row finds its trades among the group's; joint filers in any order", () => {
  const [row] = feedRows([group({ transactions: [sale("t1", ["2", "1"]), sale("t2", ["1", "2"]), sale("other", ["1"]),
    sale("bought", ["1", "2"], { code: "P" })], trader_groups: [line("a", ["1", "2"], 2)] })]);
  assert.deepEqual(rowTrades(row).map(({ id }) => id), ["t1", "t2"]);
});

test("a row whose trades did not all come, or cannot be told apart, has them read", () => {
  const [missing] = feedRows([group({ transactions: [sale("t1", ["1"])], trader_groups: [line("a", ["1"], 2)] })]);
  assert.equal(rowTrades(missing), null);
  const [unclear] = feedRows([group({ transactions: [sale("t1", ["1"]), sale("t2", ["1"])], trader_groups: [line("a", ["1"], 1)] })]);
  assert.equal(rowTrades(unclear), null);
});
