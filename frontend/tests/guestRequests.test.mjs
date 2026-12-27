import assert from "node:assert/strict";
import test from "node:test";
import { load } from "./load.mjs";

// A guest's request for work is waited for until it ends, by reading its state again and again.
const { guestRequests } = await load("lib/guestRequests");
const json = (body, status = 200, headers = {}) => new Response(JSON.stringify(body),
  { status, headers: { "Content-Type": "application/json", ...headers } });

/** The wait's answer when its reads bring ``answers`` in turn (the last one stays). */
async function waited(answers) {
  const kept = { fetch: globalThis.fetch, window: globalThis.window };
  let reads = 0;
  globalThis.window = { setTimeout: (run) => setTimeout(run, 0), clearTimeout };
  globalThis.fetch = async () => {
    const answer = answers[Math.min(reads, answers.length - 1)];
    reads += 1;
    if (answer instanceof Error) throw answer;
    return json(answer.body, answer.status);
  };
  try {
    const response = await guestRequests.onResponse({ request: new Request("http://iirp.test/api"),
      response: json({ id: "r1", status: "queued" }, 202, { "X-IIRP-Guest-Request": "r1" }) });
    return { status: response.status, body: await response.json(), reads };
  } finally {
    Object.assign(globalThis, kept);
  }
}

const running = { status: 200, body: { id: "r1", status: "running" } };
const done = { status: 200, body: { id: "r1", status: "done", reply: { prices: 3 } } };
const down = { status: 503, body: { detail: "down" } };

test("a read that fails while the server is busy or restarts does not end the wait", async () => {
  const { status, body } = await waited([running, down, new TypeError("fetch failed"), running, done]);
  assert.equal(status, 200);
  assert.deepEqual(body, { prices: 3 });
});

test("a server that stays away ends the wait with its answer", async () => {
  const { status, reads } = await waited([running, down]);
  assert.equal(status, 503);
  assert.ok(reads < 20);
});

test("a request that is gone or refused is told at once", async () => {
  assert.deepEqual((await waited([running, { status: 404, body: { detail: "gone" } }])).status, 404);
  const refused = await waited([{ status: 200, body: { id: "r1", status: "refused", message: "no" } }]);
  assert.deepEqual([refused.status, refused.body], [409, { detail: "no" }]);
});
