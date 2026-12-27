import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import { build } from "esbuild";
import { fileURLToPath } from "node:url";

// The features of this checkout, whichever they are: the application itself without any.
const src = fileURLToPath(new URL("../src/", import.meta.url));
const root = `${src}features`;
const names = (fs.existsSync(root) ? fs.readdirSync(root) : [])
  .filter((name) => fs.existsSync(`${root}/${name}/index.tsx`)).sort();
const { outputFiles } = await build({
  stdin: { resolveDir: src, loader: "tsx", contents: `
    import { registerFeatures } from "./lib/featureRegistry";
    import { CORE_SECTIONS, CORE_TABS } from "./lib/coreSections";
    export { inTopBar, openSections } from "./lib/sections";
    ${names.map((name, index) => `import * as module${index} from "./features/${name}/index.tsx";`).join("\n")}
    export const installed = registerFeatures({ ${names.map((name, index) => `"./features/${name}/index.tsx": module${index}`).join(", ")} },
      [], { sections: CORE_SECTIONS, tabs: CORE_TABS });
  ` },
  bundle: true, write: false, platform: "node", format: "esm",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  loader: { ".json": "json" },
  // What the features load on demand is not needed to read their places.
  plugins: [{ name: "on-demand", setup: ({ onResolve }) => onResolve({ filter: /./ },
    ({ kind, path }) => kind === "dynamic-import" ? { path, external: true } : undefined) }],
  define: { "import.meta.glob": "emptyModules", "import.meta.env.VITE_E2E_FEATURES": "undefined" },
  banner: { js: `function emptyModules() { return {}; } import { createRequire } from "node:module"; const require = createRequire(${JSON.stringify(fileURLToPath(import.meta.url))});` },
});
const { installed } = await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);

const read = (path) => JSON.parse(fs.readFileSync(path, "utf8"));
/** Every text loaded with the entry that names ``key``, by who writes it. */
const texts = (language, key) => [["application", `${src}generated/locales/${language}/translation.json`],
  ...names.map((name) => [name, `${root}/${name}/generated/entry-${language}.json`])]
  .filter(([, path]) => fs.existsSync(path)).map(([who, path]) => [who, read(path)[key]]).filter(([, text]) => text);

test("every installed feature's pages have their places, without a conflict", () => {
  assert.equal(installed.features.length, names.filter((name) => fs.readFileSync(`${root}/${name}/index.tsx`, "utf8")
    .includes("export const feature: Feature")).length);
  for (const section of installed.sections) assert.ok(section.tabs.length, `${section.key} has a page`);
});

test("a feature's tab leads to one of its own pages", () => {
  for (const { key, routes, tabs = [] } of installed.features) {
    const paths = routes.map((route) => route.path);
    for (const tab of tabs) for (const path of [tab.path, ...tab.also ?? []]) assert.ok(paths.includes(path), `${key}: ${path}`);
  }
});

test("the sections' and tabs' names are loaded with the entry in both languages, and written alike", () => {
  for (const section of installed.sections) for (const { label } of [section, ...section.tabs]) {
    for (const language of ["en", "zh"]) {
      const found = texts(language, label);
      assert.ok(found.length, `${label} (${language}) is loaded with the entry`);
      assert.equal(new Set(found.map(([, text]) => text)).size, 1, `${label}: ${JSON.stringify(found)}`);
    }
  }
});

test("additional SEC contact recipients are translated on first open", () => {
  for (const key of installed.secContactNotes) {
    for (const language of ["en", "zh"]) assert.equal(texts(language, key).length, 1, key);
  }
});
