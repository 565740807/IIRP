import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const {
  RELOAD_PAUSE_MS, chunkUrl, isChunkLoadError, loadedBuild, newerBuild, noteServerBuild,
  reloadOnce, subscribeServerBuild, updateConfirmed,
} = await load("lib/staleBundle.ts");

function memory() {
  const values = new Map();
  return {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, String(value)),
  };
}

test("missing chunks are told apart from other errors", () => {
  for (const message of [
    "Failed to fetch dynamically imported module: http://127.0.0.1/assets/Data-abc.js",
    "error loading dynamically imported module: http://127.0.0.1/assets/Data-abc.js",
    "Importing a module script failed.",
    "Unable to preload CSS for /assets/Data-abc.css",
  ]) assert.equal(isChunkLoadError(new Error(message)), true, message);
  const render = new TypeError("Cannot read properties of undefined (reading 'find')");
  assert.equal(isChunkLoadError(render), false);
  assert.equal(isChunkLoadError(undefined), false);
});

test("a missing chunk reloads once per build", () => {
  const storage = memory();
  let reloads = 0;
  const reload = () => reloads++;
  const start = 1_000_000;
  assert.equal(reloadOnce("assets/index-a.js", () => storage, reload, start), true);
  // Still missing after the reload: the prompt shows instead of a loop.
  const later = start + 10 * RELOAD_PAUSE_MS;
  assert.equal(reloadOnce("assets/index-a.js", () => storage, reload, later), false);
  assert.equal(reloads, 1);
  // A later update is a different build and may reload once again.
  assert.equal(reloadOnce("assets/index-b.js", () => storage, reload, later), true);
  assert.equal(reloads, 2);
});

test("two builds served in turn cannot reload again within a minute", () => {
  const storage = memory();
  let reloads = 0;
  const reload = () => reloads++;
  const start = 1_000_000;
  assert.equal(reloadOnce("assets/index-a.js", () => storage, reload, start), true);
  const soon = start + RELOAD_PAUSE_MS - 1;
  assert.equal(reloadOnce("assets/index-b.js", () => storage, reload, soon), false);
  assert.equal(reloads, 1);
  const after = start + RELOAD_PAUSE_MS;
  assert.equal(reloadOnce("assets/index-b.js", () => storage, reload, after), true);
  assert.equal(reloads, 2);
  // A marker written before the reload time was kept still names its build.
  const old = memory();
  old.setItem("iirp.stale-reload", "assets/index-a.js");
  assert.equal(reloadOnce("assets/index-a.js", () => old, reload, start), false);
  assert.equal(reloadOnce("assets/index-b.js", () => old, reload, start), true);
});

test("no automatic reload without a build name or session storage", () => {
  let reloads = 0;
  assert.equal(reloadOnce(null, () => memory(), () => reloads++), false);
  const blocked = () => { throw new Error("blocked"); };
  assert.equal(reloadOnce("assets/index-a.js", blocked, () => reloads++), false);
  const full = { getItem: () => null, setItem: () => { throw new Error("quota"); } };
  assert.equal(reloadOnce("assets/index-a.js", () => full, () => reloads++), false);
  assert.equal(reloads, 0);
});

test("the loaded build is the entry script index.html names", () => {
  const page = { querySelector: () => ({ src: "http://127.0.0.1:18081/assets/index-Dk3x9.js" }) };
  assert.equal(loadedBuild(page), "assets/index-Dk3x9.js");
  assert.equal(loadedBuild({ querySelector: () => null }), null);
});

test("a different server build is reported once to listeners", () => {
  let calls = 0;
  const stop = subscribeServerBuild(() => calls++);
  assert.equal(newerBuild("assets/index-a.js"), false);
  noteServerBuild(null);
  noteServerBuild("assets/index-a.js");
  assert.equal(newerBuild("assets/index-a.js"), false);
  // The development server loads no built entry script and never prompts.
  assert.equal(newerBuild(null), false);
  noteServerBuild("assets/index-b.js");
  noteServerBuild("assets/index-b.js");
  assert.equal(newerBuild("assets/index-a.js"), true);
  assert.equal(calls, 2);
  stop();
  noteServerBuild("assets/index-c.js");
  assert.equal(calls, 2);
});

test("the failed chunk is read from the error where the browser names it", () => {
  const url = "http://127.0.0.1:18081/assets/Data-abc.js";
  assert.equal(chunkUrl(new TypeError(`Failed to fetch dynamically imported module: ${url}`)), url);
  assert.equal(chunkUrl(new Error("Unable to preload CSS for /assets/Data-abc.css")),
    "/assets/Data-abc.css");
  assert.equal(chunkUrl(new TypeError("Importing a module script failed.")), null);
});

/** A server that answers the probe with `build` and every chunk with `chunk`. */
function server(build, chunk) {
  const asked = [];
  const ask = async (url, method) => {
    asked.push(`${method} ${url}`);
    if (url.startsWith("/api/")) return new Response("{}", { headers: { "X-IIRP-Build": build } });
    return new Response(null, { status: chunk });
  };
  return { ask, asked };
}

test("an update is confirmed only by the server", async () => {
  const error = new TypeError(
    "Failed to fetch dynamically imported module: http://127.0.0.1/assets/Data-abc.js");
  const loaded = "assets/index-loaded.js";
  // The chunk is gone from the same build: confirmed by its 404.
  const gone = server(loaded, 404);
  assert.equal(await updateConfirmed(error, gone.ask, loaded), true);
  assert.deepEqual(gone.asked, [
    "GET /api/v1/diagnostics/policy", "HEAD http://127.0.0.1/assets/Data-abc.js",
  ]);
  // The chunk is there: one request failed on the way, so no reload.
  assert.equal(await updateConfirmed(error, server(loaded, 200).ask, loaded), false);
  // Safari names no chunk: only another build confirms an update.
  const unnamed = new TypeError("Importing a module script failed.");
  assert.equal(await updateConfirmed(unnamed, server(loaded, 404).ask, loaded), false);
  const newer = server("assets/index-newer.js", 200);
  assert.equal(await updateConfirmed(unnamed, newer.ask, loaded), true);
  assert.equal(newer.asked.length, 1);
  noteServerBuild(loaded);
  // The server cannot be reached (restarting): no reload.
  const down = async () => { throw new TypeError("Failed to fetch"); };
  assert.equal(await updateConfirmed(error, down, loaded), false);
});
