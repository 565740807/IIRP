import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { whenQuiet, QUIET_MS, LATEST_MS } = await load("lib/firstScreen.ts");
const { outdated, JUST_READ_MS } = await load("lib/refresh.tsx");

/** A query cache of named reads and a clock moved by hand. */
function setup() {
  const reads = new Map();
  const listeners = new Set();
  const timers = new Map();
  let now = 0;
  let next = 1;
  const change = (key, status, fetchStatus) => {
    reads.set(key, { state: { status, fetchStatus } });
    for (const listener of [...listeners]) listener({ type: "updated" });
  };
  return {
    start: (key) => change(key, "pending", "fetching"),
    end: (key) => change(key, "success", "idle"),
    again: (key) => change(key, "success", "fetching"),
    cache: {
      getAll: () => [...reads.values()],
      subscribe: (listener) => { listeners.add(listener); return () => listeners.delete(listener); },
    },
    clock: {
      set: (run, ms) => { timers.set(next, { run, at: now + ms }); return next++; },
      clear: (timer) => timers.delete(timer),
    },
    move: (ms) => {
      now += ms;
      for (const [id, { run, at }] of [...timers]) if (at <= now && timers.delete(id)) run();
    },
    left: () => [listeners.size, timers.size],
  };
}

test("the first screen is over once no first read has been under way for a while", () => {
  const { start, end, again, cache, clock, move, left } = setup();
  let done = 0;
  whenQuiet(cache, () => { done += 1; }, clock);
  // The page's code is still loading: nothing read yet is not the end.
  move(QUIET_MS * 2);
  assert.equal(done, 0);
  start("board");
  start("company");
  end("board");
  move(QUIET_MS);
  assert.equal(done, 0);
  end("company");
  // A block that reads next, within the pause, belongs to the first screen.
  move(QUIET_MS - 1);
  start("bars");
  move(QUIET_MS);
  assert.equal(done, 0);
  end("bars");
  // Reading shown data again does not hold the wait.
  again("board");
  move(QUIET_MS);
  assert.equal(done, 1);
  assert.deepEqual(left(), [0, 0]);
});

test("a first screen that never ends is over after the longest wait", () => {
  const { start, cache, clock, move, left } = setup();
  let done = 0;
  whenQuiet(cache, () => { done += 1; }, clock);
  start("slow");
  move(LATEST_MS - 1);
  assert.equal(done, 0);
  move(1);
  assert.equal(done, 1);
  assert.deepEqual(left(), [0, 0]);
});

test("an answered ask repeats the reads made with it only when it started a fetch", () => {
  const now = 1_000_000;
  const idle = { sources: { sec: { status: "ok" } } };
  const checking = { sources: { sec: { status: "ok" }, market: { status: "checking" } } };
  assert.equal(outdated(idle, now - 500, now), false);
  assert.equal(outdated(idle, now - JUST_READ_MS - 1, now), true);
  assert.equal(outdated(checking, now - 500, now), true);
});
