import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const read = (file) => fs.readFileSync(new URL(`../${file}`, import.meta.url), "utf8");
const script = read(`public${/<script src="(\/assets\/start-\d+\.js)">/.exec(read("index.html"))[1]}`);

/** Enough of a page for the script: what fails to load is told to it, and its timers run at once. */
function opened(store = new Map(), blocked = false) {
  const page = { reloads: 0, waits: [], listen: null };
  const storage = { getItem: (key) => { if (blocked) throw new Error("blocked"); return store.get(key) ?? null; },
    setItem: (key, value) => store.set(key, value) };
  const globals = { localStorage: storage, sessionStorage: storage, matchMedia: () => ({ matches: false }), Date, JSON,
    document: { documentElement: { classList: { add() {} } } }, location: { reload: () => { page.reloads += 1; } },
    setTimeout: (run, wait) => { page.waits.push(wait); run(); },
    addEventListener: (name, listener) => { if (name === "error") page.listen = listener; } };
  globals.window = globals;
  vm.runInNewContext(script, globals);
  return { page, fail: (target) => page.listen({ target }) };
}

const element = (tagName, own, inHead = true) => ({ tagName, dataset: {}, closest: () => inHead, ...own });
/** A style sheet whose next ``failures`` requests are dropped as well. */
function sheet(failures, asked) {
  const link = element("LINK", { rel: "stylesheet" });
  link.cloneNode = () => sheet(failures - 1, asked);
  link.replaceWith = (next) => { asked.push(next); if (failures > 0) next.onerror(); };
  return link;
}

test("dropped styles are asked for again after growing pauses, and not for ever", () => {
  for (const [failures, times] of [[0, 1], [2, 3], [99, 4]]) {
    const asked = [];
    const { page, fail } = opened();
    fail(sheet(failures, asked));
    assert.equal(asked.length, times);
    assert.deepEqual(page.waits, [300, 1000, 3000, 10000].slice(0, times));
    assert.equal(page.reloads, 0);
  }
});

test("a dropped entry script opens the page again, at most four times a minute", () => {
  const entry = element("SCRIPT", { type: "module" });
  const store = new Map();
  let reloads = 0;
  for (let load = 0; load < 8; load += 1) {
    const { page, fail } = opened(store);
    fail(entry);
    reloads += page.reloads;
  }
  assert.equal(reloads, 4);
  store.set("iirp.entry-reload", JSON.stringify({ tried: 4, at: Date.now() - 61_000 }));
  const later = opened(store);
  later.fail(entry);
  assert.equal(later.page.reloads, 1, "a minute later it starts anew");
  const blocked = opened(new Map(), true);
  blocked.fail(entry);
  assert.equal(blocked.page.reloads, 0, "never without its count");
});

test("other failures are left to those who asked", () => {
  const { page, fail } = opened();
  fail(element("IMG", {}));
  fail(element("LINK", { rel: "modulepreload" }));
  fail(element("SCRIPT", { type: "module" }, false));
  assert.deepEqual([page.reloads, page.waits], [0, []]);
});
