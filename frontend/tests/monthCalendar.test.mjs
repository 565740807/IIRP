import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

const { outputFiles } = buildSync({
  stdin: { contents: 'export { monthGrid, shiftMonth, dayAfterKey } from "@/components/ui/month-calendar";',
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)), loader: "ts" },
  bundle: true, write: false, platform: "node", format: "esm",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  loader: { ".json": "json" },
  banner: { js: `import { createRequire } from "node:module"; const require = createRequire(${JSON.stringify(fileURLToPath(import.meta.url))});` },
});
const { monthGrid, shiftMonth, dayAfterKey } =
  await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);

test("a month is drawn as six weeks from the Sunday on or before its first day", () => {
  const december = monthGrid("2026-12");
  assert.equal(december.length, 42);
  assert.equal(december[0], "2026-11-29");
  assert.equal(december.at(-1), "2027-01-09");
  // A month that starts on a Sunday starts the grid; the clock change adds and drops no day.
  assert.equal(monthGrid("2026-11")[0], "2026-11-01");
  assert.equal(new Set(monthGrid("2026-03")).size, 42);
});

test("months go over the year's end both ways", () => {
  assert.equal(shiftMonth("2026-12", 1), "2027-01");
  assert.equal(shiftMonth("2027-01", -1), "2026-12");
  assert.equal(shiftMonth("2026-05", 12), "2027-05");
});

test("the keys move by a day, a week, to the week's ends and by a month", () => {
  assert.equal(dayAfterKey("2026-12-31", "ArrowRight"), "2027-01-01");
  assert.equal(dayAfterKey("2026-12-03", "ArrowUp"), "2026-11-26");
  assert.equal(dayAfterKey("2026-12-02", "Home"), "2026-11-29");
  assert.equal(dayAfterKey("2026-12-02", "End"), "2026-12-05");
  assert.equal(dayAfterKey("2026-12-15", "PageUp"), "2026-11-15");
  assert.equal(dayAfterKey("2026-12-15", "Enter"), null);
});

test("a day a shorter month does not have becomes its last day", () => {
  assert.equal(dayAfterKey("2027-01-31", "PageDown"), "2027-02-28");
  assert.equal(dayAfterKey("2028-01-31", "PageDown"), "2028-02-29");
  assert.equal(dayAfterKey("2026-12-31", "PageUp"), "2026-11-30");
});
