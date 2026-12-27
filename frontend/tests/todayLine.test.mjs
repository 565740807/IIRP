import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

const { outputFiles } = buildSync({
  stdin: {
    contents: 'export { TodayChip, TodayLine } from "@/components/analysis/TodayLine"; export { readIncludeToday } from "@/lib/viewPrefs"; export { followToday, holdToday, todayPoll } from "@/lib/today"; export { initialize, default as i18n } from "@/i18n"; export { createElement } from "react"; export { renderToStaticMarkup } from "react-dom/server";',
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)), loader: "ts",
  },
  bundle: true, write: false, platform: "node", format: "esm",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  banner: { js: `import { createRequire } from "node:module"; const require = createRequire(${JSON.stringify(fileURLToPath(import.meta.url))});` },
});
const { createElement: h, renderToStaticMarkup: render, TodayChip, TodayLine, readIncludeToday, holdToday, todayPoll,
  followToday, initialize, i18n } =
  await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);
await initialize();
await i18n.loadNamespaces(["analysis"]);

const base = { date: "2026-10-29", state: "intraday", quoted_at: "2026-10-29T18:05:00Z", reason: null, refresh_seconds: 120 };
const line = (today, on = true) => render(h(TodayLine, { today: { ...base, ...today }, on, onChange: () => {} }));

for (const language of ["en", "zh"]) {
  test(`the today line names the quote time, the close and the switch in ${language}`, async () => {
    await i18n.changeLanguage(language);
    const intraday = line({ status: "included" });
    assert.match(intraday, /14:05/);
    assert.match(intraday, language === "en" ? /provisional/ : /含今日盘中（暂定/);
    assert.match(intraday, language === "en" ? /Completed only/ : /只用已收盘/);
    assert.match(line({ status: "included", state: "closing" }), language === "en" ? /not confirmed/ : /收盘价待确认/);
    // The switch back on names no session part: after the close it is not "so far" any more.
    assert.match(line({ status: "excluded" }, false), language === "en" ? />Include today</ : />含今日</);
    const incomplete = line({ status: "unavailable", reason: "incomplete" });
    assert.match(incomplete, language === "en" ? /incomplete/ : /今日报价不全/);
    // The reason does not repeat the switch beside it.
    const closedOnly = i18n.t("ui.today.use_closed");
    assert.equal(incomplete.split(closedOnly).length - 1, 1);
    // Switched on, a study read without today is about to be read with it.
    assert.match(line({ status: "excluded" }), /data-today-line="waiting"/);
    assert.doesNotMatch(intraday, /ui\.today/);
    const chip = render(h(TodayChip, { today: { ...base, status: "included" }, on: true, onChange: () => {} }));
    assert.match(chip, language === "en" ? />Today 14:05 ET</ : />含今日 14:05 美东</);
    assert.match(chip, language === "en" ? /title="Includes today so far/ : /title="含今日盘中（暂定/);
  });
}

test("nothing is shown when today cannot be added", () => {
  assert.equal(line({ status: "none" }), "");
});

test("today is included unless this browser turned it off, even without storage", () => {
  const store = (value) => ({ getItem: () => value, setItem() {}, removeItem() {} });
  assert.equal(readIncludeToday(store(null)), true);
  assert.equal(readIncludeToday(store("false")), false);
  assert.equal(readIncludeToday(store("{broken")), true);
  assert.equal(readIncludeToday({ getItem() { throw new Error("blocked"); } }), true);
  assert.equal(readIncludeToday(null), true);
});

const read = (status, extra = {}) => ({ id: "r1", years: status === "included" ? "with today" : "completed",
  today: { ...base, status, ...extra } });

test("a read waiting for a quote keeps the last read with today and its time", () => {
  const first = holdToday(undefined, read("included", { quoted_at: "2026-10-29T18:05:00Z" }));
  assert.equal(first.refreshing, undefined);
  const waiting = holdToday(first, read("waiting", { refresh_seconds: 3 }));
  // The numbers do not fall back to completed sessions; the time stays the last quote's.
  assert.equal(waiting.years, "with today");
  assert.equal(waiting.today.status, "included");
  assert.equal(waiting.today.quoted_at, "2026-10-29T18:05:00Z");
  assert.equal(waiting.refreshing, true);
  assert.equal(todayPoll(waiting, false), 3_000);
  const again = holdToday(waiting, read("included", { quoted_at: "2026-10-29T18:07:00Z" }));
  assert.equal(again.refreshing, undefined);
  assert.equal(again.today.quoted_at, "2026-10-29T18:07:00Z");
  assert.equal(todayPoll(again, false), 120_000);
  assert.equal(todayPoll(again, true), false);
});

test("an out-of-date quote on the overview keeps the last read with today", () => {
  const first = read("included");
  const stale = holdToday(first, read("unavailable", { reason: "stale" }));
  assert.equal(stale.years, "with today");
  assert.equal(stale.refreshing, true);
  // Read again soon (the chart's quote refreshes within seconds), not in two minutes.
  assert.equal(todayPoll(stale, false), 10_000);
  // Shown alone, a stale read is read again soon too.
  assert.equal(todayPoll(read("unavailable", { reason: "stale" }), false), 10_000);
  // A quote that cannot stand for today, or today's saved bar, replaces it.
  assert.equal(holdToday(stale, read("unavailable", { reason: "gap" })).years, "completed");
  assert.equal(holdToday(stale, read("none")).today.status, "none");
  // Nothing to keep before a first read with today.
  assert.equal(holdToday(undefined, read("waiting")).today.status, "waiting");
});

