import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const analysis = await load("lib/analysis.ts", true);
const events = await load("lib/events.ts", true);
const period = { month: 1, years: [], stats: {
  n: 3, up: 2, up_ratio: ".6667", median: ".04", q25: ".01", q75: ".065",
  up_low: ".3417", up_high: ".9615", coin_flip: true, paired_n: 2, beat: 1, median_excess: ".01",
  sector_paired_n: 2, sector_beat: 2, sector_median_excess: ".03",
} };

test("the sector is named only when both references have paired data", () => {
  const keys = (list) => list.map((item) => item.key);
  const figures = (...args) => keys(analysis.seasonalFigures(...args));
  const facts = (...args) => keys(analysis.seasonalFacts(...args));
  assert.deepEqual(figures(period, "^GSPC"), ["up", "beat"]);
  assert.deepEqual(figures(period, null), ["up"]);
  const always = ["mean", "verdict", "sample", "quartiles"];
  assert.deepEqual(facts(period, "^GSPC", "XLK"), [...always, "beat_sector"]);
  assert.match(analysis.seasonalFacts(period, "^GSPC", "XLK")[4].label, /XLK/);
  assert.deepEqual(facts(period, null, "XLK"), always);
  assert.deepEqual(facts(period, "^GSPC", null), always);
  const unpaired = { ...period, stats: { ...period.stats, paired_n: 0 } };
  assert.deepEqual(figures(unpaired, "^GSPC"), ["up"]);
  assert.deepEqual(facts(unpaired, "^GSPC", "XLK"), always);
  const none = { ...period, stats: { n: 0, paired_n: 0 } };
  assert.deepEqual([figures(none, "^GSPC"), facts(none, "^GSPC", "XLK")], [[], []]);
  // The market's own fund is said to be that, once, and not counted against itself.
  const own = analysis.seasonalFigures({ ...period, stats: { ...period.stats, paired_n: 0 } }, "^GSPC", true);
  assert.deepEqual(keys(own), ["up", "beat"]);
  assert.doesNotMatch(own[1].value, /\d/);
  const result = { n: 5, sector: { symbol: "XLK" }, summary: { reaction: period.stats } };
  const eventKeys = (benchmark) => events.eventFigures(result, benchmark).map((tile) => tile.key);
  assert.deepEqual(eventKeys("^GSPC"), ["up", "mean", "beat", "beat_sector"]);
  assert.deepEqual(eventKeys(null), ["up", "mean"]);
});

test("key figures keep two decimals and the server's interval verdict", () => {
  const [up, beat] = analysis.seasonalFigures(period, "^GSPC");
  assert.equal(up.value, "2 / 3");
  assert.equal(up.detail, "67%, 95% range 34%–96%");
  assert.equal(analysis.seasonalFacts(period, "^GSPC", null)[1].value, "34%–96% · Like a coin flip");
  assert.equal(analysis.seasonalFacts(period, "^GSPC", null)[3].value, "+1.00% ~\u00a0+6.50%");
  assert.equal(analysis.seasonalFacts(period, "^GSPC", "XLK")[4].value, "2 / 2 · Median excess +3.00%");
  assert.equal(beat.value, "1 / 2");
  assert.equal(beat.detail, "Median excess +1.00%");
  const current = { year: 2026, current: true, status: "in_progress", change: ".0829",
    excess: ".0763", start_date: "2026-09-21", end_date: "2026-10-15" };
  const withCurrent = { ...period, years: [current] };
  const last = (from, benchmark) => analysis.seasonalFigures(from, benchmark).at(-1);
  assert.equal(last(withCurrent, "^GSPC").detail, "Excess +7.63%");
  assert.match(last(withCurrent, "^GSPC").info, /→/);
  assert.equal(last(withCurrent, null).detail, "Not in the statistics");
  // "So far" names this year's month or interval, never the year to date.
  assert.equal(last(withCurrent, null).label, "January 2026 so far");
  assert.equal(last({ ...withCurrent, month: null, cross_year: true }, null).label, "2026–27 interval so far");
  assert.equal(last({ ...withCurrent, years: [{ ...current, status: "complete" }] }, null).label, "2026");
  const verdict = (up_low) => analysis.upVerdict({ coin_flip: false, up_low });
  assert.equal(verdict(".55"), "ui.analysis.tile.above_half");
  assert.equal(verdict(".05"), "ui.analysis.tile.below_half");
});

