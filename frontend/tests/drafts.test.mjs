import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { readDraft, writeDraft } = await load("lib/drafts.ts");

function storage(limit = Infinity) {
  const held = new Map();
  return {
    held, getItem: (key) => held.get(key) ?? null, removeItem: (key) => void held.delete(key),
    setItem: (key, value) => {
      if (value.length > limit) throw new Error("full");
      held.set(key, value);
    },
  };
}

test("a draft is read back in this tab, and an empty one is none", () => {
  globalThis.sessionStorage = storage();
  sessionStorage.setItem("iirp.draft.kept", "before the reload");
  assert.equal(readDraft("kept"), "before the reload");
  writeDraft("kept", "next");
  assert.equal(sessionStorage.getItem("iirp.draft.kept"), "next");
  writeDraft("kept", "");
  assert.equal(sessionStorage.held.size, 0);
  assert.equal(readDraft("kept"), "");
});

test("a text too long to store stays for the visit, and no older one comes back", () => {
  globalThis.sessionStorage = storage(10);
  writeDraft("long", "short");
  writeDraft("long", "much too long to be stored");
  assert.equal(readDraft("long"), "much too long to be stored");
  assert.equal(sessionStorage.getItem("iirp.draft.long"), null);
});

test("without any storage a draft still holds for the visit", () => {
  globalThis.sessionStorage = {
    getItem() { throw new Error("denied"); }, setItem() { throw new Error("denied"); },
    removeItem() { throw new Error("denied"); },
  };
  assert.equal(readDraft("none"), "");
  writeDraft("none", "text");
  assert.equal(readDraft("none"), "text");
});
