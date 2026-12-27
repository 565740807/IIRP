import assert from "node:assert/strict";
import { mock, test } from "node:test";
import { load } from "./load.mjs";

const { BATCH, WAIT_MS, quoteRequests } = await load("lib/quoteRequests.ts");

function setup() {
  mock.timers.enable({ apis: ["setTimeout"] });
  const posts = [];
  const subscribe = quoteRequests(async (symbols) => { posts.push(symbols); });
  const listener = (symbols) => {
    const seen = { done: 0, failed: 0 };
    return { seen, subscriber: { symbols, done: () => seen.done++, failed: () => seen.failed++ } };
  };
  return { posts, subscribe, listener };
}

// Lets the awaited POSTs and the notifications after them run. A timer set while the mock
// clock moves runs at the next move, so a refresh point and the request after it are two.
const settle = () => new Promise((resolve) => setImmediate(resolve));
const run = async (ms) => { mock.timers.tick(ms); await settle(); };

test("parts that load at different moments share one request", async (t) => {
  t.after(() => mock.timers.reset());
  const { posts, subscribe, listener } = setup();
  const rail = listener(["AAPL", "MSFT"]);
  const page = listener(["MSFT", "NVDA"]);
  subscribe(rail.subscriber, 30);
  await run(400);
  subscribe(page.subscriber, 30);
  await run(WAIT_MS - 400 - 1);
  assert.equal(posts.length, 0);
  await run(1);
  assert.deepEqual(posts, [["AAPL", "MSFT", "NVDA"]]);
  assert.deepEqual([rail.seen.done, page.seen.done], [1, 1]);
  // One request per refresh point, with every code.
  await run(30_000);
  await run(0);
  assert.deepEqual(posts, [["AAPL", "MSFT", "NVDA"], ["AAPL", "MSFT", "NVDA"]]);
});

test("a request restarts the refresh timer, so a page opened near a refresh point adds none",
  async (t) => {
  t.after(() => mock.timers.reset());
  const { posts, subscribe, listener } = setup();
  subscribe(listener(["AAPL"]).subscriber, 30);
  await run(WAIT_MS);
  // The next page opens a second and a half before the refresh point.
  await run(28_500);
  const stop = subscribe(listener(["NVDA"]).subscriber, 30);
  await run(WAIT_MS);
  assert.deepEqual(posts.at(-1), ["AAPL", "NVDA"]);
  // The next refresh point is a whole period after that request.
  await run(30_000 - 1);
  assert.equal(posts.length, 2);
  await run(1);
  await run(0);
  assert.equal(posts.length, 3);
  // A part that leaves is no longer asked for.
  stop();
  await run(30_000);
  await run(0);
  assert.deepEqual(posts.at(-1), ["AAPL"]);
});

test("a part that adds no new code waits for the refresh point; a retry does not",
  async (t) => {
  t.after(() => mock.timers.reset());
  const { posts, subscribe, listener } = setup();
  subscribe(listener(["AAPL", "MSFT"]).subscriber, 30);
  await run(WAIT_MS);
  // A stock header that loads later, for a code already asked for.
  subscribe(listener(["AAPL"]).subscriber, 30);
  await run(WAIT_MS);
  assert.equal(posts.length, 1);
  await run(30_000 - WAIT_MS);
  await run(0);
  assert.deepEqual(posts, [["AAPL", "MSFT"], ["AAPL", "MSFT"]]);
  subscribe(listener(["AAPL"]).subscriber, 30, true);
  await run(0);
  assert.equal(posts.length, 3);
});

test("more than one batch of codes goes out in batches", async (t) => {
  t.after(() => mock.timers.reset());
  const { posts, subscribe, listener } = setup();
  const many = Array.from({ length: BATCH + 5 },
    (_, index) => `T${String(index).padStart(3, "0")}`);
  subscribe(listener(many).subscriber, 30);
  await run(WAIT_MS);
  assert.deepEqual(posts.map((symbols) => symbols.length), [BATCH, 5]);
});

test("nothing is asked once every part has left", async (t) => {
  t.after(() => mock.timers.reset());
  const { posts, subscribe, listener } = setup();
  const stop = subscribe(listener(["AAPL"]).subscriber, 30);
  await run(WAIT_MS);
  stop();
  for (let step = 0; step < 4; step++) await run(30_000);
  assert.equal(posts.length, 1);
});

