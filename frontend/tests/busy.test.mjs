import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { BUSY_RETRIES, BUSY_RETRY_MS, databaseBusy, retryQuery, retryQueryDelay, retryQuietly } = await load("lib/busy.ts");
const busy = { status: 503, detail: { code: "http.database_busy", params: {} } };
const timeout = { status: 503, detail: { code: "http.database_timeout", params: {} } };
const missing = { status: 404, detail: { code: "http.not_found", params: {} } };

test("only the server's busy answer counts as a busy database", () => {
  assert.equal(databaseBusy(busy), true);
  assert.equal(databaseBusy({ ...busy, detail: JSON.stringify(busy.detail) }), true);
  for (const error of [timeout, missing, new Error("offline"), null, undefined]) assert.equal(databaseBusy(error), false);
});

test("reads retry a busy database quietly a few times, other failures once", () => {
  for (let failures = 0; failures < BUSY_RETRIES; failures++) {
    assert.equal(retryQuery(failures, busy), true);
    assert.equal(retryQueryDelay(failures, busy), BUSY_RETRY_MS);
  }
  assert.equal(retryQuery(BUSY_RETRIES, busy), false);
  assert.equal(retryQuery(0, missing), true);
  assert.equal(retryQuery(1, missing), false);
  assert.equal(retryQueryDelay(1, missing), 2000);
});

test("background requests report only after a run of busy answers", () => {
  const run = { current: 0 };
  for (let attempt = 0; attempt < BUSY_RETRIES; attempt++) assert.equal(retryQuietly(busy, run), true);
  assert.equal(retryQuietly(busy, run), false);
  assert.equal(retryQuietly(missing, { current: 0 }), false);
});