test("the strongest and weakest months are picked from the server's medians, ties together", () => {
  const month = (number, median, n = 10) => ({ month: number, stats: { n, median } });
  assert.deepEqual(analysis.extremeMonths([month(1, ".02"), month(2, "-.01"), month(3, ".02"), month(4, "0")]),
    { high: [1, 3], low: [2] });
  // A month without complete years has no median to compare.
  assert.deepEqual(analysis.extremeMonths([month(1, ".02"), month(2, "-.01"), month(3, null, 0)]), { high: [1], low: [2] });
  assert.equal(analysis.extremeMonths([month(1, ".02")]), null);
  assert.equal(analysis.extremeMonths([month(1, ".02"), month(2, ".0200")]), null);
});

test("distribution basis uses exact server boxes and their matching observations", () => {
  const market = { n: 2, median: ".0137", q25: ".0001234", q75: ".0887654" };
  const sector = { n: 1, median: "-.0234", q25: "-.0234", q75: "-.0234" };
  const stats = { ...period.stats, benchmark_excess_box: market, sector_excess_box: sector };
  assert.equal(analysis.distribution(stats, "absolute"), stats);
  assert.equal(analysis.distribution(stats, "market"), market);
  assert.equal(analysis.distribution(stats, "sector"), sector);
  assert.equal(analysis.distribution(period.stats, "sector").n, 0);
  const candle = { change: ".01234", excess: ".0034", sector_excess: "-.0066" };
  assert.equal(analysis.candleValue(candle, "absolute"), ".01234");
  assert.equal(analysis.candleValue(candle, "market"), ".0034");
  assert.equal(analysis.candleValue(candle, "sector"), "-.0066");
});

test("reopening no sector comparison preserves null and legacy results default to auto", () => {
  const result = { sector_comparison_included: true };
  assert.equal(events.selectedSectorBenchmark({ sector_benchmark: null, tickers: [{ result }] }), null);
  assert.equal(events.selectedSectorBenchmark({ sector_benchmark: "industry_group", tickers: [{ result }] }), "industry_group");
  assert.equal(events.selectedSectorBenchmark({ sector_benchmark: null, tickers: [] }), null);
  assert.equal(events.selectedSectorBenchmark({ tickers: [{ result: {} }] }), "auto");
});

test("market presets use Nasdaq 100 and still display older custom symbols", () => {
  assert.deepEqual(analysis.BENCHMARKS, ["^GSPC", "^NDX"]);
  assert.equal(analysis.benchmarkName("^NDX"), "Nasdaq 100");
  assert.equal(analysis.benchmarkName("^IXIC"), "^IXIC");
});


test("quarter ranks follow the server's selected pairing when its order reverses", () => {
  const ranks = { reaction_median_desc: 1, reaction_median_excess_desc: 2, reaction_sector_median_excess_desc: 3, reaction_sector_median_excess_asc: 1, reaction_up_ratio_desc: 2 };
  const median = { id: "median", desc: true };
  assert.equal(events.quarterRank(ranks, "reaction", "absolute", median), 1);
  assert.equal(events.quarterRank(ranks, "reaction", "market", median), 2);
  assert.equal(events.quarterRank(ranks, "reaction", "sector", median), 3);
  assert.equal(events.quarterRank(ranks, "reaction", "sector", { ...median, desc: false }), 1);
  assert.equal(events.quarterRank(ranks, "reaction", "absolute", { id: "sector_excess", desc: true }), 3);
  assert.equal(events.quarterRank(ranks, "reaction", "sector", { id: "up", desc: true }), 2);
  assert.equal(events.quarterRank(ranks, "reaction", "sector", { id: "mean", desc: true }), undefined);
  assert.equal(events.quarterRank({}, "reaction", "sector", median), undefined);
});