test("a read with today is kept only until its hold time; a retrying fetch slows the reads", () => {
  const first = read("included", { hold_until: "2026-10-29T18:09:00Z" });
  const before = Date.parse("2026-10-29T18:08:59Z");
  assert.equal(holdToday(first, read("waiting", { refresh_seconds: 3 }), before).years, "with today");
  const late = holdToday(first, read("unavailable", { reason: "stale" }), Date.parse("2026-10-29T18:09:00Z"));
  // Quotes have not come for twice their interval: the reason shows instead of old numbers.
  assert.equal(late.years, "completed");
  assert.equal(late.today.reason, "stale");
  // A fetch waiting to retry in 40 seconds: read again then, not every 3 seconds.
  assert.equal(todayPoll(read("waiting", { refresh_seconds: 40 }), false), 40_000);
  assert.equal(todayPoll(holdToday(first, read("waiting", { refresh_seconds: 40 }), before), false), 40_000);
});

test("a read lacking a comparison whose reference quote is on its way keeps the last full one", () => {
  const full = (quoted, excess) => ({ id: "r1", years: { change: "-0.013", excess },
    today: { ...base, status: "included", quoted_at: quoted, references_pending: false,
      hold_until: "2026-10-29T18:12:00Z" } });
  const before = Date.parse("2026-10-29T18:07:05Z");
  const first = holdToday(undefined, full("2026-10-29T18:05:00Z", "0.001"), before);
  // The stock's newer quote came first; the benchmark's is being fetched, its excess empty.
  const partial = { id: "r1", years: { change: "-0.012", excess: null },
    today: { ...base, status: "included", quoted_at: "2026-10-29T18:07:00Z", references_pending: true,
      refresh_seconds: 3 } };
  const kept = holdToday(first, partial, before);
  assert.equal(kept.years.excess, "0.001");
  assert.equal(kept.today.quoted_at, "2026-10-29T18:05:00Z");
  assert.equal(kept.refreshing, true);
  assert.equal(todayPoll(kept, false), 3_000);
  // A second read still waiting for it keeps the same numbers.
  assert.equal(holdToday(kept, partial, before).years.excess, "0.001");
  const complete = holdToday(kept, full("2026-10-29T18:07:00Z", "0.002"), before);
  assert.equal(complete.years.excess, "0.002");
  assert.equal(complete.refreshing, undefined);
  // Nothing full to keep (the first read, or past the hold time): shown as it is, refreshing.
  const alone = holdToday(undefined, partial, before);
  assert.equal(alone.years.excess, null);
  assert.equal(alone.refreshing, true);
  assert.equal(holdToday(first, partial, Date.parse("2026-10-29T18:12:00Z")).years.excess, null);
  // A reference without a quote and none on its way is shown as missing at once.
  const missing = { ...partial, today: { ...partial.today, references_pending: false } };
  assert.equal(holdToday(first, missing, before).years.excess, null);
  assert.equal(holdToday(first, missing, before).refreshing, undefined);
});

test("a kept read shows that a newer quote is on its way", async () => {
  await i18n.changeLanguage("en");
  const kept = render(h(TodayLine, { today: { ...base, status: "included" }, on: true, onChange: () => {}, refreshing: true }));
  assert.match(kept, /animate-spin/);
  assert.match(kept, /14:05/);
  assert.doesNotMatch(line({ status: "included" }), /animate-spin/);
  const chip = render(h(TodayChip, { today: { ...base, status: "included" }, on: true, onChange: () => {}, refreshing: true }));
  assert.match(chip, /animate-spin/);
});

test("a read with today finding the study replaced hands it to the saved read once", () => {
  const fresh = { note: "freshness.cache_note", expired: false, superseded: false };
  const saved = { id: "a", freshness: fresh, results: [] };
  const read = (changes, id = "a") => ({ id, freshness: { ...fresh, ...changes }, today: { status: "none" } });
  // Superseded after the close (the session's bars saved) or expired: the saved read says so.
  const superseded = followToday(saved, read({ superseded: true }));
  assert.equal(superseded.freshness.superseded, true);
  assert.equal(superseded.freshness.note, "freshness.cache_note");
  assert.deepEqual(superseded.results, []);
  assert.equal(followToday(saved, read({ expired: true })).freshness.expired, true);
  // Followed once: a saved read that already says so is left as it is.
  assert.equal(followToday(superseded, read({ superseded: true })), undefined);
  // Nothing to follow: still current, another study's read, or nothing read yet.
  assert.equal(followToday(saved, read({})), undefined);
  assert.equal(followToday(saved, read({ superseded: true }, "b")), undefined);
  assert.equal(followToday(saved, undefined), undefined);
  assert.equal(followToday(undefined, read({ superseded: true })), undefined);
});
