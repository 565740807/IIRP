import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { draftKey, draftChanges, applyDraft } = await load("lib/earningsDraft.ts");
const yahoo = { ticker: "TEST", date: "2026-10-21", session: "unknown", date_source: "yahoo", source_keys: ["TEST:yahoo:2026-10-21"] };
const sec = { ...yahoo, date: "2026-10-22", session: "after_close", date_source: "sec", accession: "filing", source_keys: ["filing"], header_status: "verified", announced_at: "2026-10-22T16:41:00-04:00", uncertain: false };
const merged = { ...sec, date_source: "sec_yahoo", source_keys: ["filing", ...yahoo.source_keys] };

test("provider aliases keep edits and removal across merging, independent of edited dates", () => {
  for (const secFirst of [false, true]) {
    const aliases = new Map();
    if (secFirst) draftKey(sec, aliases);
    const old = draftKey(yahoo, aliases);
    const edits = [{ key: old, change: { date: "2024-01-02", fiscal_year: 2023, fiscal_quarter: 4, earnings: { eps_actual: 123.45 }, session: "before_open" } }];
    const removed = new Set([old]);
    const key = draftKey(merged, aliases);
    const changed = applyDraft(merged, draftChanges(key, edits, aliases));
    assert.equal(changed.date, "2024-01-02");
    assert.equal(changed.earnings.eps_actual, 123.45);
    assert.equal(changed.fiscal_year, 2023);
    assert.equal(changed.fiscal_quarter, 4);
    assert.equal(changed.session, "before_open");
    assert.ok([...removed].some(id => aliases.get(id) === key));
    edits.push({ key, change: { earnings: { eps_estimate: 12 }, fiscal_quarter: 2 } });
    const reopened = applyDraft(merged, draftChanges(draftKey(merged, aliases), edits, aliases));
    assert.deepEqual(reopened.earnings, { eps_actual: 123.45, eps_estimate: 12 });
    assert.equal(reopened.fiscal_quarter, 2);
  }
});

test("session conflict persists in ordinary event fields and clearing restores source uncertainty", () => {
  const changed = applyDraft(sec, { session: "before_open", announced_at: null });
  assert.equal(changed.session, "before_open");
  assert.equal(changed.uncertain, true);
  const note = JSON.parse(changed.note);
  assert.equal(note.code, "events.dates.manual_session_conflict");
  assert.equal(note.params.session.code, "ui.events.session.after_close");
  assert.equal(note.params.time, "16:41");
  const restored = applyDraft(sec, { session: "after_close" });
  assert.equal(restored.uncertain, false);
  assert.equal(restored.note, undefined);
  const existing = applyDraft({ ...sec, uncertain: true, note: "Existing evidence" }, { session: "after_close" });
  assert.equal(existing.uncertain, true);
  assert.equal(existing.note, "Existing evidence");
});

test("saved session conflict clears when restoring the original session", () => {
  const saved = applyDraft(sec, { session: "before_open" });
  delete saved.header_status;
  const restored = applyDraft(saved, { session: "after_close" });
  assert.equal(restored.uncertain, false);
  assert.equal(restored.note, null);
  assert.equal(applyDraft(saved, { session: "during" }).uncertain, true);
});


test("cleared saved events use their separately recovered local header on every edit", () => {
  for (const uncertain of [false, true]) {
    const row = { ...sec, header_status: undefined, note: "Existing evidence", uncertain,
      source_timing: { session: "after_close", announced_at: sec.announced_at } };
    let saved = row;
    for (const session of ["before_open", "after_close", "during", "after_close"]) {
      saved = applyDraft(saved, { session });
      assert.equal(saved.session, session);
      if (session === "after_close") {
        assert.equal(saved.note, "Existing evidence");
        assert.equal(saved.uncertain, uncertain);
      } else {
        assert.equal(saved.uncertain, true);
        const { params } = JSON.parse(saved.note);
        assert.equal(params.time, "16:41");
        assert.equal(params.session.code, "ui.events.session.after_close");
        assert.deepEqual(params.original_note, { code: "events.dates.original_note", params: { note: "Existing evidence" } });
        assert.equal(params.original_uncertain, uncertain);
      }
    }
  }
});

test("a conflict notice keeps a long note once and restores it exactly", () => {
  const note = ('原文"盘后"核对 \\ quote "x"；'.repeat(50)).slice(0, 999) + "止";
  for (const uncertain of [false, true]) {
    let saved = { ...sec, header_status: undefined, note, uncertain,
      source_timing: { session: "after_close", announced_at: sec.announced_at } };
    for (const session of ["before_open", "after_close", "during", "after_close"]) {
      saved = applyDraft(saved, { session });
      if (session === "after_close") {
        assert.equal(saved.note, note);
        assert.equal(saved.uncertain, uncertain);
      } else {
        assert.equal(saved.note.split("quote").length, note.split("quote").length);
        assert.equal(JSON.parse(saved.note).params.note, undefined);
      }
    }
  }
});
