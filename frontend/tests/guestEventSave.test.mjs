import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { saveThenAnalyze } = await load("lib/guestEventSave.ts");

function server() {
  const sets = new Map(), analyses = new Map(), calls = { sets: 0, analyses: 0 };
  let fail = null, ids = 0;
  return {
    calls, sets, analyses,
    fail: (kind) => { fail = kind; },
    newId: () => `id-${++ids}`,
    saveSet: async (requestId) => {
      calls.sets += 1;
      if (!sets.has(requestId)) sets.set(requestId, { id: `set-${sets.size + 1}` });
      if (fail === "set-lost") { fail = null; throw new Error("network"); }
      return { set: sets.get(requestId) };
    },
    analyze: async (setId, requestId) => {
      calls.analyses += 1;
      if (fail === "busy") { fail = null; throw new Error("guest.busy"); }
      if (!analyses.has(requestId)) analyses.set(requestId, { analysis_id: `analysis-${analyses.size + 1}`, setId });
      if (fail === "lost") { fail = null; throw new Error("network"); }
      return analyses.get(requestId);
    },
  };
}

for (const failure of ["busy", "lost"]) {
  test(`a retry after the analysis was ${failure === "busy" ? "refused" : "lost"} keeps one list and one analysis`, async () => {
    const api = server(), state = { current: null }, saved = [];
    const run = () => saveThenAnalyze(state, "custom|text|", "5|SPY", api.saveSet,
      (set) => saved.push(set.set.id), api.analyze, api.newId);
    api.fail(failure);
    await assert.rejects(run());
    // The saved list is shown before the analysis answers.
    assert.deepEqual(saved, ["set-1"]);
    const analysis = await run();
    assert.equal(api.calls.sets, 1);
    assert.equal(api.sets.size, 1);
    assert.equal(api.analyses.size, 1);
    assert.deepEqual(analysis, { analysis_id: "analysis-1", setId: "set-1" });
    assert.equal(state.current, null);
  });
}

test("other choices after a refusal ask anew for the same list; another text is another list", async () => {
  const api = server(), state = { current: null };
  const run = (key, choices) => saveThenAnalyze(state, key, choices, api.saveSet, () => {},
    api.analyze, api.newId);
  api.fail("busy");
  await assert.rejects(run("custom|text|", "5|SPY"));
  assert.equal((await run("custom|text|", "3|SPY")).setId, "set-1");
  assert.equal(api.calls.sets, 1);
  await run("custom|other|", "3|SPY");
  assert.equal(api.sets.size, 2);
});

test("a retry after the list's answer was lost saves it under the same request id", async () => {
  const api = server(), state = { current: null };
  const run = () => saveThenAnalyze(state, "custom|text|", "5|SPY", api.saveSet, () => {},
    api.analyze, api.newId);
  api.fail("set-lost");
  await assert.rejects(run());
  await run();
  assert.equal(api.sets.size, 1);
  assert.equal(api.analyses.size, 1);
});
