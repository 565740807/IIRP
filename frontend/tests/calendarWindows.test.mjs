import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

// One bundle, so the span reads the same i18n instance the test switches.
const { outputFiles } = buildSync({
  stdin: {
    contents: 'export { setLanguage, initialize } from "./i18n"; export { beyondAYear, windowEnds } from "./lib/calendarEvents";',
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)),
    loader: "ts",
  },
  bundle: true, write: false, platform: "node", format: "esm",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  loader: { ".json": "json" },
});
const { setLanguage, initialize, beyondAYear, windowEnds } =
  await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);

await initialize();
const windowSpan = (window, cutoff) => windowEnds(window, cutoff).join(" – ");
const CUTOFF = "2026-12-18";

test("a window within a year of the data's last day keeps month and day only", async () => {
  await setLanguage("en");
  assert.equal(windowSpan({ start: "2026-12-22", end: "2026-12-30" }, CUTOFF), "Dec 22 – Dec 30");
  // A window across the year end, still within a year.
  assert.equal(windowSpan({ start: "2026-12-24", end: "2027-01-05" }, CUTOFF), "Dec 24 – Jan 5");
  assert.equal(windowSpan({ start: "2027-12-18", end: "2027-12-28" }, CUTOFF), "Dec 18 – Dec 28");
  await setLanguage("zh");
  assert.equal(windowSpan({ start: "2027-11-02", end: "2027-11-09" }, CUTOFF), "11月2日 – 11月9日");
});

test("a window more than a year away shows its year on both ends", async () => {
  await setLanguage("en");
  assert.equal(windowSpan({ start: "2028-10-31", end: "2028-11-14" }, CUTOFF), "Oct 31, 2028 – Nov 14, 2028");
  assert.equal(windowSpan({ start: "2027-12-20", end: "2028-01-05" }, CUTOFF), "Dec 20, 2027 – Jan 5, 2028");
  await setLanguage("zh");
  assert.equal(windowSpan({ start: "2028-10-31", end: "2028-11-14" }, CUTOFF), "2028年10月31日 – 2028年11月14日");
  assert.equal(windowSpan({ start: "2028-12-26", end: "2029-01-03" }, CUTOFF), "2028年12月26日 – 2029年1月3日");
});

test("more than a year is counted from the data's last day", () => {
  assert.equal(beyondAYear("2027-12-18", CUTOFF), false);
  assert.equal(beyondAYear("2027-12-19", CUTOFF), true);
  assert.equal(beyondAYear("2029-03-01", "2028-02-29"), true);
  assert.equal(beyondAYear("2029-02-28", "2028-02-29"), false);
  assert.equal(beyondAYear("2027-12-31", "2026-12-31"), false);
  assert.equal(beyondAYear("2028-01-03", "2026-12-31"), true);
  assert.equal(beyondAYear("2028-10-31", null), false);
});