test("only a part with a code asked for anew hears back; a refresh point reaches every part",
  async (t) => {
  t.after(() => mock.timers.reset());
  const { posts, subscribe, listener } = setup();
  const rail = listener(["AAPL", "MSFT"]);
  subscribe(rail.subscriber, 30);
  let feed = listener(["NVDA"]);
  let stop = subscribe(feed.subscriber, 30);
  await run(WAIT_MS);
  assert.deepEqual([rail.seen.done, feed.seen.done], [1, 1]);
  // The page scrolls five new stocks into view, one batch at a time: five requests, each
  // carrying the panel's codes too, but none asks for them anew.
  const heard = [];
  for (let step = 0; step < 5; step++) {
    stop();
    feed = listener([`N${step}`, "NVDA"]);
    stop = subscribe(feed.subscriber, 30);
    await run(WAIT_MS);
    heard.push(feed.seen.done);
  }
  assert.equal(posts.length, 6);
  assert.ok(posts.every((symbols) => symbols.includes("AAPL") && symbols.includes("MSFT")));
  assert.deepEqual(heard, [1, 1, 1, 1, 1]);
  assert.equal(rail.seen.done, 1);
  // The refresh point asks for every code again, so the panel hears back once.
  await run(30_000);
  await run(0);
  assert.equal(posts.length, 7);
  assert.deepEqual([rail.seen.done, feed.seen.done], [2, 2]);
  // A code new to the panel itself (a stock scrolled into the panel) reaches it at once.
  const wider = listener(["AAPL", "MSFT", "TSLA"]);
  subscribe(wider.subscriber, 30);
  await run(WAIT_MS);
  assert.equal(posts.length, 8);
  assert.deepEqual([wider.seen.done, rail.seen.done, feed.seen.done], [1, 2, 2]);
});

test("a failed request reaches every part in it; the next success reaches them again",
  async (t) => {
  t.after(() => mock.timers.reset());
  mock.timers.enable({ apis: ["setTimeout"] });
  const posts = [];
  let failing = false;
  const subscribe = quoteRequests(async (symbols) => {
    posts.push(symbols);
    if (failing) throw new Error("offline");
  });
  const seen = (symbols) => {
    const counts = { done: 0, failed: 0 };
    return { counts, subscriber: { symbols, done: () => counts.done++,
      failed: () => counts.failed++ } };
  };
  const rail = seen(["AAPL"]);
  subscribe(rail.subscriber, 30);
  await run(WAIT_MS);
  failing = true;
  subscribe(seen(["NVDA"]).subscriber, 30);
  await run(WAIT_MS);
  // The panel's code was in the failed batch, so the panel hears of the failure.
  assert.deepEqual(rail.counts, { done: 1, failed: 1 });
  failing = false;
  subscribe(seen(["TSLA"]).subscriber, 30);
  await run(WAIT_MS);
  // The panel still shows the failure, so the next success reaches it though its code is
  // not new.
  assert.equal(posts.length, 3);
  assert.deepEqual(rail.counts, { done: 2, failed: 1 });
});

test("only a request a person asks for is manual", async (t) => {
  t.after(() => mock.timers.reset());
  mock.timers.enable({ apis: ["setTimeout"] });
  const sent = [];
  const subscribe = quoteRequests(async (symbols, manual) => { sent.push(manual); });
  subscribe({ symbols: ["AAPL"], done: () => {}, failed: () => {} }, 30);
  await run(WAIT_MS);
  // The retry button of a part.
  subscribe({ symbols: ["AAPL"], done: () => {}, failed: () => {} }, 30, true);
  await run(0);
  // The next refresh point is the page's own again.
  await run(30_000);
  await run(0);
  assert.deepEqual(sent, [false, true, false]);
});

test("Nasdaq members merge into existing batches without changing the inquiry cadence", async (t) => {
  t.after(() => mock.timers.reset());
  const { posts, subscribe, listener } = setup();
  const members = Array.from({ length: 101 }, (_, index) => `ND${index}`);
  subscribe(listener(["XLK", "XLV", members[0]]).subscriber, 30);
  const stop = subscribe(listener(members).subscriber, 30);
  await run(WAIT_MS);
  assert.equal(posts.length, 1);
  assert.equal(posts[0].length, 103);
  await run(30_000);
  await run(0);
  assert.equal(posts.length, 2);
  assert.ok(posts.every(chunk => chunk.length <= BATCH));
  stop();
  await run(30_000);
  await run(0);
  assert.deepEqual(posts.at(-1), ["ND0", "XLK", "XLV"]);
});
