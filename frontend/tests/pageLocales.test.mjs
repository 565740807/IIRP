import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const src = fileURLToPath(new URL("../src/", import.meta.url));
const read = (file) => JSON.parse(fs.readFileSync(src + file, "utf8"));
const names = (list) => [...list.matchAll(/"([^"]+)"/g)].map(([, name]) => name);
const CORE = fs.readdirSync(src + "generated/locales/en").map((file) => file.replace(/\.json$/, ""));

/** The pages a file loads on demand: component → its module, as an address under src/. */
function parts(text, directory) {
  return Object.fromEntries([...text.matchAll(
    /const (\w+) = part\(\(\) => import\("([^"]+)"\)\.then\(\(m\) => m\.(\w+)\)/g)]
    .map(([, name, file, exported]) => [name, { exported, file: file.replace(/^@\//, "./").replace(/^\.\//, file.startsWith("@") ? "./" : directory) }]));
}

/** Every page App.tsx draws in PageLanguage, with the namespaces loaded for it: its own pages, and
 * the optional features' (their dictionary, and what the feature's own PageLanguage adds). */
function pages() {
  const app = fs.readFileSync(src + "App.tsx", "utf8");
  const own = parts(app, "./");
  const found = [...app.matchAll(/<PageLanguage namespaces=\{\[([^\]]*)\]\}><(\w+)/g)]
    .map(([, list, name]) => ({ name, ...own[name], namespaces: names(list) }));
  const features = fs.existsSync(src + "features") ? fs.readdirSync(src + "features") : [];
  for (const key of features) {
    const index = `${src}features/${key}/index.tsx`;
    if (!fs.existsSync(index)) continue;
    const text = fs.readFileSync(index, "utf8");
    const listed = parts(text, `./features/${key}/`);
    const added = [...text.matchAll(/<PageLanguage namespaces=\{([^}]*)\}/g)].flatMap(([, list]) => names(list));
    const routes = /\broutes: \[([\s\S]*?)\],?\n/.exec(text)?.[1] ?? "";
    for (const name of new Set([...routes.matchAll(/<(\w+)/g)].map(([, tag]) => tag)))
      if (listed[name]) found.push({ name, ...listed[name], namespaces: [...new Set([key, "translation", ...added])] });
    // A view of the sectors page is drawn with that page's namespaces and its own.
    const sectorView = /: SectorView = \{([^}]*)\}/.exec(text)?.[1] ?? "";
    for (const name of ["View", "Preview"].filter((word) => new RegExp(`\\b${word}\\b`).test(sectorView)))
      found.push({ name: `${key} ${name}`, ...listed[name],
        namespaces: [key, ...found.find((page) => page.name === "SectorsPage").namespaces] });
  }
  return found;
}

/** The code a page can run: unused exports are shaken out, and parts loaded by a file that draws
 * them in a PageLanguage of their own are left out, as they bring their own namespaces. */
async function code({ file, exported }) {
  const { outputFiles } = await build({
    stdin: { contents: `export { ${exported} } from "${file}";`, resolveDir: src, loader: "ts" },
    bundle: true, write: false, outdir: "page", format: "esm", platform: "browser",
    packages: "external", jsx: "automatic", logLevel: "error",
    tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
    loader: { ".json": "json", ".css": "empty" },
    plugins: [{
      name: "own-namespaces",
      setup(build) {
        build.onResolve({ filter: /.*/ }, (args) =>
          args.kind === "dynamic-import" && /<PageLanguage\b/.test(fs.readFileSync(args.importer, "utf8"))
            ? { path: args.path, external: true } : undefined);
      },
    }],
  });
  return outputFiles.map((output) => output.text).join("\n");
}

test("keys a page can render are in the namespaces it loads", async () => {
  const listed = pages();
  // A route written another way would pass unread.
  assert.ok(listed.every(({ file }) => file), JSON.stringify(listed.filter(({ file }) => !file)));
  const missing = [];
  for (const page of listed) {
    const text = await code(page);
    for (const language of ["en", "zh"]) {
      const authored = new Set(Object.keys(read(`locales/${language}/translation.json`)));
      const shown = new Set(page.namespaces.filter((name) => CORE.includes(name))
        .flatMap((name) => Object.keys(read(`generated/locales/${language}/${name}.json`))));
      const lost = new Set();
      const use = (key) => { if (!shown.has(key)) lost.add(key); };
      // A counted text is authored as key_one and key_other.
      for (const [, key] of text.matchAll(/["'`](ui\.[\w.]*\w)["'`]/g))
        for (const form of [key, `${key}_one`, `${key}_other`]) if (authored.has(form)) use(form);
      // A key built from a template (`ui.sectors.name.${id}`) needs every key under its prefix.
      for (const [, prefix] of text.matchAll(/`(ui\.\w[\w.]*)\$\{/g))
        for (const key of authored) if (key.startsWith(prefix)) use(key);
      for (const key of lost) missing.push(`${language} ${page.name}: ${key}`);
    }
  }
  assert.deepEqual(missing, [], "put these keys in a namespace the page loads, in generate-locales.mjs");
});
