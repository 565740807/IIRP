import { defineConfig } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const output = process.env.IIRP_E2E_OUTPUT_DIR;
if (!output) throw new Error("IIRP_E2E_OUTPUT_DIR is required (outside the repository)");
// `iirp e2e` runs the full suite in batches on one clock's stack; each keeps its own report and
// failure evidence. Tests still write their own files directly into IIRP_E2E_OUTPUT_DIR.
const batch = process.env.IIRP_E2E_BATCH;
const report = path.join(output, batch ? `results-${batch}.json` : "results.json");

// Clocks running beside each other share the CPU (`iirp e2e` passes how many), and a hosted CI
// runner has few and uneven CPUs: a test then takes up to twice as long as on its own, and so do
// the limits that only catch one that hangs.
const patience = Number(process.env.IIRP_E2E_CLOCKS) > 1 || process.env.CI ? 2 : 1;

// The Chinese project runs the tests that check translated text and layout. Behaviour that does not
// depend on the language (requests, ordering, keyboard, links, history, timing, data states) runs
// once, in English: each e2e directory lists it in english-only.json as
// { "<spec file>": ["<title or part of it>", ...] }, or true for the whole file.
const root = path.dirname(fileURLToPath(import.meta.url));
const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
function englishOnly(): RegExp[] {
  const features = path.join(root, "src/features");
  const directories = ["e2e", ...(fs.existsSync(features) ? fs.readdirSync(features) : [])
    .map(name => `src/features/${name}/e2e`)];
  return directories.flatMap(directory => {
    const list = path.join(root, directory, "english-only.json");
    if (!fs.existsSync(list)) return [];
    const files: Record<string, true | string[]> = JSON.parse(fs.readFileSync(list, "utf8"));
    return Object.entries(files).map(([file, titles]) => {
      if (!fs.existsSync(path.join(root, directory, file))) throw new Error(`${list}: no ${file}`);
      // Playwright matches the project, the spec path from this directory and the test's titles.
      const spec = ` ${escape(`${directory}/${file}`)} `;
      return new RegExp(titles === true ? spec : `${spec}.*(?:${titles.map(escape).join("|")})`);
    });
  });
}

export default defineConfig({
  testDir: ".",
  testMatch: ["e2e/**/*.spec.ts", "src/features/*/e2e/**/*.spec.mjs", "src/features/*/e2e/**/*.spec.ts"],
  outputDir: path.join(output, "test-results", batch ?? ""),
  reporter: [["list"], ["json", { outputFile: report }]],
  timeout: 30_000 * patience,
  // Per Playwright run: `iirp e2e` sizes its batches to about a third of this on an idle machine.
  globalTimeout: 1_200_000,
  expect: { timeout: 10_000 * patience },
  fullyParallel: false,
  // `iirp e2e` passes IIRP_E2E_WORKERS (scripts/e2e.py).
  workers: Number(process.env.IIRP_E2E_WORKERS) || 4,
  retries: 0,
  use: {
    baseURL: process.env.IIRP_E2E_BASE_URL ?? "http://127.0.0.1:18081",
    browserName: "chromium",
    viewport: { width: 1440, height: 1000 },
    reducedMotion: "reduce",
    serviceWorkers: "block",
    // Every test records its trace until it passes. The film of screenshots in it took a fifth of
    // the browsers' CPU time; the page's snapshots at each step and the failure's screenshot stay.
    trace: { mode: "retain-on-failure", screenshots: false, snapshots: true, sources: true },
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "en", use: { locale: "en-US" } },
    { name: "zh", use: { locale: "zh-CN" }, grepInvert: englishOnly() },
  ],
});
